"""Authoritative simulation state, deterministic clock, serialization, and telemetry dataclasses."""

from __future__ import annotations

import copy
import time
import uuid
from dataclasses import asdict, dataclass, field, replace
from typing import Any, Literal

from raahi.models import (
    Order,
    PlanResult,
    ScenarioSettings,
    TravelMatrix,
    seconds_to_ist,
)
from raahi.storage import _settings_from_dict, _serialize_plan, deserialize_plan, now_ist_iso

class SimulationSnapshotSequencer:
    """Order HTTP and stream snapshots across resets, independent of simulation time.

    Capture under the service's state lock, before releasing mutable state.
    Nanosecond revisions are decimal strings to preserve JavaScript precision.
    """

    def __init__(self) -> None:
        self._last_revision = 0

    def capture(self, view: dict[str, Any]) -> dict[str, Any]:
        self._last_revision = max(time.time_ns(), self._last_revision + 1)
        result = copy.deepcopy(view)
        result["snapshot_revision"] = str(self._last_revision)
        return result


ALLOWED_SIM_SPEEDS = (1, 2, 5, 10, 60)
SimStatus = Literal["idle", "running", "paused", "completed"]
LiveOrderStatus = Literal["pending", "delivered", "failed", "cancelled", "unassigned"]


@dataclass
class LiveOrderState:
    """Authoritative delivery status and constraints for one order during simulation."""

    order_id: str
    status: LiveOrderStatus = "pending"
    completed_at_s: int | None = None
    assigned_rider: str | None = None
    assigned_visit_id: str | None = None
    eta_s: int | None = None
    promised_end_s: int = 18 * 3600
    is_delayed: bool = False
    failure_prob: float = 0.0
    failure_reason: str = ""
    attempt_count: int = 0
    retry_not_before_s: int | None = None
    rescheduled_start_s: int | None = None
    rescheduled_end_s: int | None = None
    awaiting_hub_pickup: bool = False
    onboard_physical: bool = True
    transferred_from_rider: str | None = None
    landmark_note: str = ""
    security_desk_authorized: bool = False
    confirmed_window_ist: str | None = None
    availability_source: str | None = None


@dataclass
class LiveRiderState:
    """Authoritative runtime pose, load, and commitment state for a rider."""

    rider_id: str
    available: bool = True
    breakdown_at_s: int | None = None
    breakdown_lat: float | None = None
    breakdown_lon: float | None = None
    lat: float = 12.9116
    lon: float = 77.6389
    status: str = "at_depot_idle"
    incurred_distance_m: int = 0
    incurred_paid_s: int = 0
    transfer_cost_rs: float = 0.0
    completed_order_ids: list[str] = field(default_factory=list)
    carried_cancelled_order_ids: list[str] = field(default_factory=list)
    remaining_capacity_g: int = 15000


def respects_rescheduled_window(ost: LiveOrderState | None, stop: Any) -> bool:
    """A live slot change is a hard constraint on future handovers, not old route history."""
    return ost is None or (
        (ost.rescheduled_start_s is None or stop.service_start_s >= ost.rescheduled_start_s)
        and (ost.rescheduled_end_s is None or stop.service_end_s <= ost.rescheduled_end_s)
    )


def live_scheduled_stops(state: SimulationState) -> dict[str, Any]:
    """Valid pending delivery obligations, excluding invalid history and offline riders."""
    return {
        oid: stop for route in state.active_plan.routes
        if state.rider_states[route.rider_id].available
        for stop in route.stops for oid in stop.order_ids
        if (ost := state.order_states.get(oid)) is not None
        and ost.status == "pending" and ost.assigned_rider == route.rider_id
        and ost.assigned_visit_id == stop.visit_id and respects_rescheduled_window(ost, stop)
        and (ost.retry_not_before_s is None or stop.service_start_s >= ost.retry_not_before_s)
    }


def unresolved_live_order_ids(state: SimulationState) -> set[str]:
    scheduled = live_scheduled_stops(state)
    return {oid for oid, ost in state.order_states.items()
            if ost.status == "unassigned" or (ost.status == "pending" and oid not in scheduled)}


def physical_parcel_ids(state: SimulationState, rider_id: str) -> set[str]:
    """Live custody, independent of whether a parcel has a planned stop."""
    rs = state.rider_states[rider_id]
    return {
        oid for oid, ost in state.order_states.items()
        if ost.assigned_rider == rider_id and ost.onboard_physical
        and ost.status in ("pending", "failed")
    } | set(rs.carried_cancelled_order_ids)


