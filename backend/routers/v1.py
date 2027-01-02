"""Versioned REST API router (/api/v1) for Raahi logistics platform."""

from __future__ import annotations

import asyncio
import json
import math
import sqlite3
from dataclasses import asdict
from datetime import datetime
from typing import Any

import pandas as pd
from fastapi import APIRouter, Depends, File, HTTPException, Query, Request, Response, UploadFile
from fastapi.responses import StreamingResponse
from starlette.concurrency import run_in_threadpool

from backend.config import is_csv_upload_allowed, is_public_demo
from backend.routers.incidents import router as incident_router
from backend.gps import gps_available, require_gps_role, validate_timestamp
from backend.schemas.api import (
    BusinessRoiRequest,
    CollectionPreviewRequest,
    BalancePreviewRequest,
    WalkingPreviewRequest,
    ConfirmationRequest,
    CreateScenarioRequest,
    CustomerActionRequest,
    DemoLoadRequest,
    DemoStepRequest,
    DisruptionTriggerRequest,
    GpsLocationRequest,
    GpsOutcomeRequest,
    GpsProblemRequest,
    OptimiseRequest,
    OrderOut,
    RiderOutcomeRequest,
    ScenarioSettingsPatch,
    SimControlRequest,
)
from backend.services.engine import BASE_DIR, RaahiService
from raahi.alternatives import preview_balance, preview_collection, preview_walking
from raahi.address_intelligence import review_address_pins
from raahi.business import BusinessRoiRequestData
from raahi.costs import (
    build_per_order_ledger,
    compare_plans_savings,
    compute_actual_batch_metrics,
    compute_plan_cost,
)
from raahi.inputs import dataframe_to_safe_csv_bytes, orders_to_csv_bytes, parse_orders_csv_text, template_csv_bytes
from raahi.models import Order, PlanResult, ScenarioSettings, seconds_to_ist
from raahi.live.models import planning_manifest_read_only
from raahi.storage import IST
from raahi.planning import build_review_queue
from raahi.rider_inputs import validate_riders_csv_text
from raahi.risk import RiskModelBundle
from raahi.travel import classify_routing_mode

from raahi.regions import available_scenarios, region_metadata
from raahi.amazon_evidence import amazon_evidence
from raahi.amazon_routing_evidence import amazon_routing_evidence

router = APIRouter(prefix="/api/v1", tags=["Raahi API v1"])
router.include_router(incident_router)


def get_service(request: Request) -> RaahiService:
    default: RaahiService = request.app.state.raahi_service
    sessions = getattr(request.app.state, "demo_sessions", None)
    if sessions is None:
        return default
    token = request.path_params.get("token") if request.url.path.startswith("/api/v1/customer/track/") else None
    if token:
        owner = sessions.find_customer_token(token)
        if owner is not None:
            return owner
    session_id = request.headers.get("X-Raahi-Session") or request.query_params.get("session_id")
    return sessions.get(session_id) if session_id else default


def _gps_context(svc: RaahiService, batch_id: str | None = None, snapshot_id: str | None = None) -> dict[str, Any]:
    ctx = svc.get_active_context()
    if ctx["meta"].get("source_label") != "csv_upload":
        raise HTTPException(status_code=409, detail="Real GPS requires an active custom order batch.")
    if ctx["meta"].get("planning_date") != datetime.now(IST).date().isoformat():
        raise HTTPException(status_code=409, detail="Real GPS requires a custom batch scheduled for today in IST.")
    if ctx["stale_plans"]:
        raise HTTPException(status_code=409, detail="Reoptimise stale plans before sharing real GPS.")
    if batch_id is not None and (batch_id != ctx["batch_id"] or snapshot_id != ctx["snapshot_id"]):
        raise HTTPException(status_code=409, detail="Delivery batch or plan changed. Refresh assignments before sharing.")
    return ctx


def _gps_rider_route(ctx: dict[str, Any], rider_id: str):
    route = next((r for r in ctx["plans"]["D"].routes if r.rider_id == rider_id), None)
    if route is None or not route.stops:
        raise HTTPException(status_code=403, detail="No active deliveries are assigned to this rider.")
    return route


def _gps_open_orders(svc: RaahiService, ctx: dict[str, Any], route) -> set[str]:
    history: dict[str, list[Any]] = {}
    for attempt in svc.storage.list_delivery_attempts(ctx["batch_id"]):
        history.setdefault(attempt.order_id, []).append(attempt)
    return {oid for stop in route.stops for oid in stop.order_ids if not (
        history.get(oid) and (history[oid][-1].status == "delivered" or len(history[oid]) >= 2)
    )}


@router.get("/health")
def health_check(svc: RaahiService = Depends(get_service)) -> dict[str, Any]:
    ctx = svc.get_active_context()
    rb: RiskModelBundle = ctx["risk_bundle"]
    mat = ctx["matrix"]
    st = ctx["snapshot_settings"]
    source_label = str(ctx["meta"].get("source_label") or "")
    return {
        "status": "ok",
        "active_batch_id": ctx["batch_id"],
        "order_count": len(ctx["orders"]),
        "risk_model_available": rb.available,
        "risk_model_version": rb.model_version,
        "routing_provider": st.routing_provider,
        "routing_mode": classify_routing_mode(
            st.routing_provider, mat.is_estimated, mat.fallback_used, mat.cache_hit
        ),
        "cache_hit": mat.cache_hit,
        "matrix_source": mat.source,
        "fallback_used": mat.fallback_used,
        "stale_plans": ctx["stale_plans"],
        "public_demo": is_public_demo(),
        "csv_uploads_allowed": is_csv_upload_allowed(),
        "gps_available": gps_available(),
        "dataset_kind": "custom" if source_label == "csv_upload" else region_metadata(st)["kind"],
        "region": region_metadata(st),
        "dataset_name": ctx["meta"].get("batch_name"),
        "source_label": source_label,
    }


@router.get("/regions")
def list_regions() -> dict[str, Any]:
    return {"regions": available_scenarios()}


@router.post("/regions/{region_id}/load")
def load_region(region_id: str, svc: RaahiService = Depends(get_service)) -> dict[str, Any]:
    try:
        bid = svc.load_region(region_id)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except (OSError, sqlite3.Error) as exc:
        raise HTTPException(status_code=503, detail="Unable to save the new scenario. Please retry.") from exc
    ctx = svc.get_active_context(batch_id=bid)
    return {"batch_id": bid, "order_count": len(ctx["orders"]),
            "region": region_metadata(ctx["settings"])}


@router.post("/demo/load")
def load_demo(req: DemoLoadRequest, svc: RaahiService = Depends(get_service)) -> dict[str, Any]:
    if req.order_count is not None and req.fixture != "demo60":
        raise HTTPException(status_code=422, detail="Order count is only configurable for the Bengaluru demo.")
    bid = svc.load_demo_batch(fixture=req.fixture, seed=req.seed, order_count=req.order_count or 60)
    ctx = svc.get_active_context(batch_id=bid)
    return {
        "batch_id": bid,
        "batch_name": ctx["meta"]["batch_name"],
        "order_count": len(ctx["orders"]),
        "snapshot_id": ctx["snapshot_id"],
        "version_num": ctx["snapshot_version"],
    }


