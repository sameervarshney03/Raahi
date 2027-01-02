"""Stateful orchestration service wrapping Raahi core planning, risk, OSRM, cost, and SQLite modules."""

from __future__ import annotations

import copy
import hashlib
import json
import os
import pickle
import threading
import uuid
import time
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, replace
from functools import lru_cache
from pathlib import Path
from typing import Any

import pandas as pd

from backend.config import is_public_demo
from backend.services import incidents
from raahi.address_intelligence import review_address_pins

from raahi.benchmarks import (
    run_baseline_clarke_wright_cvrp,
    run_baseline_geo_clustering,
    run_baseline_nearest_neighbour,
)
from raahi.costs import (
    build_per_order_ledger,
    compare_plans_savings,
    compute_actual_batch_metrics,
    compute_plan_cost,
)
from raahi.fixtures import (
    SUPPORTED_FAILURE_PREVALENCES,
    calibrate_orders_for_prevalence,
    generate_demo_orders,
    generate_historical_attempts,
    generate_historical_attempts_for_prevalence,
    generate_stress_orders,
    three_parcel_fixture_orders,
    write_demo_data_files,
)
from raahi.inputs import dataframe_to_safe_csv_bytes, orders_to_csv_bytes, parse_orders_csv_text, summarize_orders_csv_validation
from raahi.models import (
    Order,
    PlanResult,
    ScenarioSettings,
    TravelMatrix,
    ist_to_seconds,
    seconds_to_ist,
    slot_for_time,
)
from raahi.planning import build_review_queue, run_all_plans
from raahi.risk import RiskModelBundle, train_risk_model
from raahi.storage import RaahiStorage, deserialize_plan, now_ist_iso
from raahi.travel import build_travel_matrix, classify_routing_mode, get_route_geometry
from raahi.business import (
    BusinessRoiRequestData,
    build_geographical_analytics,
    build_upload_data_quality_report,
    compute_business_roi,
    plan_comparison_issue,
)
from raahi.live.customer_portal import (
    build_customer_portal_view,
    ensure_customer_tokens_for_batch,
    handle_customer_action,
)
from raahi.live.demo_mode import execute_demo_step, get_demo_mode_status
from raahi.live.disruptions import (
    accept_pending_proposal,
    reject_pending_proposal,
    restore_previous_plan,
    trigger_disruption,
)
from raahi.live.models import (
    ALLOWED_SIM_SPEEDS,
    SimulationState,
    SimulationSnapshotSequencer,
    advance_clock_wall,
    append_timeline_event,
    deserialize_sim_state,
    find_next_event_time,
    init_simulation_state,
    require_clock_advance_allowed,
    serialize_sim_state,
)
from raahi.live.replanning import recalculate_proposal_service_recovery
from raahi.live.movement import settle_and_evaluate_simulation

from raahi.regions import load_regional_fixture, region_metadata

BASE_DIR = Path(__file__).resolve().parent.parent.parent
DEFAULT_DB_PATH = BASE_DIR / "data" / "raahi.sqlite3"
DEFAULT_HISTORY_CSV = BASE_DIR / "data" / "demo" / "historical_attempts.csv"
DEFAULT_MODEL_ARTIFACT = BASE_DIR / "data" / "precomputed" / "risk_seed42.pkl"
BUNDLED_DEMO_PLANS = BASE_DIR / "data" / "precomputed" / "demo_seed42_plans.json"


@lru_cache(maxsize=1)
def _load_default_risk_bundle() -> RiskModelBundle | None:
    if not DEFAULT_MODEL_ARTIFACT.exists():
        return None
    # The artifact is generated from the repository's synthetic history and must remain trusted.
    with DEFAULT_MODEL_ARTIFACT.open("rb") as source:
        bundle = pickle.load(source)
    if not isinstance(bundle, RiskModelBundle) or not bundle.available:
        raise RuntimeError("Bundled synthetic risk model is invalid.")
    return bundle


@lru_cache(maxsize=1)
def _bundled_demo_plan_payloads() -> dict[str, Any] | None:
    if not BUNDLED_DEMO_PLANS.exists():
        return None
    payload = json.loads(BUNDLED_DEMO_PLANS.read_text(encoding="utf-8"))
    if payload.get("fixture") != "demo60" or payload.get("seed") != 42 or payload.get("routing_provider") != "osrm":
        raise RuntimeError("Bundled demo plan metadata does not match the default scenario.")
    plans = payload.get("plans")
    if not isinstance(plans, dict) or set(plans) != {"A", "B", "C", "D", "S1", "S2", "S3"}:
        raise RuntimeError("Bundled demo plans are incomplete.")
    return plans


def _settings_signature(settings: ScenarioSettings, orders: list[Order]) -> str:
    confs = {
        o.order_id: [o.confirmed_start_s, o.confirmed_end_s]
        for o in orders
        if o.confirmed_start_s is not None and o.confirmed_end_s is not None
    }
    raw = json.dumps(
        {"settings": asdict(settings), "confirmations": confs, "n": len(orders)},
        sort_keys=True,
    )
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