def rider_can_load_at_hub(state: SimulationState, rider_id: str) -> bool:
    """A waiting parcel can be loaded only by an available rider at the hub."""
    rs = state.rider_states.get(rider_id)
    route = next((r for r in state.active_plan.routes if r.rider_id == rider_id), None)
    return bool(rs and rs.available and route and (
        not route.stops or state.sim_time_s <= route.departure_s or state.sim_time_s >= route.return_arrival_s
    ))


@dataclass
class SimulationState:
    """Complete authoritative simulation state persisted to SQLite."""

    sim_id: str
    batch_id: str
    status: SimStatus
    speed: int
    sim_time_s: int
    last_tick_mono: float
    active_plan: PlanResult
    baseline_plan: PlanResult
    pre_disruption_plan: PlanResult
    orders: list[Order]
    settings: ScenarioSettings
    base_matrix: TravelMatrix
    effective_matrix: TravelMatrix
    order_states: dict[str, LiveOrderState] = field(default_factory=dict)
    rider_states: dict[str, LiveRiderState] = field(default_factory=dict)
    road_closures: list[dict[str, Any]] = field(default_factory=list)
    traffic_multipliers: list[dict[str, Any]] = field(default_factory=list)
    route_geometries: dict[str, list[list[float]]] = field(default_factory=dict)
    disruption_count: int = 0
    incurred_contact_rs: float = 0.0
    incurred_retry_rs: float = 0.0
    pending_proposal: dict[str, Any] | None = None
    history_snapshots: list[dict[str, Any]] = field(default_factory=list)
    timeline: list[dict[str, Any]] = field(default_factory=list)
    customer_requests: list[dict[str, Any]] = field(default_factory=list)
    processed_event_keys: list[str] = field(default_factory=list)
    demo_mode_step: int = 0
    event_seq: int = 0
    incidents: dict[str, dict[str, Any]] = field(default_factory=dict)


def current_stops(state: SimulationState) -> list[dict[str, Any]]:
    """Only executable stops, with the actual incoming edge in the rolling plan."""
    scheduled = live_scheduled_stops(state)
    result = []
    for route in state.active_plan.routes:
        previous = state.settings.depot_id
        for stop in route.stops:
            orders = [oid for oid in stop.order_ids if scheduled.get(oid) is stop]
            target = stop.entrance_id
            source = stop.incoming_from_loc
            # Legacy original plans have no leg metadata. After a disruption,
            # do not invent a depot/previous-stop origin for a rolling route.
            if source is None and state.disruption_count == 0:
                source = previous
            valid = source != target and source in state.base_matrix.coords and target in state.base_matrix.coords
            if orders:
                result.append(dict(rider_id=route.rider_id, sequence=stop.sequence, entrance_id=target,
                                   eta=seconds_to_ist(stop.service_start_s), order_ids=orders,
                                   incoming_from_loc=source, from_loc=source if valid else None))
            previous = target
    return result


def simulation_start_s(plan: PlanResult, settings: ScenarioSettings) -> int:
    departures = [route.departure_s for route in plan.routes if route.stops]
    return max(settings.shift_start_s, min(departures) - 120) if departures else settings.shift_start_s


def planning_manifest_read_only(state: SimulationState) -> bool:
    """Planning outcomes are a separate ledger, not a live execution action."""
    return bool(state.status != "idle" or state.disruption_count or state.incidents
                or state.sim_time_s != simulation_start_s(state.baseline_plan, state.settings))