@router.post("/demo/reset")
def reset_demo(svc: RaahiService = Depends(get_service)) -> dict[str, Any]:
    bid = svc.reset_demo_state()
    ctx = svc.get_active_context(batch_id=bid)
    return {
        "batch_id": bid,
        "batch_name": ctx["meta"]["batch_name"],
        "order_count": len(ctx["orders"]),
        "snapshot_id": ctx["snapshot_id"],
    }


@router.get("/orders/template")
def download_orders_template() -> Response:
    return Response(
        content=template_csv_bytes(),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="raahi_orders_template.csv"'},
    )


@router.get("/orders/sample")
def download_sample_orders() -> Response:
    sample_path = BASE_DIR / "data" / "demo" / "sample_20_orders.csv"
    if not sample_path.exists():
        raise HTTPException(status_code=404, detail="Sample 20-order CSV not found.")
    return Response(
        content=sample_path.read_bytes(),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="raahi_sample_20_orders.csv"'},
    )


@router.post("/orders/upload")
async def upload_orders_csv(
    file: UploadFile = File(...),
    svc: RaahiService = Depends(get_service),
) -> dict[str, Any]:
    if not is_csv_upload_allowed():
        raise HTTPException(status_code=403, detail="Uploads are disabled on the public synthetic demo.")
    if not file.filename or not file.filename.lower().endswith(".csv"):
        raise HTTPException(status_code=415, detail="Only CSV uploads (.csv) are supported.")
    raw_bytes = await file.read(2 * 1024 * 1024 + 1)
    if len(raw_bytes) > 2 * 1024 * 1024:
        raise HTTPException(status_code=413, detail="CSV upload exceeds the 2 MB limit.")
    if len(raw_bytes) == 0:
        raise HTTPException(
            status_code=422,
            detail={
                "detail": "Uploaded CSV file is empty.",
                "errors": [
                    {
                        "row_number": None,
                        "column": "*",
                        "cause": "CSV file contains 0 bytes.",
                        "remedy": "Upload a valid UTF-8 CSV file with headers and at least one parcel row.",
                    }
                ],
            },
        )
    if b"\x00" in raw_bytes:
        raise HTTPException(
            status_code=422,
            detail={
                "detail": "Uploaded file contains binary NUL bytes and is not valid CSV text.",
                "errors": [
                    {
                        "row_number": None,
                        "column": "*",
                        "cause": "File appears to be binary rather than plain UTF-8 CSV text.",
                        "remedy": "Export your spreadsheet as a plain UTF-8 .csv file.",
                    }
                ],
            },
        )
    try:
        text = raw_bytes.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise HTTPException(
            status_code=422,
            detail={
                "detail": "Uploaded file is not valid UTF-8 CSV text.",
                "errors": [
                    {
                        "row_number": None,
                        "column": "*",
                        "cause": "Invalid UTF-8 byte sequence detected.",
                        "remedy": "Save the CSV file with UTF-8 encoding and retry.",
                    }
                ],
            },
        )
    ok, payload = svc.upload_csv_batch(file.filename, text)
    if not ok:
        status_code = int(payload.pop("status_code", 422))
        raise HTTPException(status_code=status_code, detail=payload)
    return payload


@router.get("/orders/address-review")
def review_active_orders_addresses(svc: RaahiService = Depends(get_service)) -> dict[str, Any]:
    """Show unresolved pin evidence for the active session batch after import."""
    ctx = svc.get_active_context()
    return {"batch_id": ctx["batch_id"], **review_address_pins(ctx["orders"])}


@router.post("/orders/address-review")
async def review_orders_address_csv(file: UploadFile = File(...)) -> dict[str, Any]:
    """Preflight anonymised pins without importing or planning a batch."""
    if not is_csv_upload_allowed():
        raise HTTPException(status_code=403, detail="Address review is disabled when CSV uploads are disabled.")
    if not file.filename or not file.filename.lower().endswith(".csv"):
        raise HTTPException(status_code=415, detail="Only CSV uploads (.csv) are supported.")
    raw = await file.read(2 * 1024 * 1024 + 1)
    if len(raw) > 2 * 1024 * 1024:
        raise HTTPException(status_code=413, detail="CSV exceeds the 2 MB limit.")
    if not raw or b"\x00" in raw:
        raise HTTPException(status_code=422, detail="Provide a non-empty plain UTF-8 CSV without binary NUL bytes.")
    try:
        content = raw.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise HTTPException(status_code=422, detail="CSV must be UTF-8 text.") from exc
    orders, errors = parse_orders_csv_text(content)
    if errors:
        raise HTTPException(status_code=422, detail={
            "detail": "Fix order CSV validation issues before reviewing pins. No batch was imported.",
            "errors": [asdict(error) for error in errors],
        })
    if len(orders) > 200:
        raise HTTPException(status_code=422, detail="Address review supports at most 200 orders per CSV.")
    return review_address_pins(orders)


@router.post("/riders/validate")
async def validate_rider_manifest(file: UploadFile = File(...)) -> dict[str, Any]:
    """Preflight a rider roster; never save it or change planning assignments."""
    if not is_csv_upload_allowed():
        raise HTTPException(status_code=403, detail="CSV validation is disabled on the public synthetic demo.")
    if not file.filename or not file.filename.lower().endswith(".csv"):
        raise HTTPException(status_code=415, detail="Only CSV files (.csv) are supported.")
    raw = await file.read(2 * 1024 * 1024 + 1)
    if len(raw) > 2 * 1024 * 1024:
        raise HTTPException(status_code=413, detail="Rider CSV exceeds the 2 MB limit.")
    if b"\x00" in raw:
        raise HTTPException(status_code=422, detail="Rider CSV contains binary NUL bytes. Export UTF-8 text.")
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise HTTPException(status_code=422, detail="Rider CSV must be UTF-8 text.") from exc
    summary, errors = validate_riders_csv_text(text)
    if errors:
        detail: dict[str, Any] = {
            "detail": "Rider manifest validation failed. No roster was imported.",
            "errors": [asdict(error) for error in errors],
        }
        if summary is not None:
            detail["validation_summary"] = summary
        raise HTTPException(status_code=422, detail=detail)
    return {
        "validation_summary": summary,
        "detail": "Rider manifest validated only. No roster was imported or applied to plans.",
    }