class RaahiService:
    """Thread-safe backend orchestrator for Raahi API v1."""

    def __init__(
        self,
        db_path: Path | str = DEFAULT_DB_PATH,
        reset_public_demo: bool = True,
        cache_dir: Path | None = None,
    ) -> None:
        self.db_path = Path(db_path)
        self.cache_dir = Path(cache_dir) if cache_dir is not None else None
        self.storage = RaahiStorage(self.db_path)
        self._lock = threading.RLock()
        self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="raahi-opt")
        self._jobs: dict[str, dict[str, Any]] = {}
        self._active_job_keys: dict[str, str] = {}
        self._risk_cache: dict[tuple[float | None, float], tuple[RiskModelBundle, dict[str, float]]] = {}
        self._active_sim: SimulationState | None = None
        self._incident_requests: deque[float] = deque()
        self._closed = False
        self._snapshot_sequencer = SimulationSnapshotSequencer()
        if reset_public_demo and is_public_demo():
            self.storage.reset_demo_state()
        self.ensure_initialized()

    def close(self) -> None:
        """Release worker threads and transient in-memory state when a session expires or shuts down."""
        with self._lock:
            self._closed = True
            self._active_sim = None
            self._jobs.clear()
            self._active_job_keys.clear()
            self._risk_cache.clear()
        self._executor.shutdown(wait=False, cancel_futures=True)

    def _use_global_travel_cache(self) -> bool:
        return self.cache_dir is None

    def ensure_initialized(self) -> str:
        with self._lock:
            bid = self.storage.get_active_batch_id()
            if bid and self.storage.load_batch(bid) is not None:
                if self.storage.load_latest_snapshot(bid) is not None:
                    return bid
            return self.load_demo_batch(fixture="demo60", seed=42, batch_id="DEMO_SEED42")

    def get_risk_bundle(
        self,
        prevalence_target: float | None,
        review_threshold: float,
    ) -> tuple[RiskModelBundle, dict[str, float]]:
        key = (prevalence_target, round(review_threshold, 3))
        if key in self._risk_cache:
            return self._risk_cache[key]

        if prevalence_target is None:
            if review_threshold == 0.40:
                bundled = _load_default_risk_bundle()
                if bundled is not None:
                    meta = {"target_prevalence": bundled.train_prior_rate, "achieved_prevalence": bundled.train_prior_rate}
                    self._risk_cache[key] = (bundled, meta)
                    return bundled, meta
            if DEFAULT_HISTORY_CSV.exists():
                hist_df = pd.read_csv(DEFAULT_HISTORY_CSV)
            else:
                hist_df = generate_historical_attempts(seed=42)
            rb = train_risk_model(hist_df, review_threshold=review_threshold)
            meta = {"target_prevalence": rb.train_prior_rate, "achieved_prevalence": rb.train_prior_rate}
        else:
            hist_df, meta = generate_historical_attempts_for_prevalence(prevalence_target, seed=42)
            rb = train_risk_model(hist_df, review_threshold=review_threshold)

        self._risk_cache[key] = (rb, meta)
        return rb, meta

    def _compute_all_plans(
        self,
        orders: list[Order],
        settings: ScenarioSettings,
        contact_count: int,
        allow_parcel_split: bool = True,
        progress_cb: Any = None,
    ) -> tuple[dict[str, PlanResult], TravelMatrix, RiskModelBundle]:
        eff_orders = calibrate_orders_for_prevalence(orders, settings.failure_prevalence_target, seed=42)
        if progress_cb:
            progress_cb(15, f"Building travel matrix ({settings.routing_provider})")
        matrix = build_travel_matrix(
            eff_orders,
            settings,
            generated_date=eff_orders[0].date,
            cache_dir=self.cache_dir,
            use_memory_cache=self._use_global_travel_cache(),
        )

        if progress_cb:
            progress_cb(30, "Loading/evaluating risk model")
        rb, _ = self.get_risk_bundle(settings.failure_prevalence_target, settings.review_threshold)

        if progress_cb:
            progress_cb(45, "Running baselines (Plan A, S1, S2, S3)")
        plans = run_all_plans(eff_orders, matrix, settings, rb, contact_count=contact_count)
        # Re-run Plan D honoring allow_parcel_split flag
        from raahi.planning import run_plan_d

        plans["D"] = run_plan_d(
            plans["C"],
            eff_orders,
            matrix,
            settings,
            rb,
            contact_count=contact_count,
            allow_parcel_split=allow_parcel_split,
        )

        if progress_cb:
            progress_cb(75, "Running stronger baselines (S1, S2, S3)")
        plans["S1"] = run_baseline_nearest_neighbour(eff_orders, matrix, settings, rb)
        plans["S2"] = run_baseline_geo_clustering(eff_orders, matrix, settings, rb)
        plans["S3"] = run_baseline_clarke_wright_cvrp(eff_orders, matrix, settings, rb)

        if progress_cb:
            progress_cb(95, "Finalising plan snapshot")
        return plans, matrix, rb

    def _ensure_baselines_in_plans(
        self,
        plans: dict[str, PlanResult],
        orders: list[Order],
        matrix: TravelMatrix,
        settings: ScenarioSettings,
        rb: RiskModelBundle,
    ) -> dict[str, PlanResult]:
        eff_orders = calibrate_orders_for_prevalence(orders, settings.failure_prevalence_target, seed=42)
        if "S1" not in plans:
            plans["S1"] = run_baseline_nearest_neighbour(eff_orders, matrix, settings, rb)
        if "S2" not in plans:
            plans["S2"] = run_baseline_geo_clustering(eff_orders, matrix, settings, rb)
        if "S3" not in plans:
            plans["S3"] = run_baseline_clarke_wright_cvrp(eff_orders, matrix, settings, rb)
        return plans

    def load_demo_batch(
        self,
        fixture: str = "demo60",
        seed: int = 42,
        batch_id: str | None = None,
        order_count: int = 60,
    ) -> str:
        with self._lock:
            if not DEFAULT_HISTORY_CSV.exists():
                write_demo_data_files(BASE_DIR)

            if fixture == "three_parcel":
                orders = three_parcel_fixture_orders()
                bname = "3-Parcel E17 Regression"
                src = "fixture_3p"
            elif fixture == "stress":
                orders = generate_stress_orders(seed=seed)
                bname = "Stress Test Batch (85 Orders)"
                src = "fixture_stress"
            else:
                orders = generate_demo_orders(seed=seed, order_count=order_count)
                bname = f"Bengaluru {order_count}-Parcel Demo (Seed {seed})"
                src = f"demo_seed{seed}"

            bid = batch_id or f"BATCH_{uuid.uuid4().hex[:8].upper()}"
            settings = ScenarioSettings(
                solver_seed=seed,
                routing_provider="osrm" if is_public_demo() and fixture == "demo60" and seed == 42 and order_count == 60 else "offline_haversine",
            )
            bundled = (
                _bundled_demo_plan_payloads()
                if is_public_demo()
                and os.getenv("RAAHI_BUILD_ASSETS", "0") != "1"
                and fixture == "demo60" and seed == 42 and order_count == 60
                else None
            )
            if bundled is not None:
                plans = {key: deserialize_plan(value) for key, value in bundled.items()}
            else:
                plans, _, _ = self._compute_all_plans(orders, settings, contact_count=0)
            self.storage.save_planned_batch(bid, bname, orders, settings, src, plans,
                                            trigger_reason=f"Loaded {bname}")
            self._active_sim = None
            return bid

    def load_region(self, key: str) -> str:
        with self._lock:
            if any(j.get("status") in ("queued", "running") for j in self._jobs.values()):
                raise ValueError("Wait for the current optimisation to finish.")
            if key == "bengaluru":
                return self.load_demo_batch()
            orders, settings, name = load_regional_fixture(key)
            # Compute before changing the active batch; malformed input or solver failure preserves it.
            plans, _, _ = self._compute_all_plans(orders, settings, contact_count=0)
            bid = f"REGION_{uuid.uuid4().hex[:8].upper()}"
            self.storage.save_planned_batch(bid, name, orders, settings, f"region_{key}", plans,
                                            trigger_reason=f"Loaded {name}")
            self._active_sim = None
            return bid

    def reset_demo_state(self) -> str:
        with self._lock:
            self.storage.reset_demo_state()
            self._active_job_keys.clear()
            self._active_sim = None
            if self.cache_dir is not None and self.cache_dir.exists():
                for item in self.cache_dir.iterdir():
                    if item.is_file():
                        item.unlink(missing_ok=True)
            return self.load_demo_batch(fixture="demo60", seed=42, batch_id="DEMO_SEED42")

    def upload_csv_batch(self, filename: str, csv_text: str) -> tuple[bool, dict[str, Any]]:
        safe_name = Path(filename or "uploaded.csv").name or "uploaded.csv"
        parsed, errs = parse_orders_csv_text(csv_text)
        # A syntax-broken CSV has no trustworthy record count.
        malformed_csv = any(e.cause.startswith("Malformed CSV") for e in errs)
        validation_summary = None if malformed_csv else summarize_orders_csv_validation(csv_text, errs)
        if errs:
            payload = {
                "status_code": 422,
                "detail": f"CSV validation failed with {len(errs)} error(s). Previous valid batch preserved.",
                "errors": [asdict(e) for e in errs],
            }
            if validation_summary is not None:
                payload["validation_summary"] = validation_summary
            return False, payload
        if len(parsed) > 200:
            return False, {
                "status_code": 422,
                "detail": "CSV uploads are limited to 200 orders.",
                "validation_summary": validation_summary,
                "errors": [
                    {
                        "row_number": None,
                        "column": "*",
                        "cause": f"Uploaded CSV contains {len(parsed)} orders (maximum allowed is 200).",
                        "remedy": "Split the batch into 200 or fewer orders per upload.",
                    }
                ],
            }

        with self._lock:
            running_jobs = [
                j["job_id"] for j in self._jobs.values() if j.get("status") in ("queued", "running")
            ]
            if running_jobs:
                return False, {
                    "status_code": 409,
                    "detail": "Another optimisation job is currently running. Please wait for it to finish before uploading a new dataset.",
                    "active_job_id": running_jobs[0],
                    "errors": [],
                }
            if is_public_demo() and len(self._active_job_keys) >= 2:
                return False, {
                    "status_code": 429,
                    "detail": "Public demo optimisation queue is full. Please retry shortly.",
                    "errors": [],
                }
            active = self.get_active_context()
            # Generic uploads are the existing Bengaluru workflow; require explicit reset
            # rather than inheriting an unrelated US depot or falsely attributing a CSV to Amazon.
            if active["settings"].region_id != "bengaluru":
                return False, {"status_code": 409, "detail": "Switch to the original Bengaluru scenario before uploading a custom CSV.", "errors": []}
            settings = active["settings"]
            bid = f"CSV_{uuid.uuid4().hex[:8].upper()}"
            job_id = f"JOB_{uuid.uuid4().hex[:10].upper()}"
            job_key = f"upload:{_settings_signature(settings, parsed)}"
            job_rec: dict[str, Any] = {
                "job_id": job_id,
                "batch_id": bid,
                "status": "running",
                "progress_pct": 10,
                "stage": "Optimising uploaded batch",
                "snapshot_id": None,
                "version_num": None,
                "error": None,
                "created_at_ist": now_ist_iso(),
                "deduplicated": False,
            }
            self._jobs[job_id] = job_rec
            self._active_job_keys[job_key] = job_id

        def _run_upload_opt() -> tuple[dict[str, PlanResult], TravelMatrix, RiskModelBundle]:
            return self._compute_all_plans(parsed, settings, contact_count=0)

        try:
            future = self._executor.submit(_run_upload_opt)
            plans, _, _ = future.result()
            with self._lock:
                self.storage.save_batch(
                    bid,
                    safe_name,
                    parsed,
                    settings,
                    source_label="csv_upload",
                    set_active=True,
                )
                snap_id, ver = self.storage.save_plan_snapshot(
                    batch_id=bid,
                    trigger_reason=f"CSV upload ({safe_name})",
                    settings=settings,
                    orders=parsed,
                    plans=plans,
                    contact_count=0,
                )
                self._jobs[job_id]["status"] = "completed"
                self._jobs[job_id]["progress_pct"] = 100
                self._jobs[job_id]["stage"] = "Completed"
                self._jobs[job_id]["snapshot_id"] = snap_id
                self._jobs[job_id]["version_num"] = ver
                self._active_sim = None
                dq_report = build_upload_data_quality_report(parsed, safe_name)
                return True, {
                    "batch_id": bid,
                    "order_count": len(parsed),
                    "snapshot_id": snap_id,
                    "version_num": ver,
                    "job_id": job_id,
                    "data_quality_report": dq_report,
                    "address_review": review_address_pins(parsed),
                    "validation_summary": validation_summary,
                }
        except Exception as exc:
            with self._lock:
                self._jobs[job_id]["status"] = "failed"
                self._jobs[job_id]["stage"] = "Failed"
                self._jobs[job_id]["error"] = str(exc)
            return False, {
                "status_code": 422,
                "detail": f"Could not optimise uploaded CSV: {exc}",
                "errors": [],
            }
        finally:
            with self._lock:
                if self._active_job_keys.get(job_key) == job_id:
                    del self._active_job_keys[job_key]

    def create_scenario(
        self,
        batch_name: str,
        fixture: str = "demo60",
        seed: int = 42,
        settings_patch: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        with self._lock:
            if fixture == "clone_active":
                ctx = self.get_active_context()
                orders = [replace(o, confirmed_start_s=None, confirmed_end_s=None) for o in ctx["orders"]]
                settings = ctx["settings"]
                # A clone retains its input data, including restrictions on uploaded orders.
                src = ctx["meta"]["source_label"]
            elif fixture == "three_parcel":
                orders = three_parcel_fixture_orders()
                settings = ScenarioSettings(solver_seed=seed)
                src = "fixture_3p"
            elif fixture == "stress":
                orders = generate_stress_orders(seed=seed)
                settings = ScenarioSettings(solver_seed=seed)
                src = "fixture_stress"
            else:
                orders = generate_demo_orders(seed=seed)
                settings = ScenarioSettings(solver_seed=seed)
                src = f"demo_seed{seed}"

            if settings_patch:
                settings = self._apply_patch_to_settings(settings, settings_patch)

            bid = f"SCN_{uuid.uuid4().hex[:8].upper()}"
            self.storage.save_batch(bid, batch_name, orders, settings, source_label=src, set_active=True)
            plans, _, _ = self._compute_all_plans(orders, settings, contact_count=0)
            snap_id, ver = self.storage.save_plan_snapshot(
                batch_id=bid,
                trigger_reason=f"Created scenario '{batch_name}'",
                settings=settings,
                orders=orders,
                plans=plans,
                contact_count=0,
            )
            return {"batch_id": bid, "snapshot_id": snap_id, "version_num": ver}

    def _apply_patch_to_settings(self, base: ScenarioSettings, patch: dict[str, Any]) -> ScenarioSettings:
        clear_prev = bool(patch.get("clear_failure_prevalence_target", False))
        updates = {k: v for k, v in patch.items() if v is not None and k != "clear_failure_prevalence_target"}
        if clear_prev:
            updates["failure_prevalence_target"] = None
        new_s = replace(base, **updates)
        if is_public_demo():
            from raahi.travel import validate_public_routing_settings

            validate_public_routing_settings(new_s)
        if new_s.shift_end_s <= new_s.shift_start_s:
            raise ValueError("shift_end_s must be strictly after shift_start_s.")
        return new_s

    def update_scenario_settings(self, batch_id: str, patch: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            loaded = self.storage.load_batch(batch_id)
            if loaded is None:
                raise KeyError(f"Scenario '{batch_id}' not found.")
            _, orders, cur_settings = loaded
            new_settings = self._apply_patch_to_settings(cur_settings, patch)
            self.storage.update_settings(batch_id, new_settings)
            ctx = self.get_active_context(batch_id=batch_id)
            return {
                "batch_id": batch_id,
                "settings": asdict(new_settings),
                "stale_plans": ctx["stale_plans"],
            }

    def get_active_context(self, batch_id: str | None = None) -> dict[str, Any]:
        with self._lock:
            bid = batch_id or self.ensure_initialized()
            loaded = self.storage.load_batch(bid)
            if loaded is None:
                raise KeyError(f"Scenario '{bid}' not found.")
            meta, orders, saved_settings = loaded
            latest_snap = self.storage.load_latest_snapshot(bid)
            if latest_snap is None:
                plans, matrix, rb = self._compute_all_plans(orders, saved_settings, contact_count=0)
                self.storage.save_plan_snapshot(
                    bid, "Initial plan run", saved_settings, orders, plans, contact_count=0
                )
                latest_snap = self.storage.load_latest_snapshot(bid)
                assert latest_snap is not None

            plans = {k: deserialize_plan(v) for k, v in latest_snap["plans_raw"].items()}
            snap_settings: ScenarioSettings = latest_snap["settings"]
            eff_orders = calibrate_orders_for_prevalence(orders, snap_settings.failure_prevalence_target, seed=42)
            matrix = build_travel_matrix(
                eff_orders,
                snap_settings,
                generated_date=eff_orders[0].date,
                cache_dir=self.cache_dir,
                use_memory_cache=self._use_global_travel_cache(),
            )
            rb, prev_meta = self.get_risk_bundle(snap_settings.failure_prevalence_target, snap_settings.review_threshold)
            plans = self._ensure_baselines_in_plans(plans, orders, matrix, snap_settings, rb)

            cur_sig = _settings_signature(saved_settings, orders)
            snap_confs = latest_snap["confirmations"]
            snap_sig = hashlib.sha256(
                json.dumps(
                    {"settings": asdict(snap_settings), "confirmations": snap_confs, "n": len(orders)},
                    sort_keys=True,
                ).encode("utf-8")
            ).hexdigest()[:16]
            stale = cur_sig != snap_sig

            return {
                "batch_id": bid,
                "meta": meta,
                "orders": orders,
                "effective_orders": eff_orders,
                "settings": saved_settings,
                "snapshot_settings": snap_settings,
                "snapshot_id": latest_snap["snapshot_id"],
                "snapshot_version": latest_snap["version_num"],
                "contact_count": latest_snap["contact_count"],
                "plans": plans,
                "matrix": matrix,
                "risk_bundle": rb,
                "prevalence_meta": prev_meta,
                "stale_plans": stale,
            }

    def start_optimisation_job(
        self,
        batch_id: str | None = None,
        sync: bool = False,
        allow_parcel_split: bool = True,
    ) -> dict[str, Any]:
        with self._lock:
            bid = batch_id or self.ensure_initialized()
            loaded = self.storage.load_batch(bid)
            if loaded is None:
                raise KeyError(f"Batch '{bid}' not found.")
            _, orders, settings = loaded
            job_key = f"{_settings_signature(settings, orders)}:{int(allow_parcel_split)}"

            if not sync and job_key in self._active_job_keys:
                existing_id = self._active_job_keys[job_key]
                existing = self._jobs.get(existing_id)
                if existing and existing["status"] in ("queued", "running"):
                    return {**existing, "deduplicated": True}

            if is_public_demo() and len(self._active_job_keys) >= 2:
                raise RuntimeError("Public demo optimisation queue is full.")

            job_id = f"JOB_{uuid.uuid4().hex[:10].upper()}"
            job_rec: dict[str, Any] = {
                "job_id": job_id,
                "batch_id": bid,
                "status": "queued",
                "progress_pct": 0,
                "stage": "Queued",
                "snapshot_id": None,
                "version_num": None,
                "error": None,
                "created_at_ist": now_ist_iso(),
                "deduplicated": False,
            }
            self._jobs[job_id] = job_rec
            self._active_job_keys[job_key] = job_id

        def _run() -> None:
            def _progress(pct: int, stage: str) -> None:
                with self._lock:
                    self._jobs[job_id]["status"] = "running"
                    self._jobs[job_id]["progress_pct"] = pct
                    self._jobs[job_id]["stage"] = stage

            try:
                with self._lock:
                    self._jobs[job_id]["status"] = "running"
                    self._jobs[job_id]["progress_pct"] = 5
                    self._jobs[job_id]["stage"] = "Preparing batch"
                    _, cur_orders, cur_settings = self.storage.load_batch(bid)  # type: ignore[misc]
                    c_cnt = sum(1 for o in cur_orders if o.has_confirmation)

                plans, _, _ = self._compute_all_plans(
                    cur_orders,
                    cur_settings,
                    contact_count=c_cnt,
                    allow_parcel_split=allow_parcel_split,
                    progress_cb=_progress,
                )
                with self._lock:
                    snap_id, ver = self.storage.save_plan_snapshot(
                        batch_id=bid,
                        trigger_reason="Optimisation job",
                        settings=cur_settings,
                        orders=cur_orders,
                        plans=plans,
                        contact_count=c_cnt,
                    )
                    self._jobs[job_id]["status"] = "completed"
                    self._jobs[job_id]["progress_pct"] = 100
                    self._jobs[job_id]["stage"] = "Completed"
                    self._jobs[job_id]["snapshot_id"] = snap_id
                    self._jobs[job_id]["version_num"] = ver
            except Exception as exc:
                with self._lock:
                    self._jobs[job_id]["status"] = "failed"
                    self._jobs[job_id]["stage"] = "Failed"
                    self._jobs[job_id]["error"] = str(exc)
            finally:
                with self._lock:
                    if self._active_job_keys.get(job_key) == job_id:
                        del self._active_job_keys[job_key]

        if sync:
            _run()
            return dict(self._jobs[job_id])

        self._executor.submit(_run)
        return dict(self._jobs[job_id])

    def get_job_status(self, job_id: str) -> dict[str, Any] | None:
        with self._lock:
            job = self._jobs.get(job_id)
            return dict(job) if job else None

    def confirm_availability_and_replan(
        self, order_id: str, conf_start_ist: str, conf_end_ist: str
    ) -> tuple[bool, dict[str, Any]]:
        try:
            cs = ist_to_seconds(conf_start_ist)
            ce = ist_to_seconds(conf_end_ist)
        except ValueError as exc:
            return False, {"detail": str(exc)}

        if ce <= cs:
            return False, {"detail": "Confirmed end time must be after confirmed start time."}

        with self._lock:
            ctx = self.get_active_context()
            bid = ctx["batch_id"]
            orders: list[Order] = ctx["orders"]
            settings: ScenarioSettings = ctx["settings"]
            target = next((o for o in orders if o.order_id == order_id), None)
            if target is None:
                return False, {"detail": f"Order '{order_id}' not found in active batch."}

            eff_s = max(target.window_start_s, cs)
            eff_e = min(target.window_end_s, ce)
            min_svc_s = (settings.entry_service_min + settings.per_parcel_service_min) * 60
            if eff_s > eff_e - min_svc_s:
                return False, {
                    "detail": (
                        f"Confirmed window {conf_start_ist}–{conf_end_ist} has insufficient intersection "
                        f"(< {min_svc_s // 60} min) with promised window "
                        f"{seconds_to_ist(target.window_start_s)}–{seconds_to_ist(target.window_end_s)} local time."
                    )
                }

            self.storage.apply_confirmation(bid, order_id, eff_s, eff_e)
            updated_orders = [
                replace(o, confirmed_start_s=eff_s, confirmed_end_s=eff_e) if o.order_id == order_id else o
                for o in orders
            ]
            contact_count = sum(1 for o in updated_orders if o.has_confirmation)
            plans, _, _ = self._compute_all_plans(updated_orders, settings, contact_count=contact_count)
            snap_id, ver = self.storage.save_plan_snapshot(
                batch_id=bid,
                trigger_reason=f"Confirmed {order_id} ({seconds_to_ist(eff_s)}–{seconds_to_ist(eff_e)})",
                settings=settings,
                orders=updated_orders,
                plans=plans,
                contact_count=contact_count,
            )
            return True, {
                "order_id": order_id,
                "confirmed_start_ist": seconds_to_ist(eff_s),
                "confirmed_end_ist": seconds_to_ist(eff_e),
                "contact_count": contact_count,
                "snapshot_id": snap_id,
                "version_num": ver,
            }

    def restore_snapshot(self, snapshot_id: str) -> tuple[bool, dict[str, Any]]:
        with self._lock:
            snap = self.storage.load_snapshot(snapshot_id)
            if snap is None:
                return False, {"detail": f"Snapshot '{snapshot_id}' not found."}
            bid = snap["batch_id"]
            restored_settings: ScenarioSettings = snap["settings"]
            self.storage.update_settings(bid, restored_settings)
            self.storage.restore_confirmations(bid, snap["confirmations"])
            _, restored_orders, _ = self.storage.load_batch(bid)  # type: ignore[misc]
            restored_plans = {k: deserialize_plan(v) for k, v in snap["plans_raw"].items()}
            new_id, new_ver = self.storage.save_plan_snapshot(
                batch_id=bid,
                trigger_reason=f"Restored v{snap['version_num']} ({snap['trigger_reason']})",
                settings=restored_settings,
                orders=restored_orders,
                plans=restored_plans,
                contact_count=snap["contact_count"],
            )
            return True, {
                "restored_version": snap["version_num"],
                "new_snapshot_id": new_id,
                "new_version_num": new_ver,
            }

    def get_route_geometries(self, plan_name: str = "D") -> dict[str, Any]:
        ctx = self.get_active_context()
        plans: dict[str, PlanResult] = ctx["plans"]
        plan = plans.get(plan_name, plans["D"])
        settings: ScenarioSettings = ctx["snapshot_settings"]
        matrix: TravelMatrix = ctx["matrix"]

        routes_out = []
        any_fallback = matrix.fallback_used
        any_cache_hit = matrix.cache_hit
        fallback_reasons = [matrix.fallback_reason] if matrix.fallback_reason else []

        for r in plan.routes:
            if r.stops:
                waypoints = [(settings.depot_lat, settings.depot_lon)]
                for s in r.stops:
                    waypoints.append((s.lat, s.lon))
                waypoints.append((settings.depot_lat, settings.depot_lon))
            else:
                waypoints = [(settings.depot_lat, settings.depot_lon)]

            geom = get_route_geometry(
                waypoints,
                settings,
                cache_dir=self.cache_dir,
                use_memory_cache=self._use_global_travel_cache(),
            )
            if geom.get("cache_hit"):
                any_cache_hit = True
            if geom["fallback_used"]:
                any_fallback = True
                if geom["fallback_reason"]:
                    fallback_reasons.append(geom["fallback_reason"])

            routes_out.append(
                {
                    "rider_id": r.rider_id,
                    "geometry_source": geom["geometry_source"],
                    "cache_hit": bool(geom.get("cache_hit", False)),
                    "coordinates": geom["coordinates"],
                    "stop_count": len(r.stops),
                    "parcel_count": sum(len(s.order_ids) for s in r.stops),
                    "distance_km": round(r.total_distance_m / 1000.0, 2),
                    "paid_min": round(r.total_paid_s / 60.0, 1),
                    "departure_ist": seconds_to_ist(r.departure_s),
                    "return_ist": seconds_to_ist(r.return_arrival_s),
                    "peak_load_g": r.peak_load_g,
                    "capacity_g": settings.rider_capacity_g,
                }
            )

        routing_mode = classify_routing_mode(
            settings.routing_provider, matrix.is_estimated, any_fallback, any_cache_hit
        )

        return {
            "plan_name": plan.plan_name,
            "depot": {
                "depot_id": settings.depot_id,
                "depot_name": settings.depot_name,
                "lat": settings.depot_lat,
                "lon": settings.depot_lon,
            },
            "routing_provider": settings.routing_provider,
            "routing_mode": routing_mode,
            "cache_hit": any_cache_hit,
            "matrix_source": matrix.source,
            "is_estimated": matrix.is_estimated,
            "fallback_used": any_fallback,
            "fallback_reason": "; ".join(dict.fromkeys(fallback_reasons)),
            "attribution": "Map & road geometry © OpenStreetMap contributors / OSRM (static road network, not live traffic)"
            if settings.routing_provider == "osrm" and not any_fallback
            else "Offline Haversine × detour schematic geometry (Estimated distances · simulated travel times)",
            "routes": routes_out,
        }

    def get_benchmark_summary(self) -> dict[str, Any]:
        """Return Phase 2A/2B benchmark statistics + active risk model calibration metrics."""
        ctx = self.get_active_context()
        rb: RiskModelBundle = ctx["risk_bundle"]
        prev_meta: dict[str, float] = ctx["prevalence_meta"]

        model_evals = []
        if rb.available:
            for k in ("train", "val", "test"):
                ev = rb.split_evaluations[k]
                model_evals.append(
                    {
                        "split": ev.split_name,
                        "date_range": ev.date_range,
                        "sample_size": ev.sample_size,
                        "failure_prevalence": round(ev.failure_prevalence, 4),
                        "precision": round(ev.precision, 4) if ev.precision is not None else None,
                        "recall": round(ev.recall, 4) if ev.recall is not None else None,
                        "average_precision": round(ev.average_precision, 4) if ev.average_precision is not None else None,
                        "brier_score": round(ev.brier_score, 4) if ev.brier_score is not None else None,
                        "baseline_brier_score": round(ev.baseline_brier_score, 4) if ev.baseline_brier_score is not None else None,
                        "brier_improvement_pct": round(ev.brier_improvement_pct, 2) if ev.brier_improvement_pct is not None else None,
                        "undefined_notes": ev.undefined_notes,
                        "risk_band_table": ev.risk_band_table,
                    }
                )

        # Static benchmark reference extracted from audited Phase 2A/2B runs
        bench_30seed = [
            {"method": "S1 · Sequential Time NN (Primary)", "total_mean_rs": 2415.71, "std_rs": 179.07, "ci95_low_rs": 2348.85, "ci95_high_rs": 2482.58, "median_rs": 2416.57, "km_mean": 50.38, "paid_min_mean": 509.6, "wait_min_mean": 58.5, "exp_fail_mean": 19.92, "runtime_ms": 189.9, "complete_batches": "30/30"},
            {"method": "A · Round-Robin NN (Spec Baseline)", "total_mean_rs": 2966.42, "std_rs": 318.69, "ci95_low_rs": 2847.42, "ci95_high_rs": 3085.42, "median_rs": 2927.86, "km_mean": 79.15, "paid_min_mean": 717.8, "wait_min_mean": 180.5, "exp_fail_mean": 20.24, "runtime_ms": 149.5, "complete_batches": "29/30"},
            {"method": "S3 · Clarke-Wright CVRP-TW", "total_mean_rs": 2708.46, "std_rs": 192.23, "ci95_low_rs": 2636.68, "ci95_high_rs": 2780.24, "median_rs": 2722.84, "km_mean": 31.91, "paid_min_mean": 700.6, "wait_min_mean": 304.8, "exp_fail_mean": 19.66, "runtime_ms": 16.0, "complete_batches": "30/30"},
            {"method": "S2 · Geo Sweep + NN", "total_mean_rs": 2597.80, "std_rs": 230.20, "ci95_low_rs": 2511.84, "ci95_high_rs": 2683.76, "median_rs": 2609.19, "km_mean": 53.47, "paid_min_mean": 575.7, "wait_min_mean": 115.3, "exp_fail_mean": 20.54, "runtime_ms": 101.3, "complete_batches": "30/30"},
            {"method": "B · PyVRP Singletons", "total_mean_rs": 2050.39, "std_rs": 128.93, "ci95_low_rs": 2002.25, "ci95_high_rs": 2098.54, "median_rs": 2053.21, "km_mean": 33.23, "paid_min_mean": 399.9, "wait_min_mean": 0.2, "exp_fail_mean": 18.63, "runtime_ms": 2117.9, "complete_batches": "30/30"},
            {"method": "C · PyVRP Grouped", "total_mean_rs": 1754.59, "std_rs": 141.23, "ci95_low_rs": 1701.86, "ci95_high_rs": 1807.33, "median_rs": 1780.41, "km_mean": 34.30, "paid_min_mean": 279.2, "wait_min_mean": 0.1, "exp_fail_mean": 17.65, "runtime_ms": 390.3, "complete_batches": "30/30"},
            {"method": "D · Risk-Aware Rescheduling", "total_mean_rs": 1584.48, "std_rs": 107.62, "ci95_low_rs": 1544.29, "ci95_high_rs": 1624.66, "median_rs": 1569.94, "km_mean": 38.23, "paid_min_mean": 294.6, "wait_min_mean": 3.8, "exp_fail_mean": 14.04, "runtime_ms": 23.2, "complete_batches": "30/30"},
        ]

        scalability = [
            {"num_orders": 50, "num_riders": 4, "matrix_ms": 1.4, "s1_rs": 2282.75, "s1_ms": 158.3, "plan_b_rs": 1521.09, "plan_b_ms": 1944.6, "plan_c_rs": 1403.11, "plan_c_ms": 349.1, "plan_d_rs": 1306.26, "plan_d_ms": 51.9, "coverage": "100%"},
            {"num_orders": 100, "num_riders": 7, "matrix_ms": 4.3, "s1_rs": 3976.31, "s1_ms": 630.9, "plan_b_rs": 3536.39, "plan_b_ms": 1866.2, "plan_c_rs": 3037.13, "plan_c_ms": 925.4, "plan_d_rs": 2720.21, "plan_d_ms": 72.4, "coverage": "100%"},
            {"num_orders": 250, "num_riders": 17, "matrix_ms": 13.5, "s1_rs": 9718.63, "s1_ms": 3588.7, "plan_b_rs": 8794.00, "plan_b_ms": 2205.9, "plan_c_rs": 7873.85, "plan_c_ms": 3027.9, "plan_d_rs": 7234.53, "plan_d_ms": 179.0, "coverage": "100%"},
            {"num_orders": 500, "num_riders": 34, "matrix_ms": 71.3, "s1_rs": 17344.81, "s1_ms": 15872.2, "plan_b_rs": 15808.38, "plan_b_ms": 4287.1, "plan_c_rs": 13597.00, "plan_c_ms": 5236.6, "plan_d_rs": 12952.76, "plan_d_ms": 413.0, "coverage": "100%"},
        ]

        sensitivity = [
            {"dimension": "Fuel / Travel", "setting": "₹2.0/km", "s1_rs": 2251.51, "plan_c_rs": 1708.86, "plan_d_rs": 1626.94, "saving_s1_d_per_order": 10.41},
            {"dimension": "Fuel / Travel", "setting": "₹4.0/km (Default)", "s1_rs": 2354.00, "plan_c_rs": 1773.91, "plan_d_rs": 1715.69, "saving_s1_d_per_order": 10.64},
            {"dimension": "Fuel / Travel", "setting": "₹8.0/km", "s1_rs": 2558.97, "plan_c_rs": 1918.93, "plan_d_rs": 1805.24, "saving_s1_d_per_order": 12.56},
            {"dimension": "Fuel / Travel", "setting": "₹12.0/km", "s1_rs": 2763.93, "plan_c_rs": 2054.01, "plan_d_rs": 1948.40, "saving_s1_d_per_order": 13.59},
            {"dimension": "Labour Rate", "setting": "₹1.0/min", "s1_rs": 1900.23, "plan_c_rs": 1487.81, "plan_d_rs": 1340.48, "saving_s1_d_per_order": 9.33},
            {"dimension": "Labour Rate", "setting": "₹4.0/min", "s1_rs": 3261.53, "plan_c_rs": 2361.01, "plan_d_rs": 2250.30, "saving_s1_d_per_order": 16.85},
            {"dimension": "Labour Rate", "setting": "₹6.0/min", "s1_rs": 4169.07, "plan_c_rs": 2943.15, "plan_d_rs": 2841.44, "saving_s1_d_per_order": 22.13},
            {"dimension": "Retry Cost", "setting": "₹0.0", "s1_rs": 1112.50, "plan_c_rs": 722.19, "plan_d_rs": 722.19, "saving_s1_d_per_order": 6.51},
            {"dimension": "Retry Cost", "setting": "₹30.0", "s1_rs": 1733.25, "plan_c_rs": 1248.05, "plan_d_rs": 1196.57, "saving_s1_d_per_order": 8.94},
            {"dimension": "Retry Cost", "setting": "₹120.0", "s1_rs": 3595.50, "plan_c_rs": 2825.64, "plan_d_rs": 2499.90, "saving_s1_d_per_order": 18.26},
            {"dimension": "Retry Cost", "setting": "₹180.0", "s1_rs": 4836.99, "plan_c_rs": 3877.36, "plan_d_rs": 3332.17, "saving_s1_d_per_order": 25.08},
            {"dimension": "Traffic", "setting": "25 km/h × 1.15", "s1_rs": 2231.46, "plan_c_rs": 1696.29, "plan_d_rs": 1587.73, "saving_s1_d_per_order": 10.73},
            {"dimension": "Traffic", "setting": "15 km/h × 1.45", "s1_rs": 2859.17, "plan_c_rs": 1892.34, "plan_d_rs": 1878.38, "saving_s1_d_per_order": 16.35},
            {"dimension": "Traffic", "setting": "12 km/h × 1.60", "s1_rs": 2779.22, "plan_c_rs": 2046.24, "plan_d_rs": 1974.44, "saving_s1_d_per_order": 13.41},
            {"dimension": "Availability", "setting": "Narrow ≤2h windows", "s1_rs": 2536.73, "plan_c_rs": 1922.23, "plan_d_rs": 1913.96, "saving_s1_d_per_order": 10.38},
        ]

        prevalence_scenarios = [
            {"target_pct": 10, "achieved_pct": 10.17, "test_brier": 0.0762, "baseline_brier": 0.0806, "test_ap": 0.2155, "s1_rs": 1472.32, "plan_c_rs": 1018.27, "plan_d_rs": 978.63, "saving_s1_d_per_order": 8.23},
            {"target_pct": 15, "achieved_pct": 15.14, "test_brier": 0.1138, "baseline_brier": 0.1250, "test_ap": 0.3305, "s1_rs": 1652.20, "plan_c_rs": 1174.08, "plan_d_rs": 1106.87, "saving_s1_d_per_order": 9.09},
            {"target_pct": 20, "achieved_pct": 19.84, "test_brier": 0.1330, "baseline_brier": 0.1491, "test_ap": 0.3946, "s1_rs": 1793.38, "plan_c_rs": 1299.02, "plan_d_rs": 1215.34, "saving_s1_d_per_order": 9.63},
            {"target_pct": 30, "achieved_pct": 30.16, "test_brier": 0.1737, "baseline_brier": 0.2049, "test_ap": 0.5425, "s1_rs": 2144.08, "plan_c_rs": 1592.78, "plan_d_rs": 1489.41, "saving_s1_d_per_order": 10.91},
            {"target_pct": 40, "achieved_pct": 40.12, "test_brier": 0.1985, "baseline_brier": 0.2380, "test_ap": 0.6514, "s1_rs": 2599.99, "plan_c_rs": 2013.00, "plan_d_rs": 1955.30, "saving_s1_d_per_order": 10.74},
        ]

        return {
            "active_scenario_batch_id": ctx["batch_id"],
            "active_model_version": rb.model_version,
            "active_prevalence_meta": prev_meta,
            "model_evaluations": model_evals,
            "bench_30_seed": bench_30seed,
            "scalability": scalability,
            "sensitivity": sensitivity,
            "prevalence_scenarios": prevalence_scenarios,
            "assumptions_and_limitations": [
                "Benchmark tables report synthetic simulation runs (seed=42 and seeds=100..129) separate from the currently active scenario.",
                "Estimated savings assume each failed first attempt succeeds on one retry at the configured retry charge and ignore shared retry stops.",
                "Under active_route payment, 1,844.9 rider-minutes (30.75 cumulative rider-hours) of shift idle outside active routes are unbilled; fixed_shift payroll removes minute-based labour savings.",
                "OSRM uses static OpenStreetMap road data and car/driving profile (not live traffic or motorcycle lane filtering); offline mode uses Haversine × detour.",
                "Actual delivery outcomes in Rider View are persisted separately and never labeled as predicted savings.",
            ],
        }

    # ==================================================================
    # Phase 4: Delivery Simulation, Disruptions, Customer Portal & Demo
    # ==================================================================

    def _collect_route_geoms_for_sim(
        self, plan: PlanResult, settings: ScenarioSettings
    ) -> dict[str, list[list[float]]]:
        geoms: dict[str, list[list[float]]] = {}
        for r in plan.routes:
            if not r.stops:
                geoms[r.rider_id] = []
                continue
            wps = [(settings.depot_lat, settings.depot_lon)]
            for s in r.stops:
                wps.append((s.lat, s.lon))
            wps.append((settings.depot_lat, settings.depot_lon))
            g = get_route_geometry(
                wps,
                settings,
                cache_dir=self.cache_dir,
                use_memory_cache=self._use_global_travel_cache(),
            )
            geoms[r.rider_id] = g["coordinates"]
        return geoms

    def _persist_sim(self, state: SimulationState) -> None:
        self.storage.save_simulation(
            sim_id=state.sim_id,
            batch_id=state.batch_id,
            status=state.status,
            sim_time_s=state.sim_time_s,
            speed=state.speed,
            state_payload=serialize_sim_state(state),
            set_active=True,
        )

    def get_or_init_simulation(self, reset: bool = False, batch_id: str | None = None) -> SimulationState:
        with self._lock:
            ctx = self.get_active_context(batch_id=batch_id)
            active_bid = ctx["batch_id"]
            if not reset:
                if self._active_sim is not None and self._active_sim.batch_id == active_bid:
                    return self._active_sim
                persisted_sid = self.storage.get_active_sim_id()
                if persisted_sid:
                    loaded = self.storage.load_simulation(persisted_sid)
                    if loaded and loaded["batch_id"] == active_bid:
                        self._active_sim = deserialize_sim_state(loaded["state"])
                        return self._active_sim

            plan_d: PlanResult = ctx["plans"]["D"]
            settings: ScenarioSettings = ctx["snapshot_settings"]
            geoms = self._collect_route_geoms_for_sim(plan_d, settings)
            state = init_simulation_state(
                batch_id=active_bid,
                orders=ctx["effective_orders"],
                active_plan=plan_d,
                settings=settings,
                matrix=ctx["matrix"],
                route_geometries=geoms,
            )
            ensure_customer_tokens_for_batch(self.storage, active_bid, ctx["effective_orders"])
            self._active_sim = state
            self._persist_sim(state)
            return state

    def reset_simulation(self, batch_id: str | None = None) -> SimulationState:
        return self.get_or_init_simulation(reset=True, batch_id=batch_id)

    def _versioned_simulation_result(self, result: dict[str, Any], state: SimulationState) -> dict[str, Any]:
        """Return one immutable, post-action state after geometry and settlement."""
        response = copy.deepcopy({k: v for k, v in result.items() if k != "simulation"})
        response["simulation"] = self._snapshot_sequencer.capture(settle_and_evaluate_simulation(state))
        self._persist_sim(state)
        return response

    def get_simulation_snapshot(self) -> dict[str, Any]:
        with self._lock:
            state = self.get_or_init_simulation()
            previous_event_seq = state.event_seq
            moved = advance_clock_wall(state)
            view = settle_and_evaluate_simulation(state)
            if moved > 0 or previous_event_seq != state.event_seq:
                self._persist_sim(state)
            return self._snapshot_sequencer.capture(view)

    def control_simulation(
        self,
        action: str,
        speed: int | None = None,
        tick_seconds: int | None = None,
    ) -> dict[str, Any]:
        with self._lock:
            if action == "reset":
                state = self.reset_simulation()
                view = settle_and_evaluate_simulation(state)
                self._persist_sim(state)
                return self._snapshot_sequencer.capture(view)

            state = self.get_or_init_simulation()
            import time as _time

            if action in ("start", "resume", "tick", "next_event"):
                require_clock_advance_allowed(state)

            if action == "start":
                if state.status in ("idle", "paused"):
                    state.status = "running"
                    state.last_tick_mono = _time.monotonic()
                    append_timeline_event(
                        state,
                        event_type="simulation_started",
                        title="Simulation Started",
                        summary=f"Dispatch clock running at {state.speed}x speed from {seconds_to_ist(state.sim_time_s)} local time.",
                    )
            elif action == "pause":
                advance_clock_wall(state)
                state.status = "paused"
                append_timeline_event(
                    state,
                    event_type="simulation_paused",
                    title="Simulation Paused",
                    summary=f"Simulation clock paused at {seconds_to_ist(state.sim_time_s)} local time.",
                )
            elif action == "resume":
                if state.status != "completed":
                    state.status = "running"
                    state.last_tick_mono = _time.monotonic()
                    append_timeline_event(
                        state,
                        event_type="simulation_resumed",
                        title="Simulation Resumed",
                        summary=f"Simulation clock resumed at {seconds_to_ist(state.sim_time_s)} local time ({state.speed}x).",
                    )
            elif action == "set_speed":
                advance_clock_wall(state)
                if speed not in ALLOWED_SIM_SPEEDS:
                    raise ValueError(f"Unsupported simulation speed {speed}; choose from {ALLOWED_SIM_SPEEDS}.")
                state.speed = int(speed)
                append_timeline_event(
                    state,
                    event_type="speed_changed",
                    title=f"Speed Changed to {state.speed}x",
                    summary=f"Updated simulation speed multiplier to {state.speed}x at {seconds_to_ist(state.sim_time_s)} local time.",
                )
            elif action == "tick":
                step = int(tick_seconds or 60)
                state.sim_time_s = min(state.settings.shift_end_s + 3600, state.sim_time_s + step)
                state.last_tick_mono = _time.monotonic()
            elif action == "next_event":
                nxt = find_next_event_time(state)
                if nxt is not None:
                    state.sim_time_s = nxt
                    state.last_tick_mono = _time.monotonic()
                    append_timeline_event(
                        state,
                        event_type="advanced_to_event",
                        title=f"Advanced to {seconds_to_ist(nxt)} local time",
                        summary=f"Stepped clock directly to next scheduled delivery/route event at {seconds_to_ist(nxt)} local time.",
                    )
            else:
                raise ValueError(f"Unsupported simulation action '{action}'.")

            view = settle_and_evaluate_simulation(state)
            self._persist_sim(state)
            return self._snapshot_sequencer.capture(view)

    def incident_request(self, *, report=None, incident_id=None, action=None, decision=None):
        with self._lock:
            if self._closed:
                raise ValueError("Session expired. Reload the simulation.")
            state = self._active_sim
            if state is None or state.batch_id != self.storage.get_active_batch_id():
                state = self.get_or_init_simulation()
            if self.storage.get_batch_source_label(state.batch_id) == "csv_upload":
                raise ValueError("Incident reporting is available only for simulated scenarios.")
            if report is None and action is None:
                if incident_id:
                    return incidents.public(incidents.find(state, incident_id), state)
                return [incidents.public(item, state) for item in reversed(state.incidents.values())]
            staged = copy.deepcopy(state)
            if report is not None:
                if is_public_demo():
                    now = time.monotonic()
                    while self._incident_requests and self._incident_requests[0] <= now - 60:
                        self._incident_requests.popleft()
                    if len(self._incident_requests) >= 10:
                        from fastapi import HTTPException
                        raise HTTPException(429, "Report limit reached. Retry in a minute.")
                    self._incident_requests.append(now)
                result = incidents.submit(staged, report)
            else:
                if action == "propose-recovery":
                    advance_clock_wall(staged)
                    settle_and_evaluate_simulation(staged)
                result = {"incident": incidents.act(staged, incident_id, action, decision, self._incident_recovery)}
                if action == "propose-recovery":
                    result["simulation"] = self._snapshot_sequencer.capture(settle_and_evaluate_simulation(staged))
            self._persist_sim(staged)
            self._active_sim = staged
            return result

    def _incident_recovery(self, state, event, params):
        rb, _ = self.get_risk_bundle(state.settings.failure_prevalence_target, state.settings.review_threshold)
        return trigger_disruption(state, rb, event, params)["proposal"]

    def trigger_sim_disruption(
        self,
        event_type: str,
        params: dict[str, Any],
        idempotency_key: str | None = None,
    ) -> dict[str, Any]:
        with self._lock:
            state = self.get_or_init_simulation()
            advance_clock_wall(state)
            rb, _ = self.get_risk_bundle(state.settings.failure_prevalence_target, state.settings.review_threshold)
            res = trigger_disruption(state, rb, event_type, params, idempotency_key=idempotency_key)
            # Also ensure any newly inserted urgent order gets a customer tracking token
            ensure_customer_tokens_for_batch(self.storage, state.batch_id, state.orders)
            return self._versioned_simulation_result(res, state)

    def accept_sim_proposal(self, proposal_id: str | None = None) -> dict[str, Any]:
        with self._lock:
            state = copy.deepcopy(self.get_or_init_simulation())
            res = accept_pending_proposal(state, proposal_id)
            incidents.finish(state, res["proposal_id"], True)
            state.route_geometries = self._collect_route_geoms_for_sim(state.active_plan, state.settings)
            result = self._versioned_simulation_result(res, state)
            self._active_sim = state
            return result

    def reject_sim_proposal(self, proposal_id: str | None = None) -> dict[str, Any]:
        with self._lock:
            state = copy.deepcopy(self.get_or_init_simulation())
            res = reject_pending_proposal(state, proposal_id)
            incidents.finish(state, res["proposal_id"], False)
            result = self._versioned_simulation_result(res, state)
            self._active_sim = state
            return result

    def restore_sim_previous_plan(self) -> dict[str, Any]:
        with self._lock:
            state = self.get_or_init_simulation()
            res = restore_previous_plan(state)
            state.route_geometries = self._collect_route_geoms_for_sim(state.active_plan, state.settings)
            return self._versioned_simulation_result(res, state)

    def list_customer_demo_tokens(self) -> list[dict[str, str]]:
        with self._lock:
            state = self.get_or_init_simulation()
            mapping = ensure_customer_tokens_for_batch(self.storage, state.batch_id, state.orders)
            return [
                {
                    "order_id": o.order_id,
                    "entrance_id": o.entrance_id,
                    "token": mapping[o.order_id],
                    "status": state.order_states[o.order_id].status if o.order_id in state.order_states else "pending",
                }
                for o in state.orders
            ]

    def customer_token_batch(self) -> dict[str, Any]:
        with self._lock:
            state = self.get_or_init_simulation()
            return {"batch_id": state.batch_id, "tokens": self.list_customer_demo_tokens()}

    def get_customer_track_view(self, token: str) -> dict[str, Any] | None:
        with self._lock:
            state = self.get_or_init_simulation()
            previous_event_seq = state.event_seq
            moved = advance_clock_wall(state)
            settle_and_evaluate_simulation(state)
            if moved > 0 or previous_event_seq != state.event_seq:
                self._persist_sim(state)
            rb, _ = self.get_risk_bundle(state.settings.failure_prevalence_target, state.settings.review_threshold)
            view = build_customer_portal_view(token, self.storage, state, rb)
            if view is not None:
                source_label = self.storage.get_batch_source_label(state.batch_id)
                view["dataset_kind"] = "custom" if source_label == "csv_upload" else region_metadata(state.settings)["kind"]
                view["region"] = region_metadata(state.settings)
            return self._snapshot_sequencer.capture(view) if view is not None else None

    def submit_customer_portal_action(
        self,
        token: str,
        action: str,
        payload: dict[str, Any],
    ) -> tuple[bool, dict[str, Any]]:
        with self._lock:
            state = self.get_or_init_simulation()
            previous_event_seq = state.event_seq
            moved = advance_clock_wall(state)
            settle_and_evaluate_simulation(state)
            rb, _ = self.get_risk_bundle(state.settings.failure_prevalence_target, state.settings.review_threshold)
            ok, res = handle_customer_action(token, action, payload, self.storage, state, rb)
            if ok or moved > 0 or previous_event_seq != state.event_seq:
                self._persist_sim(state)
            if ok and res.get("customer_view") is not None:
                res = copy.deepcopy(res)
                source = self.storage.get_batch_source_label(state.batch_id)
                res["customer_view"]["region"] = region_metadata(state.settings)
                res["customer_view"]["dataset_kind"] = "custom" if source == "csv_upload" else region_metadata(state.settings)["kind"]
                res["customer_view"] = self._snapshot_sequencer.capture(res["customer_view"])
            return ok, res

    def get_demo_mode(self) -> dict[str, Any]:
        with self._lock:
            state = self.get_or_init_simulation()
            return get_demo_mode_status(state)

    def run_demo_mode_step(self, step_num: int) -> dict[str, Any]:
        with self._lock:
            state = self.get_or_init_simulation()
            rb, _ = self.get_risk_bundle(state.settings.failure_prevalence_target, state.settings.review_threshold)
            if state.settings.region_id != "bengaluru":
                raise ValueError("Guided demo is only supported on the original Bengaluru scenario.")
            if step_num != 1 and any(i["status"] == "proposal_pending" for i in state.incidents.values()):
                raise ValueError("Review the incident proposal before continuing the guided demo.")
            res = execute_demo_step(self, state, rb, step_num)
            # Notice step 1 may reset _active_sim to a new SimulationState
            cur = self.get_or_init_simulation()
            return self._versioned_simulation_result(res, cur)

    def reset_demo_mode(self) -> dict[str, Any]:
        with self._lock:
            if self.get_active_context()["snapshot_settings"].region_id != "bengaluru":
                raise ValueError("Guided demo reset is only supported on the original Bengaluru scenario.")
            self.reset_demo_state()
            state = self.get_or_init_simulation(reset=True)
            return self._versioned_simulation_result(
                {"demo_mode": get_demo_mode_status(state)}, state
            )

    def recalculate_proposal_recovery(
        self, proposal_id: str, unresolved_cost_rs: float
    ) -> dict[str, Any]:
        with self._lock:
            state = self.get_or_init_simulation()
            prop = state.pending_proposal
            if prop is None or prop.get("proposal_id") != proposal_id:
                raise ValueError(f"Active pending proposal '{proposal_id}' not found.")
            state.pending_proposal = recalculate_proposal_service_recovery(prop, unresolved_cost_rs)
            return self._versioned_simulation_result({"proposal": state.pending_proposal}, state)

    def compute_roi_projection(self, req_data: BusinessRoiRequestData) -> dict[str, Any]:
        with self._lock:
            ctx = self.get_active_context()
            orders: list[Order] = ctx["effective_orders"]
            settings: ScenarioSettings = ctx["snapshot_settings"]
            rb: RiskModelBundle = ctx["risk_bundle"]
            plans: dict[str, PlanResult] = ctx["plans"]
            c_cnt: int = ctx["contact_count"]

            # A current-scenario projection must use the very same settings as the cost simulator.
            # Historical and custom projections are separate what-if calculations.
            if req_data.source_mode == "current_scenario":
                req_data = replace(req_data, payment_model=settings.payment_model,
                                   retry_cost_rs=settings.retry_cost_rs,
                                   current_cost_per_delivery_rs=None,
                                   current_failure_rate_pct=None,
                                   custom_saving_per_order_rs=None)
            eval_settings = replace(settings, payment_model=req_data.payment_model)
            bd_s1 = compute_plan_cost(plans["S1"], len(orders), 0, eval_settings, risk_available=rb.available)
            bd_d = compute_plan_cost(plans["D"], len(orders), c_cnt, eval_settings, risk_available=rb.available)
            s1_fail_pct = (bd_s1.expected_failures / max(1, len(orders))) * 100.0

            bench = self.get_benchmark_summary()["bench_30_seed"]
            s1_row = next(r for r in bench if str(r["method"]).startswith("S1"))
            d_row = next(r for r in bench if str(r["method"]).startswith("D"))
            bench_s1_ord = float(s1_row["total_mean_rs"]) / 60.0
            bench_sav_ord = (float(s1_row["total_mean_rs"]) - float(d_row["total_mean_rs"])) / 60.0
            bench_fail_pct = (float(s1_row["exp_fail_mean"]) / 60.0) * 100.0

            report = compute_business_roi(
                req=req_data,
                current_s1_cost_rs=bd_s1.expected_total_rs,
                current_d_cost_rs=bd_d.expected_total_rs,
                current_order_count=len(orders),
                current_s1_km=bd_s1.total_km,
                current_d_km=bd_d.total_km,
                current_s1_fail_pct=s1_fail_pct,
                current_retry_cost_rs=settings.retry_cost_rs,
                current_payment_model=req_data.payment_model,
                benchmark_s1_d_saving_per_order_rs=bench_sav_ord,
                benchmark_s1_cost_per_order_rs=bench_s1_ord,
                benchmark_fail_pct=bench_fail_pct,
                is_custom_upload=(ctx["meta"].get("source_label") == "csv_upload"),
            )
            issue = plan_comparison_issue(orders, plans["S1"], plans["D"], ctx["stale_plans"])
            if issue:
                uses_current_saving = req_data.source_mode == "current_scenario" or (
                    req_data.source_mode == "custom" and req_data.custom_saving_per_order_rs is None
                )
                if uses_current_saving:
                    report["projection_unavailable_reason"] = issue
                    report["selected"] = None
                    report["scenarios"] = None
                    report["assumptions"] = [
                        item for item in report["assumptions"]
                        if item["parameter"] != "Raw Benchmark Saving / Order"
                    ]
                if req_data.env_enabled:
                    report["environmental"]["enabled"] = False
                    report["environmental"]["reason"] = issue
            return report

    def get_geo_analytics(
        self,
        plan_name: str = "D",
        rider_filter: str = "all",
        min_sample_size: int = 3,
    ) -> dict[str, Any]:
        with self._lock:
            ctx = self.get_active_context()
            plan = ctx["plans"].get(plan_name, ctx["plans"]["D"])
            attempts = self.storage.list_delivery_attempts(ctx["batch_id"])
            origin = (
                "User CSV Upload"
                if ctx["meta"].get("source_label") == "csv_upload"
                else "Amazon augmented simulation" if region_metadata(ctx["snapshot_settings"])["kind"] == "amazon_augmented"
                else "Synthetic Seed Data"
            )
            return build_geographical_analytics(
                orders=ctx["effective_orders"],
                plan=plan,
                settings=ctx["snapshot_settings"],
                attempts=attempts,
                rider_filter=rider_filter,
                min_sample_size=min_sample_size,
                data_origin=origin,
            )