def previous_plan_restore_block_reason(state: SimulationState) -> str | None:
    """Return why the latest route-only checkpoint cannot safely be restored.

    A checkpoint is not a physical-world snapshot: handovers, elapsed time,
    and newly recorded disruptions cannot be undone by replaying old stops.
    """
    if not state.history_snapshots:
        return None
    snap = state.history_snapshots[-1]
    if snap.get("hub_pickup_committed"):
        return "Cannot restore after loading an urgent parcel from the hub. Compute a new route proposal."
    if snap.get("availability_invalidated"):
        return "Cannot restore a route that violates the customer's updated availability. Compute a new route proposal."
    if snap.get("retry_activated"):
        return "Cannot restore the failed delivery's old route after scheduling a retry. Compute a new route proposal."
    previous_costs = snap.get("rider_transfer_costs", {})
    if any(
        abs(rs.transfer_cost_rs - float(previous_costs.get(rid, 0.0))) > 1e-6
        for rid, rs in state.rider_states.items()
    ):
        return "Cannot restore after a parcel handover; the current custody and transfer costs must be preserved. Compute a new route proposal."
    if "saved_at_s" not in snap or "disruption_count" not in snap:
        return "This older checkpoint cannot be verified safely. Compute a new route proposal."
    if state.sim_time_s != snap["saved_at_s"]:
        return "Cannot restore after the simulation clock has advanced. Compute a new route proposal from the current positions."
    if state.disruption_count != snap["disruption_count"] or state.pending_proposal is not None:
        return "Cannot restore while a newer disruption or proposal exists. Resolve the current proposal first."
    if any(rs.available != snap.get("rider_availability", {}).get(rid) for rid, rs in state.rider_states.items()):
        return "Cannot restore after rider availability has changed. Compute a new route proposal."
    return None


def init_simulation_state(
    batch_id: str,
    orders: list[Order],
    active_plan: PlanResult,
    settings: ScenarioSettings,
    matrix: TravelMatrix,
    route_geometries: dict[str, list[list[float]]] | None = None,
    sim_id: str | None = None,
) -> SimulationState:
    """Create a fresh deterministic simulation starting cleanly at the batch's earliest shift departure."""
    sid = sim_id or f"SIM_{uuid.uuid4().hex[:10].upper()}"
    start_s = simulation_start_s(active_plan, settings)
    # New simulations can start from an older saved original plan. Populate
    # known original leg origins before any rolling-horizon changes occur.
    active_plan = copy.deepcopy(active_plan)
    for route in active_plan.routes:
        previous = settings.depot_id
        for idx, stop in enumerate(route.stops):
            if stop.incoming_from_loc is None:
                route.stops[idx] = replace(stop, incoming_from_loc=previous)
            previous = stop.entrance_id

    order_states: dict[str, LiveOrderState] = {}
    eta_lookup: dict[str, tuple[str, str, int, float]] = {}
    for route in active_plan.routes:
        for st in route.stops:
            for oid in st.order_ids:
                pr = active_plan.parcel_risks.get(oid)
                p_fail = pr.failure_prob if pr else 0.0
                eta_lookup[oid] = (route.rider_id, st.visit_id, st.service_start_s, p_fail)

    for o in orders:
        eta_info = eta_lookup.get(o.order_id)
        order_states[o.order_id] = LiveOrderState(
            order_id=o.order_id,
            status="pending" if eta_info else "unassigned",
            assigned_rider=eta_info[0] if eta_info else None,
            assigned_visit_id=eta_info[1] if eta_info else None,
            eta_s=eta_info[2] if eta_info else None,
            promised_end_s=o.effective_end_s,
            is_delayed=bool(eta_info and eta_info[2] > o.effective_end_s),
            failure_prob=eta_info[3] if eta_info else 0.0,
            onboard_physical=eta_info is not None,
            confirmed_window_ist=(
                f"{seconds_to_ist(o.confirmed_start_s)}–{seconds_to_ist(o.confirmed_end_s)}"
                if o.has_confirmation
                else None
            ),
        )

    rider_states: dict[str, LiveRiderState] = {}
    for i in range(1, settings.num_riders + 1):
        rid = f"R{i}"
        rr = next((r for r in active_plan.routes if r.rider_id == rid), None)
        load = rr.peak_load_g if rr else 0
        rider_states[rid] = LiveRiderState(
            rider_id=rid,
            available=True,
            lat=settings.depot_lat,
            lon=settings.depot_lon,
            status="at_depot_idle",
            remaining_capacity_g=max(0, settings.rider_capacity_g - load),
        )

    base_copy = copy.deepcopy(active_plan)
    matrix_copy = copy.deepcopy(matrix)

    state = SimulationState(
        sim_id=sid,
        batch_id=batch_id,
        status="idle",
        speed=10,
        sim_time_s=start_s,
        last_tick_mono=time.monotonic(),
        active_plan=copy.deepcopy(active_plan),
        baseline_plan=base_copy,
        pre_disruption_plan=copy.deepcopy(active_plan),
        orders=list(orders),
        settings=copy.deepcopy(settings),
        base_matrix=matrix_copy,
        effective_matrix=copy.deepcopy(matrix),
        order_states=order_states,
        rider_states=rider_states,
        route_geometries=route_geometries or {},
    )
    append_timeline_event(
        state,
        event_type="simulation_initialized",
        title="Simulation Initialized",
        summary=(
            f"Loaded {len(orders)} orders across {settings.num_riders} riders under {active_plan.plan_name} "
            f"(clock starts at {seconds_to_ist(start_s)} local time)."
        ),
    )
    return state