@router.get("/orders")
def list_orders(
    search: str = Query(default=""),
    payment: str = Query(default="all"),
    address_type: str = Query(default="all"),
    high_risk_only: bool = Query(default=False),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=25, ge=1, le=500),
    plan: str = Query(default="D"),
    svc: RaahiService = Depends(get_service),
) -> dict[str, Any]:
    ctx = svc.get_active_context()
    orders: list[Order] = ctx["effective_orders"]
    plans: dict[str, PlanResult] = ctx["plans"]
    chosen_plan = plans.get(plan, plans["D"])
    settings: ScenarioSettings = ctx["snapshot_settings"]
    attempts = svc.storage.list_delivery_attempts(ctx["batch_id"])

    attempt_status: dict[str, str] = {}
    for a in attempts:
        attempt_status[a.order_id] = a.status

    assign_map: dict[str, tuple[str, str, str, str]] = {}
    for r in chosen_plan.routes:
        for st in r.stops:
            for oid in st.order_ids:
                assign_map[oid] = (r.rider_id, st.visit_id, seconds_to_ist(st.service_start_s), st.eta_slot)

    items: list[OrderOut] = []
    q = search.strip().lower()
    for o in orders:
        pr = chosen_plan.parcel_risks.get(o.order_id)
        p_fail = pr.failure_prob if pr else None
        if q and q not in o.order_id.lower() and q not in o.entrance_id.lower():
            continue
        if payment != "all" and o.payment != payment:
            continue
        if address_type != "all" and o.address_type != address_type:
            continue
        if high_risk_only and (p_fail is None or p_fail < settings.review_threshold):
            continue

        a_info = assign_map.get(o.order_id)
        items.append(
            OrderOut(
                order_id=o.order_id,
                date=o.date,
                entrance_id=o.entrance_id,
                postal_code=o.postal_code,
                building_ref=o.building_ref,
                floor_ref=o.floor_ref,
                landmark_ref=o.landmark_ref,
                lat=o.lat,
                lon=o.lon,
                weight_g=o.weight_g,
                window_start_ist=seconds_to_ist(o.window_start_s),
                window_end_ist=seconds_to_ist(o.window_end_s),
                window_start_s=o.window_start_s,
                window_end_s=o.window_end_s,
                effective_start_ist=seconds_to_ist(o.effective_start_s),
                effective_end_ist=seconds_to_ist(o.effective_end_s),
                payment=o.payment,
                address_type=o.address_type,
                address_complete=o.address_complete,
                prior_attempts=o.prior_attempts,
                prior_failures=o.prior_failures,
                preferred_slot=o.preferred_slot,
                confirmed_start_ist=seconds_to_ist(o.confirmed_start_s) if o.confirmed_start_s is not None else None,
                confirmed_end_ist=seconds_to_ist(o.confirmed_end_s) if o.confirmed_end_s is not None else None,
                has_confirmation=o.has_confirmation,
                assigned_rider=a_info[0] if a_info else None,
                assigned_visit_id=a_info[1] if a_info else None,
                eta_ist=a_info[2] if a_info else None,
                eta_slot=a_info[3] if a_info else None,
                failure_prob=round(p_fail, 4) if p_fail is not None else None,
                delivery_status=attempt_status.get(o.order_id, "pending"),
            )
        )

    total = len(items)
    start = (page - 1) * page_size
    end = start + page_size
    return {
        "batch_id": ctx["batch_id"],
        "total": total,
        "page": page,
        "page_size": page_size,
        "items": [it.model_dump() for it in items[start:end]],
    }


@router.get("/scenarios")
def get_scenarios(svc: RaahiService = Depends(get_service)) -> dict[str, Any]:
    ctx = svc.get_active_context()
    return {
        "active_batch_id": ctx["batch_id"],
        "active_meta": ctx["meta"],
        "settings": asdict(ctx["settings"]),
        "snapshot_settings": asdict(ctx["snapshot_settings"]),
        "snapshot_id": ctx["snapshot_id"],
        "snapshot_version": ctx["snapshot_version"],
        "stale_plans": ctx["stale_plans"],
        "contact_count": ctx["contact_count"],
        "batches": svc.storage.list_batches(),
    }


@router.post("/scenarios")
def create_scenario(req: CreateScenarioRequest, svc: RaahiService = Depends(get_service)) -> dict[str, Any]:
    try:
        patch = req.settings.model_dump(exclude_none=True) if req.settings else None
        return svc.create_scenario(req.batch_name, fixture=req.fixture, seed=req.seed, settings_patch=patch)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.patch("/scenarios/{batch_id}/settings")
def update_scenario_settings(
    batch_id: str,
    patch: ScenarioSettingsPatch,
    svc: RaahiService = Depends(get_service),
) -> dict[str, Any]:
    try:
        return svc.update_scenario_settings(batch_id, patch.model_dump(exclude_unset=True))
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/optimise")
def optimise_routes(req: OptimiseRequest, svc: RaahiService = Depends(get_service)) -> dict[str, Any]:
    try:
        if is_public_demo() and req.sync:
            raise HTTPException(status_code=400, detail="Synchronous optimisation is disabled on the public demo.")
        return svc.start_optimisation_job(sync=req.sync, allow_parcel_split=req.allow_parcel_split)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=429, detail=str(exc)) from exc


@router.get("/jobs/{job_id}")
def get_job_status(job_id: str, svc: RaahiService = Depends(get_service)) -> dict[str, Any]:
    job = svc.get_job_status(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail=f"Job '{job_id}' not found.")
    return job


@router.get("/routes/geometry")
def get_route_geometry_endpoint(
    plan: str = Query(default="D"),
    svc: RaahiService = Depends(get_service),
) -> dict[str, Any]:
    return svc.get_route_geometries(plan_name=plan)


@router.get("/gps/rider/me")
def gps_rider_assignments(request: Request, svc: RaahiService = Depends(get_service)) -> dict[str, Any]:
    rider_id = require_gps_role(request, "rider")
    ctx = _gps_context(svc)
    route = _gps_rider_route(ctx, rider_id)
    open_orders = _gps_open_orders(svc, ctx, route)
    stops = []
    for stop in route.stops:
        remaining = [oid for oid in stop.order_ids if oid in open_orders]
        stops.append({
            "sequence": stop.sequence, "entrance_id": stop.entrance_id,
            "lat": stop.lat, "lon": stop.lon, "order_ids": list(stop.order_ids),
            "remaining_order_ids": remaining,
            "eta_ist": seconds_to_ist(stop.service_start_s),
        })
    return {
        "rider_id": rider_id, "batch_id": ctx["batch_id"], "snapshot_id": ctx["snapshot_id"],
        "source": "real_gps", "sharing": any(
            p["status"] in {"live", "stale"} for p in request.app.state.gps_tracker.list_for_plan(
                ctx["batch_id"], ctx["snapshot_id"], {rider_id}
            )
        ),
        "stops": stops,
        "next_destination": next((stop for stop in stops if stop["remaining_order_ids"]), None),
    }


@router.post("/gps/rider/location")
def record_real_rider_location(
    req: GpsLocationRequest, request: Request, svc: RaahiService = Depends(get_service)
) -> dict[str, Any]:
    rider_id = require_gps_role(request, "rider")
    if req.rider_id != rider_id:
        raise HTTPException(status_code=403, detail="GPS credential does not match rider identity.")
    if not all(math.isfinite(value) for value in (req.lat, req.lon, req.accuracy_m)):
        raise HTTPException(status_code=422, detail="Location coordinates and accuracy must be finite.")
    validate_timestamp(req.captured_at)
    ctx = _gps_context(svc, req.batch_id, req.snapshot_id)
    route = _gps_rider_route(ctx, rider_id)
    if not _gps_open_orders(svc, ctx, route):
        raise HTTPException(status_code=409, detail="No open deliveries remain for this rider.")
    return request.app.state.gps_tracker.record(
        rider_id, ctx["batch_id"], ctx["snapshot_id"],
        req.lat, req.lon, req.accuracy_m, req.captured_at,
    )


@router.post("/gps/rider/stop")
def stop_real_rider_location(request: Request) -> dict[str, str]:
    rider_id = require_gps_role(request, "rider")
    request.app.state.gps_tracker.stop(rider_id)
    return {"status": "stopped"}


