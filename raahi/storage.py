"""SQLite persistence for batches, scenario settings, versioned plan snapshots, confirmations, and rider outcomes."""

from __future__ import annotations

import datetime as dt
import json
import sqlite3
import uuid
from contextlib import contextmanager, nullcontext
from dataclasses import asdict, fields
from pathlib import Path
from typing import Any, Iterator

from raahi.models import (
    DeliveryAttemptRecord,
    Order,
    PlanResult,
    ScenarioSettings,
)

IST = dt.timezone(dt.timedelta(hours=5, minutes=30))


def now_ist_iso() -> str:
    """Return current timestamp formatted in IST."""
    return dt.datetime.now(IST).strftime("%Y-%m-%d %H:%M:%S IST")


def _settings_from_dict(raw: dict[str, Any]) -> ScenarioSettings:
    valid_keys = {f.name for f in fields(ScenarioSettings)}
    filtered = {k: v for k, v in raw.items() if k in valid_keys}
    return ScenarioSettings(**filtered)


class RaahiStorage:
    """Transactional SQLite store for dispatch batches, snapshots, and rider outcomes."""

    def __init__(self, db_path: str | Path) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    @contextmanager
    def _tx(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(str(self.db_path), timeout=15.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON;")
        try:
            conn.execute("BEGIN;")
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def _init_schema(self) -> None:
        with self._tx() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS app_state (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS batches (
                    batch_id TEXT PRIMARY KEY,
                    batch_name TEXT NOT NULL,
                    planning_date TEXT NOT NULL,
                    source_label TEXT NOT NULL,
                    settings_json TEXT NOT NULL,
                    created_at_ist TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS batch_orders (
                    batch_id TEXT NOT NULL,
                    order_id TEXT NOT NULL,
                    date TEXT NOT NULL,
                    entrance_id TEXT NOT NULL,
                    lat REAL NOT NULL,
                    lon REAL NOT NULL,
                    weight_g INTEGER NOT NULL,
                    window_start_s INTEGER NOT NULL,
                    window_end_s INTEGER NOT NULL,
                    payment TEXT NOT NULL,
                    address_type TEXT NOT NULL,
                    address_complete INTEGER NOT NULL,
                    prior_attempts INTEGER NOT NULL,
                    prior_failures INTEGER NOT NULL,
                    preferred_slot TEXT NOT NULL,
                    postal_code TEXT NOT NULL DEFAULT '',
                    building_ref TEXT NOT NULL DEFAULT '',
                    floor_ref TEXT NOT NULL DEFAULT '',
                    landmark_ref TEXT NOT NULL DEFAULT '',
                    confirmed_start_s INTEGER,
                    confirmed_end_s INTEGER,
                    PRIMARY KEY (batch_id, order_id),
                    FOREIGN KEY (batch_id) REFERENCES batches(batch_id) ON DELETE CASCADE
                );

                CREATE TABLE IF NOT EXISTS plan_snapshots (
                    snapshot_id TEXT PRIMARY KEY,
                    batch_id TEXT NOT NULL,
                    version_num INTEGER NOT NULL,
                    trigger_reason TEXT NOT NULL,
                    settings_json TEXT NOT NULL,
                    confirmations_json TEXT NOT NULL,
                    contact_count INTEGER NOT NULL,
                    plans_json TEXT NOT NULL,
                    created_at_ist TEXT NOT NULL,
                    UNIQUE (batch_id, version_num),
                    FOREIGN KEY (batch_id) REFERENCES batches(batch_id) ON DELETE CASCADE
                );

                CREATE TABLE IF NOT EXISTS delivery_attempts (
                    attempt_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    batch_id TEXT NOT NULL,
                    order_id TEXT NOT NULL,
                    rider_id TEXT NOT NULL,
                    attempt_number INTEGER NOT NULL,
                    status TEXT NOT NULL CHECK (status IN ('delivered', 'failed')),
                    failure_reason TEXT NOT NULL,
                    recorded_at_ist TEXT NOT NULL,
                    UNIQUE (batch_id, order_id, attempt_number),
                    FOREIGN KEY (batch_id) REFERENCES batches(batch_id) ON DELETE CASCADE
                );

                CREATE TABLE IF NOT EXISTS simulations (
                    sim_id TEXT PRIMARY KEY,
                    batch_id TEXT NOT NULL,
                    status TEXT NOT NULL,
                    sim_time_s INTEGER NOT NULL,
                    speed INTEGER NOT NULL,
                    state_json TEXT NOT NULL,
                    updated_at_ist TEXT NOT NULL,
                    FOREIGN KEY (batch_id) REFERENCES batches(batch_id) ON DELETE CASCADE
                );

                CREATE TABLE IF NOT EXISTS customer_tokens (
                    token TEXT PRIMARY KEY,
                    batch_id TEXT NOT NULL,
                    order_id TEXT NOT NULL,
                    record_json TEXT NOT NULL,
                    updated_at_ist TEXT NOT NULL,
                    UNIQUE (batch_id, order_id),
                    FOREIGN KEY (batch_id) REFERENCES batches(batch_id) ON DELETE CASCADE
                );

                CREATE TABLE IF NOT EXISTS simulation_events (
                    event_id TEXT PRIMARY KEY,
                    sim_id TEXT NOT NULL,
                    seq_num INTEGER NOT NULL,
                    event_type TEXT NOT NULL,
                    payload_json TEXT NOT NULL,
                    created_at_ist TEXT NOT NULL,
                    FOREIGN KEY (sim_id) REFERENCES simulations(sim_id) ON DELETE CASCADE
                );
                """
            )
            # Existing SQLite batches predate these optional anonymised address columns.
            columns = {row["name"] for row in conn.execute("PRAGMA table_info(batch_orders)")}
            for column in ("postal_code", "building_ref", "floor_ref", "landmark_ref"):
                if column not in columns:
                    conn.execute(f"ALTER TABLE batch_orders ADD COLUMN {column} TEXT NOT NULL DEFAULT ''")

    def save_batch(
        self,
        batch_id: str,
        batch_name: str,
        orders: list[Order],
        settings: ScenarioSettings,
        source_label: str = "demo",
        set_active: bool = True,
        *, _connection: sqlite3.Connection | None = None,
    ) -> None:
        """Persist a batch and its orders idempotently in a single transaction."""
        if not orders:
            raise ValueError("Cannot persist an empty batch.")
        planning_date = orders[0].date
        with (self._tx() if _connection is None else nullcontext(_connection)) as conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO batches (batch_id, batch_name, planning_date, source_label, settings_json, created_at_ist)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (batch_id, batch_name, planning_date, source_label, json.dumps(asdict(settings)), now_ist_iso()),
            )
            conn.execute("DELETE FROM batch_orders WHERE batch_id = ?", (batch_id,))
            conn.executemany(
                """
                INSERT INTO batch_orders (
                    batch_id, order_id, date, entrance_id, lat, lon, weight_g,
                    window_start_s, window_end_s, payment, address_type, address_complete,
                    prior_attempts, prior_failures, preferred_slot, postal_code,
                    building_ref, floor_ref, landmark_ref,
                    confirmed_start_s, confirmed_end_s
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                [
                    (
                        batch_id,
                        o.order_id,
                        o.date,
                        o.entrance_id,
                        o.lat,
                        o.lon,
                        o.weight_g,
                        o.window_start_s,
                        o.window_end_s,
                        o.payment,
                        o.address_type,
                        o.address_complete,
                        o.prior_attempts,
                        o.prior_failures,
                        o.preferred_slot,
                        o.postal_code,
                        o.building_ref,
                        o.floor_ref,
                        o.landmark_ref,
                        o.confirmed_start_s,
                        o.confirmed_end_s,
                    )
                    for o in orders
                ],
            )
            if set_active:
                conn.execute(
                    "INSERT OR REPLACE INTO app_state (key, value) VALUES ('active_batch_id', ?)",
                    (batch_id,),
                )

    def get_active_batch_id(self) -> str | None:
        with self._tx() as conn:
            row = conn.execute("SELECT value FROM app_state WHERE key = 'active_batch_id'").fetchone()
            return str(row["value"]) if row else None

    def get_batch_source_label(self, batch_id: str) -> str | None:
        with self._tx() as conn:
            row = conn.execute("SELECT source_label FROM batches WHERE batch_id = ?", (batch_id,)).fetchone()
            return str(row["source_label"]) if row else None

    def load_batch(self, batch_id: str) -> tuple[dict[str, Any], list[Order], ScenarioSettings] | None:
        with self._tx() as conn:
            brow = conn.execute("SELECT * FROM batches WHERE batch_id = ?", (batch_id,)).fetchone()
            if brow is None:
                return None
            orows = conn.execute(
                "SELECT * FROM batch_orders WHERE batch_id = ? ORDER BY order_id", (batch_id,)
            ).fetchall()
            orders = [
                Order(
                    order_id=r["order_id"],
                    date=r["date"],
                    entrance_id=r["entrance_id"],
                    lat=float(r["lat"]),
                    lon=float(r["lon"]),
                    weight_g=int(r["weight_g"]),
                    window_start_s=int(r["window_start_s"]),
                    window_end_s=int(r["window_end_s"]),
                    payment=r["payment"],
                    address_type=r["address_type"],
                    address_complete=int(r["address_complete"]),
                    prior_attempts=int(r["prior_attempts"]),
                    prior_failures=int(r["prior_failures"]),
                    preferred_slot=r["preferred_slot"],
                    postal_code=r["postal_code"],
                    building_ref=r["building_ref"],
                    floor_ref=r["floor_ref"],
                    landmark_ref=r["landmark_ref"],
                    confirmed_start_s=r["confirmed_start_s"],
                    confirmed_end_s=r["confirmed_end_s"],
                )
                for r in orows
            ]
            settings_dict = json.loads(brow["settings_json"])
            settings = _settings_from_dict(settings_dict)
            meta = {
                "batch_id": brow["batch_id"],
                "batch_name": brow["batch_name"],
                "planning_date": brow["planning_date"],
                "source_label": brow["source_label"],
                "created_at_ist": brow["created_at_ist"],
            }
            return meta, orders, settings

    def list_batches(self) -> list[dict[str, Any]]:
        with self._tx() as conn:
            rows = conn.execute(
                """
                SELECT b.batch_id, b.batch_name, b.planning_date, b.source_label, b.created_at_ist,
                       (SELECT COUNT(*) FROM batch_orders o WHERE o.batch_id = b.batch_id) AS order_count
                FROM batches b
                ORDER BY b.created_at_ist DESC
                """
            ).fetchall()
            return [dict(r) for r in rows]

    def update_settings(self, batch_id: str, settings: ScenarioSettings) -> None:
        with self._tx() as conn:
            conn.execute(
                "UPDATE batches SET settings_json = ? WHERE batch_id = ?",
                (json.dumps(asdict(settings)), batch_id),
            )

    def apply_confirmation(
        self, batch_id: str, order_id: str, confirmed_start_s: int, confirmed_end_s: int
    ) -> None:
        """Persist confirmed window intersection on an order without mutating its promised window."""
        with self._tx() as conn:
            conn.execute(
                """
                UPDATE batch_orders
                SET confirmed_start_s = ?, confirmed_end_s = ?
                WHERE batch_id = ? AND order_id = ?
                """,
                (confirmed_start_s, confirmed_end_s, batch_id, order_id),
            )

    def restore_confirmations(self, batch_id: str, confirmations: dict[str, list[int]]) -> None:
        """Restore exact confirmation state from a prior snapshot."""
        with self._tx() as conn:
            conn.execute(
                "UPDATE batch_orders SET confirmed_start_s = NULL, confirmed_end_s = NULL WHERE batch_id = ?",
                (batch_id,),
            )
            for oid, bounds in confirmations.items():
                if len(bounds) == 2:
                    conn.execute(
                        "UPDATE batch_orders SET confirmed_start_s = ?, confirmed_end_s = ? WHERE batch_id = ? AND order_id = ?",
                        (int(bounds[0]), int(bounds[1]), batch_id, oid),
                    )

    def save_plan_snapshot(
        self,
        batch_id: str,
        trigger_reason: str,
        settings: ScenarioSettings,
        orders: list[Order],
        plans: dict[str, PlanResult],
        contact_count: int,
        *, _connection: sqlite3.Connection | None = None,
    ) -> tuple[str, int]:
        """Save a versioned immutable plan snapshot and return (snapshot_id, version_num)."""
        snapshot_id = f"SNAP_{uuid.uuid4().hex[:10]}"
        confirmations = {
            o.order_id: [o.confirmed_start_s, o.confirmed_end_s]
            for o in orders
            if o.confirmed_start_s is not None and o.confirmed_end_s is not None
        }
        serialized_plans = {name: _serialize_plan(plan) for name, plan in plans.items()}

        with (self._tx() if _connection is None else nullcontext(_connection)) as conn:
            row = conn.execute(
                "SELECT COALESCE(MAX(version_num), 0) AS max_v FROM plan_snapshots WHERE batch_id = ?",
                (batch_id,),
            ).fetchone()
            next_ver = int(row["max_v"]) + 1
            conn.execute(
                """
                INSERT INTO plan_snapshots (
                    snapshot_id, batch_id, version_num, trigger_reason,
                    settings_json, confirmations_json, contact_count, plans_json, created_at_ist
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    snapshot_id,
                    batch_id,
                    next_ver,
                    trigger_reason,
                    json.dumps(asdict(settings)),
                    json.dumps(confirmations),
                    contact_count,
                    json.dumps(serialized_plans),
                    now_ist_iso(),
                ),
            )
        return snapshot_id, next_ver

    def save_planned_batch(
        self, batch_id: str, batch_name: str, orders: list[Order],
        settings: ScenarioSettings, source_label: str, plans: dict[str, PlanResult],
        trigger_reason: str, contact_count: int = 0,
    ) -> tuple[str, int]:
        """Commit batch, initial plan snapshot and active pointer together or not at all."""
        with self._tx() as conn:
            self.save_batch(batch_id, batch_name, orders, settings, source_label,
                            set_active=True, _connection=conn)
            # A reload can reuse the same batch ID. Never resume its previous simulation.
            conn.execute("INSERT OR REPLACE INTO app_state (key, value) VALUES ('active_sim_id', '')")
            return self.save_plan_snapshot(batch_id, trigger_reason, settings, orders,
                                           plans, contact_count, _connection=conn)

    def list_snapshots(self, batch_id: str) -> list[dict[str, Any]]:
        with self._tx() as conn:
            rows = conn.execute(
                """
                SELECT snapshot_id, version_num, trigger_reason, contact_count, created_at_ist
                FROM plan_snapshots
                WHERE batch_id = ?
                ORDER BY version_num DESC
                """,
                (batch_id,),
            ).fetchall()
            return [dict(r) for r in rows]

    def load_snapshot(self, snapshot_id: str) -> dict[str, Any] | None:
        with self._tx() as conn:
            row = conn.execute(
                "SELECT * FROM plan_snapshots WHERE snapshot_id = ?", (snapshot_id,)
            ).fetchone()
            if row is None:
                return None
            return {
                "snapshot_id": row["snapshot_id"],
                "batch_id": row["batch_id"],
                "version_num": int(row["version_num"]),
                "trigger_reason": row["trigger_reason"],
                "settings": _settings_from_dict(json.loads(row["settings_json"])),
                "confirmations": json.loads(row["confirmations_json"]),
                "contact_count": int(row["contact_count"]),
                "plans_raw": json.loads(row["plans_json"]),
                "created_at_ist": row["created_at_ist"],
            }

    def load_latest_snapshot(self, batch_id: str) -> dict[str, Any] | None:
        with self._tx() as conn:
            row = conn.execute(
                """
                SELECT snapshot_id FROM plan_snapshots
                WHERE batch_id = ?
                ORDER BY version_num DESC
                LIMIT 1
                """,
                (batch_id,),
            ).fetchone()
            if row is None:
                return None
        return self.load_snapshot(str(row["snapshot_id"]))

    def record_delivery_attempt(
        self,
        batch_id: str,
        order_id: str,
        rider_id: str,
        status: str,
        failure_reason: str = "",
        expected_attempts: int | None = None,
    ) -> tuple[bool, str]:
        """Record attempt 1 or 1 later retry (attempt 2) idempotently.

        Enforces at most one retry after a failed first attempt, prevents duplicate identical
        submissions on repeated clicks, and keeps attempt history intact.
        """
        if status not in ("delivered", "failed"):
            return False, f"Invalid outcome status '{status}'."
        if status == "failed" and not failure_reason.strip():
            return False, "Please provide a failure reason when marking a handover failed."

        with self._tx() as conn:
            existing = conn.execute(
                """
                SELECT attempt_number, status, failure_reason
                FROM delivery_attempts
                WHERE batch_id = ? AND order_id = ?
                ORDER BY attempt_number ASC
                """,
                (batch_id, order_id),
            ).fetchall()

            if expected_attempts is not None and len(existing) != expected_attempts:
                return False, "Outcome already changed. Refresh before attempting another delivery."

            if len(existing) == 0:
                next_attempt = 1
            else:
                last = existing[-1]
                if last["status"] == "delivered":
                    return False, f"Order {order_id} is already marked delivered (attempt {last['attempt_number']})."
                if len(existing) >= 2:
                    return False, f"Order {order_id} already used its maximum 1 retry (2 attempts recorded)."
                # Repeated click guard: if identical second click immediately? Only attempt 2 is allowed after failed attempt 1
                next_attempt = 2

            conn.execute(
                """
                INSERT INTO delivery_attempts (
                    batch_id, order_id, rider_id, attempt_number, status, failure_reason, recorded_at_ist
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (batch_id, order_id, rider_id, next_attempt, status, failure_reason.strip(), now_ist_iso()),
            )
            return True, f"Recorded attempt #{next_attempt} ({status}) for {order_id}."

    def list_delivery_attempts(self, batch_id: str) -> list[DeliveryAttemptRecord]:
        with self._tx() as conn:
            rows = conn.execute(
                """
                SELECT attempt_id, batch_id, order_id, rider_id, attempt_number, status, failure_reason, recorded_at_ist
                FROM delivery_attempts
                WHERE batch_id = ?
                ORDER BY order_id ASC, attempt_number ASC
                """,
                (batch_id,),
            ).fetchall()
            return [
                DeliveryAttemptRecord(
                    attempt_id=int(r["attempt_id"]),
                    batch_id=r["batch_id"],
                    order_id=r["order_id"],
                    rider_id=r["rider_id"],
                    attempt_number=int(r["attempt_number"]),
                    status=r["status"],
                    failure_reason=r["failure_reason"],
                    recorded_at_ist=r["recorded_at_ist"],
                )
                for r in rows
            ]

    def save_simulation(
        self,
        sim_id: str,
        batch_id: str,
        status: str,
        sim_time_s: int,
        speed: int,
        state_payload: dict[str, Any],
        set_active: bool = True,
        *, _connection: sqlite3.Connection | None = None,
    ) -> None:
        with self._tx() as conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO simulations (sim_id, batch_id, status, sim_time_s, speed, state_json, updated_at_ist)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (sim_id, batch_id, status, int(sim_time_s), int(speed), json.dumps(state_payload), now_ist_iso()),
            )
            if set_active:
                conn.execute(
                    "INSERT OR REPLACE INTO app_state (key, value) VALUES (?, ?)",
                    ("active_sim_id", sim_id),
                )

    def load_simulation(self, sim_id: str) -> dict[str, Any] | None:
        with self._tx() as conn:
            row = conn.execute(
                "SELECT sim_id, batch_id, status, sim_time_s, speed, state_json, updated_at_ist FROM simulations WHERE sim_id = ?",
                (sim_id,),
            ).fetchone()
            if row is None:
                return None
            return {
                "sim_id": row["sim_id"],
                "batch_id": row["batch_id"],
                "status": row["status"],
                "sim_time_s": int(row["sim_time_s"]),
                "speed": int(row["speed"]),
                "state": json.loads(row["state_json"]),
                "updated_at_ist": row["updated_at_ist"],
            }

    def get_active_sim_id(self) -> str | None:
        with self._tx() as conn:
            row = conn.execute("SELECT value FROM app_state WHERE key = 'active_sim_id'").fetchone()
            if row:
                return str(row["value"]) or None
            latest = conn.execute("SELECT sim_id FROM simulations ORDER BY updated_at_ist DESC LIMIT 1").fetchone()
            return str(latest["sim_id"]) if latest else None

    def append_simulation_event(
        self,
        event_id: str,
        sim_id: str,
        seq_num: int,
        event_type: str,
        payload: dict[str, Any],
    ) -> None:
        with self._tx() as conn:
            conn.execute(
                """
                INSERT OR IGNORE INTO simulation_events (event_id, sim_id, seq_num, event_type, payload_json, created_at_ist)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (event_id, sim_id, int(seq_num), event_type, json.dumps(payload), now_ist_iso()),
            )

    def save_customer_token(
        self,
        token: str,
        batch_id: str,
        order_id: str,
        record_payload: dict[str, Any],
    ) -> None:
        with self._tx() as conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO customer_tokens (token, batch_id, order_id, record_json, updated_at_ist)
                VALUES (?, ?, ?, ?, ?)
                """,
                (token, batch_id, order_id, json.dumps(record_payload), now_ist_iso()),
            )

    def load_customer_by_token(self, token: str) -> dict[str, Any] | None:
        with self._tx() as conn:
            row = conn.execute(
                "SELECT token, batch_id, order_id, record_json, updated_at_ist FROM customer_tokens WHERE token = ?",
                (token,),
            ).fetchone()
            if row is None:
                return None
            return {
                "token": row["token"],
                "batch_id": row["batch_id"],
                "order_id": row["order_id"],
                "record": json.loads(row["record_json"]),
                "updated_at_ist": row["updated_at_ist"],
            }

    def list_customer_tokens_for_batch(self, batch_id: str) -> list[dict[str, Any]]:
        with self._tx() as conn:
            rows = conn.execute(
                "SELECT token, batch_id, order_id, record_json, updated_at_ist FROM customer_tokens WHERE batch_id = ? ORDER BY order_id ASC",
                (batch_id,),
            ).fetchall()
            return [
                {
                    "token": r["token"],
                    "batch_id": r["batch_id"],
                    "order_id": r["order_id"],
                    "record": json.loads(r["record_json"]),
                    "updated_at_ist": r["updated_at_ist"],
                }
                for r in rows
            ]

    def clear_delivery_attempts(self, batch_id: str) -> None:
        with self._tx() as conn:
            conn.execute("DELETE FROM delivery_attempts WHERE batch_id = ?", (batch_id,))

    def reset_demo_state(self) -> None:
        """Explicitly wipe persisted batches, snapshots, simulations, tokens, and outcomes for a clean demo reset."""
        with self._tx() as conn:
            conn.execute("DELETE FROM simulation_events;")
            conn.execute("DELETE FROM simulations;")
            conn.execute("DELETE FROM customer_tokens;")
            conn.execute("DELETE FROM delivery_attempts;")
            conn.execute("DELETE FROM plan_snapshots;")
            conn.execute("DELETE FROM batch_orders;")
            conn.execute("DELETE FROM batches;")
            conn.execute("DELETE FROM app_state;")


def _serialize_plan(plan: PlanResult) -> dict[str, Any]:
    """Convert PlanResult to JSON-serializable dict for snapshot storage."""
    return {
        "plan_name": plan.plan_name,
        "label": plan.label,
        "routes": [asdict(r) for r in plan.routes],
        "visits": [asdict(v) for v in plan.visits],
        "unassigned": [asdict(u) for u in plan.unassigned],
        "is_complete": plan.is_complete,
        "is_feasible": plan.is_feasible,
        "status_note": plan.status_note,
        "runtime_ms": plan.runtime_ms,
        "parcel_risks": {k: asdict(v) for k, v in plan.parcel_risks.items()},
        "solver_status": plan.solver_status,
        "rejected_merges": [asdict(rm) for rm in plan.rejected_merges],
    }


def deserialize_plan(raw: dict[str, Any]) -> PlanResult:
    """Rehydrate a PlanResult from snapshot JSON."""
    from raahi.models import (
        ParcelRisk,
        RejectedMergeRecord,
        RiderRoute,
        RouteStop,
        UnassignedRecord,
        VisitGroup,
    )

    routes: list[RiderRoute] = []
    for rr in raw.get("routes", []):
        stops = [
            RouteStop(
                **{
                    **st,
                    "order_ids": tuple(st["order_ids"]),
                }
            )
            for st in rr.get("stops", [])
        ]
        routes.append(
            RiderRoute(
                rider_id=rr["rider_id"],
                stops=stops,
                departure_s=rr["departure_s"],
                return_arrival_s=rr["return_arrival_s"],
                return_distance_m=rr["return_distance_m"],
                return_duration_s=rr["return_duration_s"],
                total_distance_m=rr["total_distance_m"],
                total_travel_s=rr["total_travel_s"],
                total_wait_s=rr["total_wait_s"],
                total_service_s=rr["total_service_s"],
                total_paid_s=rr["total_paid_s"],
                peak_load_g=rr["peak_load_g"],
                is_feasible=rr["is_feasible"],
                violations=list(rr.get("violations", [])),
            )
        )

    visits = [
        VisitGroup(**{**vg, "order_ids": tuple(vg["order_ids"])})
        for vg in raw.get("visits", [])
    ]
    unassigned = [UnassignedRecord(**u) for u in raw.get("unassigned", [])]
    parcel_risks = {
        k: ParcelRisk(**{**v, "top_factors": tuple(v.get("top_factors", []))})
        for k, v in raw.get("parcel_risks", {}).items()
    }
    rejected_merges = [RejectedMergeRecord(**rm) for rm in raw.get("rejected_merges", [])]

    return PlanResult(
        plan_name=raw["plan_name"],
        label=raw["label"],
        routes=routes,
        visits=visits,
        unassigned=unassigned,
        is_complete=bool(raw["is_complete"]),
        is_feasible=bool(raw["is_feasible"]),
        status_note=raw["status_note"],
        runtime_ms=float(raw["runtime_ms"]),
        parcel_risks=parcel_risks,
        solver_status=raw.get("solver_status", "ok"),
        rejected_merges=rejected_merges,
    )