def append_timeline_event(
    state: SimulationState,
    event_type: str,
    title: str,
    summary: str,
    details: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Record a deterministic, timestamped event in the simulation timeline."""
    state.event_seq += 1
    ev = {
        "event_id": f"EV_{state.event_seq:04d}_{uuid.uuid4().hex[:6].upper()}",
        "seq_num": state.event_seq,
        "event_type": event_type,
        "sim_time_s": state.sim_time_s,
        "sim_time_ist": seconds_to_ist(state.sim_time_s),
        "wall_time_ist": now_ist_iso(),
        "title": title,
        "summary": summary,
        "details": details or {},
    }
    state.timeline.insert(0, ev)
    if len(state.timeline) > 150:
        state.timeline = state.timeline[:150]
    return ev


def require_clock_advance_allowed(state: SimulationState) -> None:
    """Prevent manual time progression while a route decision is outstanding."""
    if state.pending_proposal is not None:
        raise ValueError("Simulation clock is held while a route proposal is pending. Accept or reject it first.")


def advance_clock_wall(state: SimulationState, now_mono: float | None = None) -> int:
    """Advance simulation clock using wall-clock elapsed delta * speed when running."""
    now = time.monotonic() if now_mono is None else now_mono
    if state.status != "running" or state.pending_proposal is not None:
        # Freeze the execution horizon while a proposal is reviewed, without
        # changing the user's running/paused intent or accumulating elapsed time.
        state.last_tick_mono = now
        return 0
    dt_wall = max(0.0, now - state.last_tick_mono)
    state.last_tick_mono = now
    # Guard against multi-minute background sleep jumps
    dt_wall = min(dt_wall, 5.0)
    delta_sim = int(round(dt_wall * float(state.speed)))
    if delta_sim <= 0 and dt_wall > 0:
        delta_sim = 1
    max_time = state.settings.shift_end_s + 3600
    prev = state.sim_time_s
    state.sim_time_s = min(max_time, state.sim_time_s + delta_sim)
    return state.sim_time_s - prev


def find_next_event_time(state: SimulationState) -> int | None:
    """Return the nearest upcoming simulation event timestamp (> sim_time_s)."""
    candidates: list[int] = []
    cur = state.sim_time_s
    for r in state.active_plan.routes:
        rs = state.rider_states.get(r.rider_id)
        if rs and not rs.available:
            continue
        if r.stops:
            if r.departure_s > cur:
                candidates.append(r.departure_s)
            for st in r.stops:
                if st.arrival_s > cur:
                    candidates.append(st.arrival_s)
                if st.service_start_s > cur:
                    candidates.append(st.service_start_s)
                if st.service_end_s > cur:
                    candidates.append(st.service_end_s)
            if r.return_arrival_s > cur:
                candidates.append(r.return_arrival_s)
    for tz in state.traffic_multipliers:
        exp = int(tz.get("expires_at_s", 0))
        if exp > cur:
            candidates.append(exp)
    return min(candidates) if candidates else None


def _serialize_matrix(mat: TravelMatrix) -> dict[str, Any]:
    return {
        "location_ids": mat.location_ids,
        "coords": {k: [v[0], v[1]] for k, v in mat.coords.items()},
        "distance_m": mat.distance_m,
        "duration_s": mat.duration_s,
        "source": mat.source,
        "profile": mat.profile,
        "units": mat.units,
        "generated_date": mat.generated_date,
        "is_estimated": mat.is_estimated,
        "cache_key": mat.cache_key,
        "fallback_used": mat.fallback_used,
        "fallback_reason": mat.fallback_reason,
        "cache_hit": mat.cache_hit,
    }


def _deserialize_matrix(raw: dict[str, Any]) -> TravelMatrix:
    return TravelMatrix(
        location_ids=list(raw["location_ids"]),
        coords={k: (float(v[0]), float(v[1])) for k, v in raw["coords"].items()},
        distance_m=[[int(x) for x in row] for row in raw["distance_m"]],
        duration_s=[[int(x) for x in row] for row in raw["duration_s"]],
        source=raw["source"],
        profile=raw["profile"],
        units=raw["units"],
        generated_date=raw["generated_date"],
        is_estimated=bool(raw["is_estimated"]),
        cache_key=raw.get("cache_key", ""),
        fallback_used=bool(raw.get("fallback_used", False)),
        fallback_reason=raw.get("fallback_reason", ""),
        cache_hit=bool(raw.get("cache_hit", False)),
    )


def serialize_sim_state(state: SimulationState) -> dict[str, Any]:
    """Serialize full SimulationState cleanly to JSON-compatible dict for SQLite."""
    return {
        "sim_id": state.sim_id,
        "batch_id": state.batch_id,
        "status": state.status,
        "speed": state.speed,
        "sim_time_s": state.sim_time_s,
        "active_plan": _serialize_plan(state.active_plan),
        "baseline_plan": _serialize_plan(state.baseline_plan),
        "pre_disruption_plan": _serialize_plan(state.pre_disruption_plan),
        "orders": [asdict(o) for o in state.orders],
        "settings": asdict(state.settings),
        "base_matrix": _serialize_matrix(state.base_matrix),
        "effective_matrix": _serialize_matrix(state.effective_matrix),
        "order_states": {k: asdict(v) for k, v in state.order_states.items()},
        "rider_states": {k: asdict(v) for k, v in state.rider_states.items()},
        "road_closures": state.road_closures,
        "traffic_multipliers": state.traffic_multipliers,
        "route_geometries": state.route_geometries,
        "disruption_count": state.disruption_count,
        "incurred_contact_rs": state.incurred_contact_rs,
        "incurred_retry_rs": state.incurred_retry_rs,
        "pending_proposal": state.pending_proposal,
        "history_snapshots": state.history_snapshots[-10:],
        "timeline": state.timeline[:150],
        "customer_requests": state.customer_requests[:100],
        "processed_event_keys": state.processed_event_keys[-200:],
        "demo_mode_step": state.demo_mode_step,
        "event_seq": state.event_seq,
        "incidents": state.incidents,
    }


def deserialize_sim_state(raw: dict[str, Any]) -> SimulationState:
    """Rehydrate a SimulationState from persisted SQLite JSON."""
    orders = [Order(**o) for o in raw["orders"]]
    order_states = {k: LiveOrderState(**v) for k, v in raw.get("order_states", {}).items()}
    rider_states = {k: LiveRiderState(**v) for k, v in raw.get("rider_states", {}).items()}
    return SimulationState(
        sim_id=raw["sim_id"],
        batch_id=raw["batch_id"],
        status=raw["status"],
        speed=int(raw.get("speed", 10)),
        sim_time_s=int(raw["sim_time_s"]),
        last_tick_mono=time.monotonic(),
        active_plan=deserialize_plan(raw["active_plan"]),
        baseline_plan=deserialize_plan(raw["baseline_plan"]),
        pre_disruption_plan=deserialize_plan(raw.get("pre_disruption_plan", raw["active_plan"])),
        orders=orders,
        settings=_settings_from_dict(raw["settings"]),
        base_matrix=_deserialize_matrix(raw["base_matrix"]),
        effective_matrix=_deserialize_matrix(raw["effective_matrix"]),
        order_states=order_states,
        rider_states=rider_states,
        road_closures=list(raw.get("road_closures", [])),
        traffic_multipliers=list(raw.get("traffic_multipliers", [])),
        route_geometries=dict(raw.get("route_geometries", {})),
        disruption_count=int(raw.get("disruption_count", 0)),
        incurred_contact_rs=float(raw.get("incurred_contact_rs", 0.0)),
        incurred_retry_rs=float(raw.get("incurred_retry_rs", 0.0)),
        pending_proposal=raw.get("pending_proposal"),
        history_snapshots=list(raw.get("history_snapshots", [])),
        timeline=list(raw.get("timeline", [])),
        customer_requests=list(raw.get("customer_requests", [])),
        processed_event_keys=list(raw.get("processed_event_keys", [])),
        demo_mode_step=int(raw.get("demo_mode_step", 0)),
        event_seq=int(raw.get("event_seq", 0)),
        incidents=dict(raw.get("incidents", {})),
    )