@router.get("/gps/dispatcher/locations")
def real_rider_locations(
    request: Request, svc: RaahiService = Depends(get_service)
) -> dict[str, Any]:
    require_gps_role(request, "dispatcher")
    ctx = _gps_context(svc)
    assigned = {route.rider_id for route in ctx["plans"]["D"].routes if route.stops}
    positions = request.app.state.gps_tracker.list_for_plan(
        ctx["batch_id"], ctx["snapshot_id"], assigned
    )
    return {
        "batch_id": ctx["batch_id"], "snapshot_id": ctx["snapshot_id"],
        "source": "real_gps", "positions": positions,
        "offline_riders": sorted(assigned - {point["rider_id"] for point in positions}),
    }


@router.post("/gps/rider/outcome")
def record_authenticated_rider_outcome(
    req: GpsOutcomeRequest, request: Request, svc: RaahiService = Depends(get_service)
) -> dict[str, str]:
    rider_id = require_gps_role(request, "rider")
    ctx = _gps_context(svc, req.batch_id, req.snapshot_id)
    route = _gps_rider_route(ctx, rider_id)
    if req.order_id not in {oid for stop in route.stops for oid in stop.order_ids}:
        raise HTTPException(status_code=403, detail="Order is not assigned to this rider.")
    ok, message = svc.storage.record_delivery_attempt(
        ctx["batch_id"], req.order_id, rider_id, req.status, req.failure_reason,
    )
    if not ok:
        raise HTTPException(status_code=400, detail=message)
    return {"message": message}


@router.post("/gps/rider/problem")
def report_authenticated_rider_problem(
    req: GpsProblemRequest, request: Request, svc: RaahiService = Depends(get_service)
) -> dict[str, str]:
    rider_id = require_gps_role(request, "rider")
    ctx = _gps_context(svc, req.batch_id, req.snapshot_id)
    _gps_rider_route(ctx, rider_id)
    request.app.state.gps_tracker.report_problem(rider_id, ctx["batch_id"], ctx["snapshot_id"], req.category)
    return {"status": "reported", "detail": "Dispatcher can review this report; the plan was not changed."}


@router.get("/gps/dispatcher/problems")
def real_rider_problems(request: Request, svc: RaahiService = Depends(get_service)) -> dict[str, Any]:
    require_gps_role(request, "dispatcher")
    ctx = _gps_context(svc)
    return {"batch_id": ctx["batch_id"], "snapshot_id": ctx["snapshot_id"],
            "problems": request.app.state.gps_tracker.problems_for_plan(ctx["batch_id"], ctx["snapshot_id"])}


@router.get("/riders/assignments")
def get_rider_assignments(
    plan: str = Query(default="D"),
    rider_id: str = Query(default="all"),
    svc: RaahiService = Depends(get_service),
) -> dict[str, Any]:
    ctx = svc.get_active_context()
    plans: dict[str, PlanResult] = ctx["plans"]
    chosen = plans.get(plan, plans["D"])
    settings: ScenarioSettings = ctx["snapshot_settings"]
    order_map = {o.order_id: o for o in ctx["effective_orders"]}
    attempts = svc.storage.list_delivery_attempts(ctx["batch_id"])

    hist_by_order: dict[str, list[dict[str, Any]]] = {}
    for a in attempts:
        hist_by_order.setdefault(a.order_id, []).append(asdict(a))

    riders_out = []
    for r in chosen.routes:
        if rider_id != "all" and r.rider_id != rider_id:
            continue
        stops_out = []
        for s in r.stops:
            parcels = []
            for oid in s.order_ids:
                o = order_map[oid]
                pr = chosen.parcel_risks.get(oid)
                hist = sorted(hist_by_order.get(oid, []), key=lambda x: x["attempt_number"])
                last_status = hist[-1]["status"] if hist else "pending"
                parcels.append(
                    {
                        "order_id": oid,
                        "weight_g": o.weight_g,
                        "payment": o.payment,
                        "address_type": o.address_type,
                        "promised_window_ist": f"{seconds_to_ist(o.window_start_s)}–{seconds_to_ist(o.window_end_s)}",
                        "confirmed_window_ist": (
                            f"{seconds_to_ist(o.confirmed_start_s)}–{seconds_to_ist(o.confirmed_end_s)}"
                            if o.has_confirmation
                            else None
                        ),
                        "failure_prob": round(pr.failure_prob, 4) if pr else None,
                        "delivery_status": last_status,
                        "attempts": hist,
                    }
                )
            stops_out.append(
                {
                    "sequence": s.sequence,
                    "visit_id": s.visit_id,
                    "entrance_id": s.entrance_id,
                    "lat": s.lat,
                    "lon": s.lon,
                    "arrival_ist": seconds_to_ist(s.arrival_s),
                    "wait_min": round(s.wait_s / 60.0, 1),
                    "service_start_ist": seconds_to_ist(s.service_start_s),
                    "service_end_ist": seconds_to_ist(s.service_end_s),
                    "eta_slot": s.eta_slot,
                    "visit_weight_g": s.visit_weight_g,
                    "load_after_g": s.load_after_g,
                    "entry_time_saved_min": s.entry_time_saved_s // 60,
                    "order_ids": list(s.order_ids),
                    "parcels": parcels,
                }
            )
        riders_out.append(
            {
                "rider_id": r.rider_id,
                "departure_ist": seconds_to_ist(r.departure_s),
                "return_ist": seconds_to_ist(r.return_arrival_s),
                "distance_km": round(r.total_distance_m / 1000.0, 2),
                "driving_min": round(r.total_travel_s / 60.0, 1),
                "return_min": round(r.return_duration_s / 60.0, 1),
                "wait_min": round(r.total_wait_s / 60.0, 1),
                "service_min": round(r.total_service_s / 60.0, 1),
                "paid_min": round(r.total_paid_s / 60.0, 1),
                "pre_idle_min": round((r.departure_s - settings.shift_start_s) / 60.0, 1),
                "post_idle_min": round((settings.shift_end_s - r.return_arrival_s) / 60.0, 1),
                "peak_load_g": r.peak_load_g,
                "capacity_g": settings.rider_capacity_g,
                "is_feasible": r.is_feasible,
                "violations": r.violations,
                "stops": stops_out,
            }
        )

    return {
        "batch_id": ctx["batch_id"],
        "snapshot_id": ctx["snapshot_id"],
        "stale_plans": ctx["stale_plans"],
        "plan_name": chosen.plan_name,
        "plan_label": chosen.label,
        "is_complete": chosen.is_complete,
        "is_feasible": chosen.is_feasible,
        "status_note": chosen.status_note,
        "unassigned": [asdict(u) for u in chosen.unassigned],
        "riders": riders_out,
    }


@router.get("/auth/rider/manifest")
def private_rider_manifest(request: Request, svc: RaahiService = Depends(get_service)) -> dict[str, Any]:
    principal = getattr(request.state, "private_principal", None)
    if principal is None or principal.role != "rider":
        raise HTTPException(403, "A private rider session is required.")
    with svc._lock:
        ctx = svc.get_active_context()
        if ctx["stale_plans"]:
            raise HTTPException(409, "Waiting for dispatcher to reoptimise the plan.")
        view = get_rider_assignments(plan="D", rider_id=principal.rider_id, svc=svc)
        return {"batch_id": ctx["batch_id"], "snapshot_id": ctx["snapshot_id"],
                "rider_id": principal.rider_id, "riders": view["riders"]}


@router.post("/auth/rider/outcome")
def private_rider_outcome(req: GpsOutcomeRequest, request: Request,
                          svc: RaahiService = Depends(get_service)) -> dict[str, str]:
    principal = getattr(request.state, "private_principal", None)
    if principal is None or principal.role != "rider":
        raise HTTPException(403, "A private rider session is required.")
    with svc._lock:
        ctx = svc.get_active_context()
        if (ctx["stale_plans"] or req.batch_id != ctx["batch_id"]
                or req.snapshot_id != ctx["snapshot_id"]):
            raise HTTPException(409, "Batch or plan changed. Refresh your assignments.")
        route = next((r for r in ctx["plans"]["D"].routes if r.rider_id == principal.rider_id), None)
        if route is None or req.order_id not in {oid for stop in route.stops for oid in stop.order_ids}:
            raise HTTPException(403, "Order is not assigned to this rider.")
        ok, message = svc.storage.record_delivery_attempt(
            ctx["batch_id"], req.order_id, principal.rider_id, req.status, req.failure_reason,
        )
        if not ok:
            raise HTTPException(400, message)
        return {"message": message}


@router.get("/consolidation")
def get_consolidation(
    plan: str = Query(default="D"),
    svc: RaahiService = Depends(get_service),
) -> dict[str, Any]:
    ctx = svc.get_active_context()
    plans: dict[str, PlanResult] = ctx["plans"]
    chosen = plans.get(plan, plans["D"])
    plan_c = plans["C"]
    settings: ScenarioSettings = ctx["snapshot_settings"]
    order_map = {o.order_id: o for o in ctx["effective_orders"]}

    rider_lookup: dict[str, str] = {}
    eta_lookup: dict[str, str] = {}
    for r in chosen.routes:
        for st in r.stops:
            rider_lookup[st.visit_id] = r.rider_id
            eta_lookup[st.visit_id] = f"{seconds_to_ist(st.service_start_s)}–{seconds_to_ist(st.service_end_s)}"

    groups = []
    for v in chosen.visits:
        separate_min = len(v.order_ids) * (settings.entry_service_min + settings.per_parcel_service_min)
        groups.append(
            {
                "visit_id": v.visit_id,
                "entrance_id": v.entrance_id,
                "rider_id": rider_lookup.get(v.visit_id, "—"),
                "scheduled_ist": eta_lookup.get(v.visit_id, "—"),
                "parcel_count": len(v.order_ids),
                "is_shared": len(v.order_ids) > 1,
                "order_ids": list(v.order_ids),
                "total_weight_g": v.total_weight_g,
                "capacity_utilization_pct": round(100.0 * v.total_weight_g / settings.rider_capacity_g, 1),
                "service_min": v.service_duration_s // 60,
                "separate_service_min": separate_min,
                "entry_time_saved_min": v.entry_time_saved_s // 60,
                "shared_window_ist": f"{seconds_to_ist(v.earliest_start_s)}–{seconds_to_ist(v.effective_window_end_s)}",
                "latest_start_ist": seconds_to_ist(v.latest_start_s),
                "parcels": [
                    {
                        "order_id": oid,
                        "weight_g": order_map[oid].weight_g,
                        "payment": order_map[oid].payment,
                        "address_type": order_map[oid].address_type,
                        "promised_window_ist": f"{seconds_to_ist(order_map[oid].window_start_s)}–{seconds_to_ist(order_map[oid].window_end_s)}",
                        "confirmed_window_ist": (
                            f"{seconds_to_ist(order_map[oid].confirmed_start_s)}–{seconds_to_ist(order_map[oid].confirmed_end_s)}"
                            if order_map[oid].has_confirmation
                            else None
                        ),
                    }
                    for oid in v.order_ids
                    if oid in order_map
                ],
            }
        )

    return {
        "plan_name": chosen.plan_name,
        "original_parcel_count": len(ctx["orders"]),
        "assigned_parcel_count": len(chosen.assigned_order_ids),
        "resulting_visits": len(chosen.visits),
        "shared_visit_count": sum(1 for v in chosen.visits if len(v.order_ids) > 1),
        "total_entry_saved_min": chosen.total_entry_saved_s // 60,
        "groups": groups,
        "rejected_merges": [asdict(rm) for rm in plan_c.rejected_merges],
    }


@router.get("/risk/amazon-evidence")
def get_amazon_evidence(svc: RaahiService = Depends(get_service)) -> dict[str, Any]:
    ctx = svc.get_active_context()
    evidence = amazon_evidence(ctx["snapshot_settings"], ctx["orders"], ctx["batch_id"])
    if evidence.get("screening") and ctx["meta"].get("source_label") != "region_" + ctx["snapshot_settings"].region_id:
        evidence["screening"] = None
        evidence["screening_reason"] = "Historical screening requires an authorized regional fixture."
    return evidence


@router.get("/risk/predictions")
def get_risk_predictions(
    plan: str = Query(default="D"),
    svc: RaahiService = Depends(get_service),
) -> dict[str, Any]:
    ctx = svc.get_active_context()
    plans: dict[str, PlanResult] = ctx["plans"]
    chosen = plans.get(plan, plans["D"])
    orders: list[Order] = ctx["effective_orders"]
    settings: ScenarioSettings = ctx["snapshot_settings"]
    rb: RiskModelBundle = ctx["risk_bundle"]
    matrix = ctx["matrix"]

    queue = build_review_queue(chosen, orders, rb, matrix, settings)
    bins = [
        {"band": "0–20%", "lo": 0.0, "hi": 0.20, "count": 0},
        {"band": "20–40%", "lo": 0.20, "hi": 0.40, "count": 0},
        {"band": "40–60%", "lo": 0.40, "hi": 0.60, "count": 0},
        {"band": "60–100%", "lo": 0.60, "hi": 1.01, "count": 0},
    ]

    order_map = {o.order_id: o for o in orders}
    parcel_scores = []
    for r in chosen.routes:
        for st in r.stops:
            for oid in st.order_ids:
                pr = chosen.parcel_risks.get(oid)
                if pr is None:
                    continue
                for b in bins:
                    if b["lo"] <= pr.failure_prob < b["hi"]:
                        b["count"] += 1
                        break
                o = order_map[oid]
                parcel_scores.append(
                    {
                        "order_id": oid,
                        "entrance_id": o.entrance_id,
                        "rider_id": r.rider_id,
                        "eta_ist": seconds_to_ist(st.service_start_s),
                        "slot": pr.slot,
                        "failure_prob": round(pr.failure_prob, 4),
                        "high_risk": pr.failure_prob >= settings.review_threshold,
                        "slot_probs": {k: round(v, 4) for k, v in pr.slot_probs.items()},
                        "top_factors": list(pr.top_factors),
                        "payment": o.payment,
                        "address_type": o.address_type,
                        "preferred_slot": o.preferred_slot,
                        "promised_window_ist": f"{seconds_to_ist(o.window_start_s)}–{seconds_to_ist(o.window_end_s)}",
                        "confirmed": o.has_confirmation,
                    }
                )

    parcel_scores.sort(key=lambda x: x["failure_prob"], reverse=True)
    return {
        "model_available": rb.available,
        "model_version": rb.model_version,
        "review_threshold": settings.review_threshold,
        "high_risk_count": sum(1 for p in parcel_scores if p["high_risk"]),
        "expected_failures": round(sum(p["failure_prob"] for p in parcel_scores), 2),
        "distribution": [{"band": b["band"], "count": b["count"]} for b in bins],
        "parcel_scores": parcel_scores,
        "review_queue": [asdict(q) for q in queue],
    }


@router.post("/confirmations")
def confirm_customer_availability(
    req: ConfirmationRequest,
    svc: RaahiService = Depends(get_service),
) -> dict[str, Any]:
    ok, payload = svc.confirm_availability_and_replan(
        req.order_id, req.confirmed_start_ist, req.confirmed_end_ist
    )
    if not ok:
        raise HTTPException(status_code=400, detail=payload["detail"])
    return payload


@router.post("/replan")
def replan_deliveries(
    allow_parcel_split: bool = Query(default=True),
    svc: RaahiService = Depends(get_service),
) -> dict[str, Any]:
    try:
        return svc.start_optimisation_job(sync=True, allow_parcel_split=allow_parcel_split)
    except RuntimeError as exc:
        raise HTTPException(status_code=429, detail=str(exc)) from exc


@router.get("/plans/compare")
def compare_plans(
    baseline: str = Query(default="S1"),
    svc: RaahiService = Depends(get_service),
) -> dict[str, Any]:
    ctx = svc.get_active_context()
    plans: dict[str, PlanResult] = ctx["plans"]
    orders: list[Order] = ctx["effective_orders"]
    settings: ScenarioSettings = ctx["snapshot_settings"]
    rb: RiskModelBundle = ctx["risk_bundle"]
    c_cnt: int = ctx["contact_count"]
    risk_avail = rb.available

    order_keys = [k for k in ("S1", "A", "S2", "S3", "B", "C", "D") if k in plans]
    breakdowns = {
        k: compute_plan_cost(plans[k], len(orders), c_cnt, settings, risk_available=risk_avail)
        for k in order_keys
    }
    primary_key = baseline if baseline in breakdowns else "A"
    comp_primary = compare_plans_savings(breakdowns, baseline_key=primary_key)
    comp_a = compare_plans_savings(breakdowns, baseline_key="A")
    primary_bd = breakdowns[primary_key]
    primary_total_rs = round(primary_bd.expected_total_rs, 2)
    primary_total_km = round(primary_bd.total_km, 2)

    plans_rows = []
    for k in order_keys:
        bd = breakdowns[k]
        p = plans[k]
        wait_min = sum(r.total_wait_s for r in p.routes) / 60.0
        drv_min = sum(r.total_travel_s for r in p.routes) / 60.0
        svc_min = sum(r.total_service_s for r in p.routes) / 60.0
        pre_idle_min = sum(r.departure_s - settings.shift_start_s for r in p.routes) / 60.0
        post_idle_min = sum(settings.shift_end_s - r.return_arrival_s for r in p.routes) / 60.0
        row_total_rs = round(bd.expected_total_rs, 2)
        row_total_km = round(bd.total_km, 2)
        delta_vs_primary_rs = (
            round(primary_total_rs - row_total_rs, 2)
            if (primary_bd.is_complete and bd.is_complete and primary_total_rs > 0)
            else None
        )
        km_saved_vs_primary = (
            round(primary_total_km - row_total_km, 2)
            if (primary_bd.is_complete and bd.is_complete)
            else None
        )
        plans_rows.append(
            {
                "plan_key": k,
                "label": p.label,
                "is_complete": bd.is_complete,
                "is_feasible": bd.is_feasible,
                "assigned_count": bd.assigned_order_count,
                "original_count": bd.original_order_count,
                "on_time_count": bd.on_time_count,
                "visits": len(p.visits),
                "total_km": row_total_km,
                "driving_min": round(drv_min, 1),
                "wait_min": round(wait_min, 1),
                "service_min": round(svc_min, 1),
                "total_paid_minutes": round(bd.total_paid_minutes, 1),
                "pre_idle_min": round(pre_idle_min, 1),
                "post_idle_min": round(post_idle_min, 1),
                "expected_failures": round(bd.expected_failures, 2),
                "contact_count": bd.contact_count,
                "travel_rs": round(bd.travel_rs, 2),
                "labour_rs": round(bd.labour_rs, 2),
                "retry_rs": round(bd.retry_rs, 2),
                "contact_rs": round(bd.contact_rs, 2),
                "expected_total_rs": row_total_rs,
                "delta_vs_primary_rs": delta_vs_primary_rs,
                "km_saved_vs_primary": km_saved_vs_primary,
                "runtime_ms": round(p.runtime_ms, 1),
                "status_note": p.status_note,
            }
        )

    return {
        "batch_id": ctx["batch_id"],
        "snapshot_id": ctx["snapshot_id"],
        "snapshot_version": ctx["snapshot_version"],
        "stale_plans": ctx["stale_plans"],
        "payment_model": settings.payment_model,
        "risk_available": risk_avail,
        "primary_baseline": baseline if baseline in breakdowns else "A",
        "headline_savings_primary": asdict(comp_primary),
        "headline_savings_vs_a": asdict(comp_a),
        "plans": plans_rows,
    }


@router.get("/costs/breakdown")
def get_cost_breakdown(
    plan: str = Query(default="D"),
    svc: RaahiService = Depends(get_service),
) -> dict[str, Any]:
    ctx = svc.get_active_context()
    plans: dict[str, PlanResult] = ctx["plans"]
    chosen = plans.get(plan, plans["D"])
    orders: list[Order] = ctx["effective_orders"]
    settings: ScenarioSettings = ctx["snapshot_settings"]
    rb: RiskModelBundle = ctx["risk_bundle"]
    c_cnt: int = ctx["contact_count"]

    bd = compute_plan_cost(chosen, len(orders), c_cnt, settings, risk_available=rb.available)
    confirmed_ids = {o.order_id for o in orders if o.has_confirmation}
    extra_contacts = max(0, c_cnt - len(confirmed_ids))
    allocs, reconcile = build_per_order_ledger(
        chosen,
        orders,
        settings,
        contact_order_ids=confirmed_ids,
        extra_contact_count=extra_contacts,
        risk_available=rb.available,
    )

    return {
        "plan_name": chosen.plan_name,
        "payment_model": settings.payment_model,
        "breakdown": asdict(bd),
        "reconciliation": {k: round(v, 4) for k, v in reconcile.items()},
        "ledger": [
            {
                **asdict(a),
                "allocated_travel_rs": round(a.allocated_travel_rs, 2),
                "allocated_labour_rs": round(a.allocated_labour_rs, 2),
                "expected_retry_rs": round(a.expected_retry_rs, 2),
                "contact_rs": round(a.contact_rs, 2),
                "allocated_total_rs": round(a.allocated_total_rs, 2),
                "failure_prob": round(a.failure_prob, 4),
            }
            for a in allocs
        ],
    }


@router.get("/rider/outcomes")
def get_rider_outcomes(svc: RaahiService = Depends(get_service)) -> dict[str, Any]:
    ctx = svc.get_active_context()
    attempts = svc.storage.list_delivery_attempts(ctx["batch_id"])
    actuals = compute_actual_batch_metrics(
        ctx["effective_orders"],
        attempts,
        ctx["plans"]["D"],
        ctx["snapshot_settings"],
        ctx["contact_count"],
    )
    return {
        "batch_id": ctx["batch_id"],
        "actuals": actuals,
        "attempts": [asdict(a) for a in attempts],
    }


@router.post("/rider/outcomes")
def record_rider_outcome(
    req: RiderOutcomeRequest,
    svc: RaahiService = Depends(get_service),
) -> dict[str, Any]:
    with svc._lock:
        ctx = svc.get_active_context()
        if gps_available() and ctx["meta"].get("source_label") == "csv_upload":
            raise HTTPException(status_code=403, detail="Use authenticated rider outcome reporting for this batch.")
        if ctx["meta"].get("source_label") != "csv_upload" and (
            svc._active_sim is not None or svc.storage.get_active_sim_id()
        ):
            sim = svc.get_or_init_simulation()
            if planning_manifest_read_only(sim):
                raise HTTPException(409, "Original planning manifest is read-only during simulated execution. Use Live Operations or reset the simulation.")
        # Keep legacy API clients compatible, but validate the versioned UI submission.
        if req.batch_id is not None or req.snapshot_id is not None:
            if (req.batch_id != ctx["batch_id"] or req.snapshot_id != ctx["snapshot_id"]
                    or ctx["stale_plans"]):
                raise HTTPException(409, "Delivery plan changed. Refresh assignments before reporting an outcome.")
        assigned = next((r for r in ctx["plans"]["D"].routes if r.rider_id == req.rider_id), None)
        if assigned is None or not any(req.order_id in s.order_ids for s in assigned.stops):
            raise HTTPException(403, "Order is not assigned to this rider.")
        previous = svc.storage.list_delivery_attempts(ctx["batch_id"])
        if req.expected_attempts is not None and sum(a.order_id == req.order_id for a in previous) != req.expected_attempts:
            raise HTTPException(409, "Outcome already changed. Refresh before attempting another delivery.")
        ok, msg = svc.storage.record_delivery_attempt(
            ctx["batch_id"], req.order_id, req.rider_id, req.status, req.failure_reason, expected_attempts=req.expected_attempts
        )
        if not ok:
            raise HTTPException(status_code=409 if msg.startswith("Outcome already changed.") else 400, detail=msg)
        attempts = svc.storage.list_delivery_attempts(ctx["batch_id"])
        actuals = compute_actual_batch_metrics(
            ctx["effective_orders"], attempts, ctx["plans"]["D"],
            ctx["snapshot_settings"], ctx["contact_count"],
        )
        return {"batch_id": ctx["batch_id"], "message": msg, "actuals": actuals, "attempts": [asdict(a) for a in attempts]}


@router.get("/exports/{kind}")
def export_csv(
    kind: str,
    plan: str = Query(default="D"),
    svc: RaahiService = Depends(get_service),
) -> Response:
    ctx = svc.get_active_context()
    chosen: PlanResult = ctx["plans"].get(plan, ctx["plans"]["D"])
    orders: list[Order] = ctx["effective_orders"]
    settings: ScenarioSettings = ctx["snapshot_settings"]
    rb: RiskModelBundle = ctx["risk_bundle"]
    c_cnt: int = ctx["contact_count"]

    if kind == "orders":
        content = orders_to_csv_bytes(orders)
        fname = f"raahi_orders_{ctx['batch_id']}.csv"
    elif kind == "manifest":
        order_map = {o.order_id: o for o in orders}
        rows = []
        for r in chosen.routes:
            for s in r.stops:
                for oid in s.order_ids:
                    o = order_map[oid]
                    pr = chosen.parcel_risks.get(oid)
                    rows.append(
                        {
                            "plan": chosen.plan_name,
                            "rider_id": r.rider_id,
                            "stop_sequence": s.sequence,
                            "visit_id": s.visit_id,
                            "entrance_id": s.entrance_id,
                            "order_id": oid,
                            "weight_g": o.weight_g,
                            "payment": o.payment,
                            "address_type": o.address_type,
                            "eta_ist": seconds_to_ist(s.service_start_s),
                            "service_end_ist": seconds_to_ist(s.service_end_s),
                            "promised_window_ist": f"{seconds_to_ist(o.window_start_s)}-{seconds_to_ist(o.window_end_s)}",
                            "rider_return_ist": seconds_to_ist(r.return_arrival_s),
                            "failure_prob": round(pr.failure_prob, 4) if pr else "",
                        }
                    )
        content = dataframe_to_safe_csv_bytes(pd.DataFrame(rows))
        fname = f"raahi_manifest_plan_{chosen.plan_name}.csv"
    elif kind == "ledger":
        confirmed_ids = {o.order_id for o in orders if o.has_confirmation}
        allocs, _ = build_per_order_ledger(
            chosen, orders, settings, contact_order_ids=confirmed_ids,
            extra_contact_count=max(0, c_cnt - len(confirmed_ids)), risk_available=rb.available,
        )
        content = dataframe_to_safe_csv_bytes(pd.DataFrame([asdict(a) for a in allocs]))
        fname = f"raahi_cost_ledger_plan_{chosen.plan_name}.csv"
    elif kind == "exceptions":
        rows = [asdict(u) for u in chosen.unassigned] or [
            {"order_id": "", "entrance_id": "", "reason_code": "none", "detail": "All orders assigned."}
        ]
        content = dataframe_to_safe_csv_bytes(pd.DataFrame(rows))
        fname = f"raahi_exceptions_plan_{chosen.plan_name}.csv"
    else:
        raise HTTPException(status_code=400, detail=f"Unsupported export kind '{kind}'.")

    return Response(
        content=content,
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{fname}"'},
    )


@router.get("/benchmarks/amazon-routing")
def get_amazon_routing_benchmark() -> dict[str, Any]:
    return amazon_routing_evidence()


@router.get("/benchmarks")
def get_benchmarks(svc: RaahiService = Depends(get_service)) -> dict[str, Any]:
    return svc.get_benchmark_summary()


@router.get("/snapshots")
def list_snapshots(svc: RaahiService = Depends(get_service)) -> dict[str, Any]:
    ctx = svc.get_active_context()
    return {
        "batch_id": ctx["batch_id"],
        "active_snapshot_id": ctx["snapshot_id"],
        "snapshots": svc.storage.list_snapshots(ctx["batch_id"]),
    }


@router.post("/snapshots/{snapshot_id}/restore")
def restore_snapshot(snapshot_id: str, svc: RaahiService = Depends(get_service)) -> dict[str, Any]:
    ok, payload = svc.restore_snapshot(snapshot_id)
    if not ok:
        raise HTTPException(status_code=404, detail=payload["detail"])
    return payload


# =====================================================================
# Phase 4 Endpoints: Simulation, Disruptions, Customer Portal & Demo
# =====================================================================


@router.get("/sim/state")
def get_simulation_state(svc: RaahiService = Depends(get_service)) -> dict[str, Any]:
    return svc.get_simulation_snapshot()


@router.post("/sim/control")
def control_simulation(req: SimControlRequest, svc: RaahiService = Depends(get_service)) -> dict[str, Any]:
    try:
        return svc.control_simulation(req.action, speed=req.speed, tick_seconds=req.tick_seconds)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/sim/stream")
async def stream_simulation_state(
    request: Request,
    interval_ms: int = Query(default=600, ge=200, le=5000),
    svc: RaahiService = Depends(get_service),
) -> StreamingResponse:
    async def _gen():
        while True:
            if await request.is_disconnected():
                break
            access = request.app.state.private_access
            if access.enabled and access.principal(request) is None:
                break
            snap = await run_in_threadpool(svc.get_simulation_snapshot)
            yield f"data: {json.dumps(snap)}\n\n"
            await asyncio.sleep(interval_ms / 1000.0)

    return StreamingResponse(
        _gen(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@router.post("/disruptions/trigger")
def trigger_disruption_endpoint(
    req: DisruptionTriggerRequest,
    svc: RaahiService = Depends(get_service),
) -> dict[str, Any]:
    try:
        return svc.trigger_sim_disruption(
            req.event_type, req.params, idempotency_key=req.idempotency_key
        )
    except (ValueError, KeyError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/disruptions/proposal/{proposal_id}/accept")
def accept_disruption_proposal(
    proposal_id: str,
    svc: RaahiService = Depends(get_service),
) -> dict[str, Any]:
    try:
        return svc.accept_sim_proposal(proposal_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/disruptions/proposal/{proposal_id}/reject")
def reject_disruption_proposal(
    proposal_id: str,
    svc: RaahiService = Depends(get_service),
) -> dict[str, Any]:
    try:
        return svc.reject_sim_proposal(proposal_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/disruptions/restore")
def restore_previous_disruption_plan(svc: RaahiService = Depends(get_service)) -> dict[str, Any]:
    try:
        return svc.restore_sim_previous_plan()
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/customer/tokens")
def list_customer_tokens(svc: RaahiService = Depends(get_service)) -> dict[str, Any]:
    return svc.customer_token_batch()


@router.get("/customer/track/{token}")
def get_customer_track_portal(
    token: str,
    svc: RaahiService = Depends(get_service),
) -> dict[str, Any]:
    view = svc.get_customer_track_view(token)
    if view is None:
        raise HTTPException(status_code=404, detail="Customer tracking token not found.")
    return view


@router.post("/customer/track/{token}/action")
def submit_customer_track_action(
    token: str,
    req: CustomerActionRequest,
    svc: RaahiService = Depends(get_service),
) -> dict[str, Any]:
    ok, payload = svc.submit_customer_portal_action(
        token, req.action, req.model_dump(exclude_none=True)
    )
    if not ok:
        raise HTTPException(status_code=400, detail=payload["detail"])
    return payload


@router.get("/demo-mode/state")
def get_demo_mode_endpoint(svc: RaahiService = Depends(get_service)) -> dict[str, Any]:
    return svc.get_demo_mode()


@router.post("/demo-mode/step")
def run_demo_mode_step_endpoint(
    req: DemoStepRequest,
    svc: RaahiService = Depends(get_service),
) -> dict[str, Any]:
    try:
        return svc.run_demo_mode_step(req.step)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/demo-mode/reset")
def reset_demo_mode_endpoint(svc: RaahiService = Depends(get_service)) -> dict[str, Any]:
    try:
        return svc.reset_demo_mode()
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


# =====================================================================
# Phase 5 Endpoints: Service Recovery, Business ROI, Geo Analytics & Templates
# =====================================================================


@router.post("/disruptions/proposal/{proposal_id}/recalculate")
def recalculate_proposal_recovery(
    proposal_id: str,
    unresolved_cost_rs: float = Query(default=60.0, ge=0.0, le=5000.0),
    svc: RaahiService = Depends(get_service),
) -> dict[str, Any]:
    try:
        return svc.recalculate_proposal_recovery(proposal_id, unresolved_cost_rs)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/business/roi")
def get_default_business_roi(svc: RaahiService = Depends(get_service)) -> dict[str, Any]:
    ctx = svc.get_active_context()
    st = ctx["snapshot_settings"]
    return svc.compute_roi_projection(
        BusinessRoiRequestData(payment_model=st.payment_model, retry_cost_rs=st.retry_cost_rs)
    )


@router.post("/business/roi")
def compute_business_roi_endpoint(
    req: BusinessRoiRequest,
    svc: RaahiService = Depends(get_service),
) -> dict[str, Any]:
    data = BusinessRoiRequestData(**req.model_dump())
    return svc.compute_roi_projection(data)


@router.get("/analytics/geo")
def get_geographical_analytics(
    plan: str = Query(default="D"),
    rider_id: str = Query(default="all"),
    min_sample_size: int = Query(default=3, ge=1, le=50),
    svc: RaahiService = Depends(get_service),
) -> dict[str, Any]:
    return svc.get_geo_analytics(plan_name=plan, rider_filter=rider_id, min_sample_size=min_sample_size)


@router.get("/templates/{kind}")
def download_real_data_template(kind: str) -> Response:
    allowed = {
        "orders": "orders_template.csv",
        "historical_attempts": "historical_attempts_template.csv",
        "riders": "riders_template.csv",
        "delivery_outcomes": "delivery_outcomes_template.csv",
    }
    if kind not in allowed:
        raise HTTPException(status_code=404, detail=f"Unknown template '{kind}'.")
    path = BASE_DIR / "data" / "templates" / allowed[kind]
    if not path.exists():
        raise HTTPException(status_code=404, detail=f"Template file missing: {allowed[kind]}")
    return Response(
        content=path.read_bytes(),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{allowed[kind]}"'},
    )


def _preview_context(svc: RaahiService, req: CollectionPreviewRequest | WalkingPreviewRequest | BalancePreviewRequest):
    ctx = svc.get_active_context()
    if ctx["stale_plans"] or req.batch_id != ctx["batch_id"] or req.snapshot_id != ctx["snapshot_id"]:
        raise HTTPException(409, "Plan changed or is stale. Refresh the route and reoptimise first.")
    return ctx


@router.post("/alternatives/collection")
def collection_preview(req: CollectionPreviewRequest, svc: RaahiService = Depends(get_service)):
    with svc._lock:
        ctx = _preview_context(svc, req)
        attempted = {a.order_id for a in svc.storage.list_delivery_attempts(ctx["batch_id"])}
        try:
            return preview_collection(ctx["effective_orders"], ctx["snapshot_settings"], req, attempted)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc


@router.post("/alternatives/walking")
def walking_preview(req: WalkingPreviewRequest, svc: RaahiService = Depends(get_service)):
    with svc._lock:
        ctx = _preview_context(svc, req)
        route = next((r for r in ctx["plans"]["D"].routes if r.rider_id == req.rider_id), None)
        if route is None:
            raise HTTPException(404, "Rider not found in the current Plan D.")
        try:
            return preview_walking(route, ctx["snapshot_settings"], req)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc


@router.post("/alternatives/balance")
def balance_preview(req: BalancePreviewRequest, svc: RaahiService = Depends(get_service)):
    with svc._lock:
        ctx = _preview_context(svc, req)
        if svc.storage.list_delivery_attempts(ctx["batch_id"]):
            raise HTTPException(409, "Workload transfer preview requires a batch without recorded attempts.")
        try:
            return preview_balance(ctx["effective_orders"], ctx["plans"]["D"], ctx["matrix"],
                                   ctx["snapshot_settings"], req.max_extra_cost_rs, req.max_moves)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
