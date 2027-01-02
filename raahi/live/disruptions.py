"""Interactive disruption handlers (7 event types), matrix perturbations, proposal accept/reject/restore, and duplicate guards."""

from __future__ import annotations

import copy
import math
import time
from dataclasses import replace
from typing import Any

from raahi.live.models import LiveOrderState, SimulationState, append_timeline_event, previous_plan_restore_block_reason, respects_rescheduled_window, rider_can_load_at_hub, physical_parcel_ids
from raahi.live.movement import settle_and_evaluate_simulation, stranded_order_ids
from raahi.live.replanning import (
    _extend_matrix_with_virtual_nodes,
    evaluate_disruption_and_propose,
    capture_pre_disruption_cost,
)
from raahi.models import (
    Order,
    PlanResult,
    TravelMatrix,
    ist_to_seconds,
    seconds_to_ist,
    slot_for_time,
)
from raahi.risk import RiskModelBundle
from raahi.storage import _serialize_plan, deserialize_plan
from raahi.travel import UNREACHABLE_SENTINEL, haversine_metres


def _location_matches_area(loc_id: str, lat: float, lon: float, area: str, *, strict: bool = False) -> bool:
    a = area.strip().lower()
    if a in ("", "all", "all_hub", "bengaluru_hub"):
        return True
    if strict:
        return a == loc_id.lower()
    if a in loc_id.lower():
        return True
    # Geographic synthetic sectors around HSR Layout Hub (12.9116, 77.6389)
    if "hsr" in a:
        return lat <= 12.922 and lon >= 77.628
    if "koramangala" in a:
        return lat > 12.922 and lon >= 77.615
    if "btm" in a:
        return lon < 77.622
    return False


def apply_matrix_perturbations(
    base_matrix: TravelMatrix,
    road_closures: list[dict[str, Any]],
    traffic_multipliers: list[dict[str, Any]],
) -> TravelMatrix:
    """Build perturbed TravelMatrix from base_matrix + active road closures + traffic multipliers.

    When road edges are closed, computes shortest detour paths over remaining open road graph edges
    using Floyd-Warshall, explicitly marking simulated local graph exclusions in matrix metadata.
    """
    n = len(base_matrix.location_ids)
    dist = [list(row) for row in base_matrix.distance_m]
    dur = [list(row) for row in base_matrix.duration_s]

    # Use the strongest applicable observation rather than compounding
    # overlapping estimates for the same edge.
    node_multipliers = [1.0] * n
    for tz in traffic_multipliers:
        area = str(tz.get("area", "all"))
        mult = max(1.0, float(tz.get("multiplier", 1.5)))
        for i, lid in enumerate(base_matrix.location_ids):
            if _location_matches_area(lid, *base_matrix.coords[lid], area, strict=bool(tz.get("exact_location"))):
                node_multipliers[i] = max(node_multipliers[i], mult)
    for i in range(n):
        for j in range(n):
            if i != j and dur[i][j] < UNREACHABLE_SENTINEL:
                dur[i][j] = int(round(dur[i][j] * max(node_multipliers[i], node_multipliers[j])))

    # 2. Apply road closures + Floyd-Warshall detour across remaining open edges
    closure_note = ""
    if road_closures:
        for rc in road_closures:
            la = str(rc.get("from_loc", ""))
            lb = str(rc.get("to_loc", ""))
            bidir = bool(rc.get("bidirectional", True))
            if la in base_matrix._id_to_idx and lb in base_matrix._id_to_idx:
                ia, ib = base_matrix.index_of(la), base_matrix.index_of(lb)
                dist[ia][ib] = UNREACHABLE_SENTINEL
                dur[ia][ib] = UNREACHABLE_SENTINEL
                if bidir:
                    dist[ib][ia] = UNREACHABLE_SENTINEL
                    dur[ib][ia] = UNREACHABLE_SENTINEL

        # Recompute shortest detour paths along open edges (slightly penalized +5% turn detour)
        for k in range(n):
            for i in range(n):
                if dur[i][k] >= UNREACHABLE_SENTINEL:
                    continue
                for j in range(n):
                    if i == j or dur[k][j] >= UNREACHABLE_SENTINEL:
                        continue
                    cand_dur = dur[i][k] + dur[k][j]
                    cand_dist = dist[i][k] + dist[k][j]
                    if cand_dur < dur[i][j]:
                        dur[i][j] = cand_dur
                        dist[i][j] = cand_dist
        closure_note = f" [Road exclusions: {len(road_closures)} simulated graph segment(s)]"

    src = base_matrix.source
    if traffic_multipliers:
        src += f" [Traffic x{max(float(tz.get('multiplier', 1.0)) for tz in traffic_multipliers):.2f}]"
    src += closure_note

    return TravelMatrix(
        location_ids=list(base_matrix.location_ids),
        coords=dict(base_matrix.coords),
        distance_m=dist,
        duration_s=dur,
        source=src,
        profile=base_matrix.profile,
        units=base_matrix.units,
        generated_date=base_matrix.generated_date,
        is_estimated=base_matrix.is_estimated or bool(road_closures) or bool(traffic_multipliers),
        cache_key=base_matrix.cache_key,
        fallback_used=base_matrix.fallback_used,
        fallback_reason=base_matrix.fallback_reason,
        cache_hit=base_matrix.cache_hit,
    )


def _sync_order_states_to_plan(state: SimulationState, plan: PlanResult) -> None:
    """Refresh pending order ETAs/rider links from plan without touching frozen completed/failed/cancelled orders."""
    eta_map: dict[str, tuple[str, str, int, float]] = {}
    for r in plan.routes:
        for st in r.stops:
            for oid in st.order_ids:
                ost = state.order_states.get(oid)
                if not respects_rescheduled_window(ost, st):
                    continue
                if ost and ost.retry_not_before_s is not None and st.service_start_s < ost.retry_not_before_s:
                    continue
                pr = plan.parcel_risks.get(oid)
                p = pr.failure_prob if pr else state.order_states.get(oid, LiveOrderState(oid)).failure_prob
                eta_map[oid] = (r.rider_id, st.visit_id, st.service_start_s, p)

    for oid, ost in state.order_states.items():
        if ost.status in ("delivered", "failed", "cancelled"):
            continue
        if oid in eta_map:
            rid, vid, eta_s, p = eta_map[oid]
            ost.status = "pending"
            ost.assigned_rider = rid
            ost.assigned_visit_id = vid
            ost.eta_s = eta_s
            ost.is_delayed = eta_s > ost.promised_end_s
            ost.failure_prob = p
            if ost.awaiting_hub_pickup:
                ost.awaiting_hub_pickup = False
                ost.onboard_physical = True
        elif (
            ost.status == "pending"
            and ost.assigned_rider in state.rider_states
            and not state.rider_states[ost.assigned_rider].available
        ):
            # A parcel omitted by a recovery plan is still physically held by
            # the offline rider. Removing its planned stop is not a handover.
            ost.assigned_visit_id = None
            ost.eta_s = None
            ost.is_delayed = state.sim_time_s > ost.promised_end_s
        elif ost.rescheduled_start_s is not None and ost.status == "pending":
            # No feasible visit yet; retain physical custody for a future replan.
            ost.assigned_visit_id = None
            ost.eta_s = None
            ost.is_delayed = state.sim_time_s > ost.promised_end_s
        elif ost.retry_not_before_s is not None:
            # An omitted retry is not a successful handover. Keep its custody.
            ost.status = "failed"
            ost.assigned_visit_id = None
            ost.eta_s = None
        elif ost.status == "pending" and ost.onboard_physical and ost.assigned_rider in state.rider_states:
            # An omitted delivery is not a physical unload.
            ost.assigned_visit_id = None
            ost.eta_s = None
            ost.is_delayed = state.sim_time_s > ost.promised_end_s
        else:
            ost.status = "unassigned"
            ost.onboard_physical = False
            ost.assigned_rider = None
            ost.assigned_visit_id = None
            ost.eta_s = None


def trigger_disruption(
    state: SimulationState,
    rb: RiskModelBundle,
    event_type: str,
    params: dict[str, Any],
    idempotency_key: str | None = None,
) -> dict[str, Any]:
    """Commit a disruption and its recovery proposal together, or neither."""
    if idempotency_key and idempotency_key in state.processed_event_keys:
        view = settle_and_evaluate_simulation(state)
        proposal = state.pending_proposal
        return {
            "accepted": True,
            "deduplicated": True,
            "message": f"Duplicate event key '{idempotency_key}' ignored cleanly.",
            "proposal": proposal,
            "explanation": proposal.get("explanation") if proposal else None,
            "simulation": view,
        }

    # Validation, event mutations, and replanning must all succeed before we
    # publish anything to the live state. The service holds its simulation lock
    # during this operation; a failed request leaves the existing proposal,
    # rider custody, costs, and idempotency keys intact for a clean retry.
    if state.pending_proposal and any(item["status"] == "proposal_pending" for item in state.incidents.values()):
        raise ValueError("Decide the pending incident proposal first.")
    staged = copy.deepcopy(state)
    result = _apply_disruption(staged, rb, event_type, params)
    if idempotency_key:
        staged.processed_event_keys.append(idempotency_key)
    # Preserve the identity of the SimulationState held by the service/demo.
    vars(state).update(vars(staged))
    return result


def _apply_disruption(
    state: SimulationState,
    rb: RiskModelBundle,
    event_type: str,
    params: dict[str, Any],
) -> dict[str, Any]:
    """Apply an event to an isolated working state and evaluate recovery."""

    # First settle current clock state so completed deliveries before now stay strictly frozen
    settle_and_evaluate_simulation(state)

    # Snapshot pre-disruption active plan so Scenario A = exact state before this disruption
    state.pre_disruption_plan = copy.deepcopy(state.active_plan)
    pre_disruption_cost = capture_pre_disruption_cost(state)
    order_map = {o.order_id: o for o in state.orders}
    settings = state.settings
    new_order_obj: Order | None = None
    retry_order: Order | None = None
    event_extra: dict[str, Any] = {}

    if event_type == "customer_unavailable":
        oid = str(params.get("order_id", "")).strip()
        if oid not in order_map:
            raise ValueError(f"Order '{oid}' not found.")
        ost = state.order_states[oid]
        if ost.status != "pending":
            raise ValueError(f"Order '{oid}' is already '{ost.status}' and cannot be rescheduled.")
        new_start_ist = str(params.get("new_start_ist", "16:00"))
        new_end_ist = str(params.get("new_end_ist", "18:00"))
        ns = ist_to_seconds(new_start_ist)
        ne = ist_to_seconds(new_end_ist)
        min_svc_s = (settings.entry_service_min + settings.per_parcel_service_min) * 60
        if ne - ns < min_svc_s:
            raise ValueError("New availability window must be wider than minimum service time.")

        old_o = order_map[oid]
        # Allow customer availability rescheduling within shift bounds
        ns = max(ns, state.sim_time_s, settings.shift_start_s)
        if ns + min_svc_s > ne:
            raise ValueError(
                f"New availability {new_start_ist}–{new_end_ist} already passed relative to current clock {seconds_to_ist(state.sim_time_s)} local time."
            )
        if ns + min_svc_s > settings.shift_end_s:
            raise ValueError("New availability does not allow delivery within the rider shift.")
        # Explicit customer rescheduling replaces the old promised window;
        # ordinary initial confirmations still intersect the original window.
        updated_o = replace(old_o, window_start_s=ns, window_end_s=ne, confirmed_start_s=ns, confirmed_end_s=ne)
        state.orders = [updated_o if o.order_id == oid else o for o in state.orders]
        ost.promised_end_s = updated_o.effective_end_s
        ost.rescheduled_start_s = ns
        ost.rescheduled_end_s = ne
        if not any(oid in st.order_ids and respects_rescheduled_window(ost, st)
                   for r in state.active_plan.routes if r.rider_id == ost.assigned_rider for st in r.stops):
            ost.eta_s = None
            ost.assigned_visit_id = None
            ost.is_delayed = state.sim_time_s > ost.promised_end_s
        ost.confirmed_window_ist = f"{seconds_to_ist(ns)}–{seconds_to_ist(ne)}"
        if not old_o.has_confirmation:
            state.incurred_contact_rs += settings.contact_cost_rs

        slot_scores = {}
        if rb.available:
            for sl, (p_val, _) in rb.score_order_all_slots(updated_o).items():
                slot_scores[sl] = round(p_val, 4)
            new_p, _ = rb.score_order_slot(updated_o, slot_for_time(ns))
            ost.failure_prob = new_p

        event_extra = {
            "order_id": oid,
            "new_window_ist": f"{seconds_to_ist(ns)}–{seconds_to_ist(ne)}",
            "slot_probabilities": slot_scores,
        }
        affected = oid
        window = f"{seconds_to_ist(ns)}-{seconds_to_ist(ne)} local time"
        action = params.get("customer_action")
        ost.availability_source = ("customer_portal" if action in ("confirm_availability", "request_slot")
                                   else "dispatcher_verified" if action == "dispatcher_verified"
                                   else "dispatcher_simulation")
        if action == "dispatcher_verified":
            title = f"Dispatcher Verified Simulated Window: {oid}"
            summary = f"Dispatcher verified the simulated availability of {oid} for {window}."
        elif action == "confirm_availability":
            title = f"Customer Availability Confirmed: {oid}"
            summary = f"Customer {oid} confirmed availability for {window}."
        elif action == "request_slot":
            title = f"Customer Slot Change: {oid}"
            summary = f"Customer {oid} requested a new delivery window of {window}."
        else:
            title = f"Customer Unavailable: {oid}"
            summary = f"Customer {oid} requested availability shift to {window}."

    elif event_type == "traffic_congestion":
        area = str(params.get("area", "HSR" if state.settings.region_id == "bengaluru" else "all")).strip()
        regional = state.settings.region_id != "bengaluru"
        if regional and area.lower() not in ("all", "all_hub") and area not in state.base_matrix.coords:
            raise ValueError("Use all locations or an existing location ID for regional traffic.")
        multiplier = float(params.get("multiplier", 1.6))
        duration_min = int(params.get("duration_min", 60))
        if not math.isfinite(multiplier) or not 1.05 <= multiplier <= 4.0:
            raise ValueError("Traffic multiplier must be between 1.05 and 4.0.")
        if duration_min < 5 or duration_min > 480:
            raise ValueError("Duration must be between 5 and 480 minutes.")

        if not area or not any(
            _location_matches_area(lid, *state.base_matrix.coords[lid], area, strict=regional)
            for lid in state.base_matrix.location_ids
        ):
            raise ValueError("Traffic area must match at least one scenario location.")

        state.traffic_multipliers.append(
            {
                "area": area,
                "exact_location": regional,
                "source": "dispatcher_simulation",
                "multiplier": multiplier,
                "duration_min": duration_min,
                "started_at_s": state.sim_time_s,
                "expires_at_s": state.sim_time_s + duration_min * 60,
                "expires_at_ist": seconds_to_ist(state.sim_time_s + duration_min * 60),
            }
        )
        state.effective_matrix = apply_matrix_perturbations(
            state.base_matrix, state.road_closures, state.traffic_multipliers
        )
        affected = area
        title = f"Traffic Congestion ({area} ×{multiplier:.2f})"
        summary = f"Applied {multiplier:.2f}x travel duration in {area} for {duration_min} min until {seconds_to_ist(state.sim_time_s + duration_min * 60)} local time."

    elif event_type == "rider_breakdown":
        rid = str(params.get("rider_id", "R2")).strip()
        rs = state.rider_states.get(rid)
        if rs is None:
            raise ValueError(f"Rider '{rid}' not found.")
        if not rs.available:
            raise ValueError(f"Rider '{rid}' is already marked unavailable.")
        rs.available = False
        rs.breakdown_at_s = state.sim_time_s
        rs.breakdown_lat = rs.lat
        rs.breakdown_lon = rs.lon
        rs.status = "broken_down"
        affected = rid

        stranded = sorted(
            oid for oid in stranded_order_ids(state)
            if state.order_states[oid].assigned_rider == rid
        )
        event_extra = {
            "rider_id": rid,
            "breakdown_coords": [round(rs.lat, 5), round(rs.lon, 5)],
            "stranded_orders": stranded,
        }
        title = f"Rider Breakdown: {rid}"
        summary = (
            f"Rider {rid} broke down at ({rs.lat:.4f}, {rs.lon:.4f}) at {seconds_to_ist(state.sim_time_s)} local time "
            f"with {len(stranded)} pending parcel(s) requiring physical handover."
        )

    elif event_type == "road_closure":
        from_loc = str(params.get("from_loc", settings.depot_id)).strip()
        to_loc = str(params.get("to_loc", "")).strip()
        coords = state.base_matrix.coords
        if from_loc not in coords or (to_loc and to_loc not in coords):
            raise ValueError("Provide distinct valid location IDs for road closure.")
        if not to_loc:
            # Only infer a corridor when no destination is supplied.
            # Skip same-location stops, completed deliveries, and invalid nodes.
            for r in state.active_plan.routes:
                for idx, st in enumerate(r.stops):
                    previous = settings.depot_id if idx == 0 else r.stops[idx - 1].entrance_id
                    if previous not in coords or st.entrance_id not in coords or previous == st.entrance_id:
                        continue
                    if any(oid in state.order_states and state.order_states[oid].status == "pending"
                           for oid in st.order_ids):
                        if "from_loc" in params and previous != from_loc:
                            continue
                        from_loc, to_loc = previous, st.entrance_id
                        break
                if to_loc:
                    break
        if from_loc not in coords or to_loc not in coords or from_loc == to_loc:
            raise ValueError("Provide distinct valid location IDs for road closure.")
        bidirectional = params.get("bidirectional", True)
        if not isinstance(bidirectional, bool):
            raise ValueError("Road closure bidirectional must be a boolean.")

        state.road_closures.append(
            {
                "from_loc": from_loc,
                "to_loc": to_loc,
                "bidirectional": bidirectional,
                "mode_note": "Simulated local road-graph exclusion (OSRM turn-exclusion unsupported offline)",
                "closed_at_ist": seconds_to_ist(state.sim_time_s),
            }
        )
        state.effective_matrix = apply_matrix_perturbations(
            state.base_matrix, state.road_closures, state.traffic_multipliers
        )
        affected = f"{from_loc}↔{to_loc}"
        title = f"Road Closure: {from_loc} ↔ {to_loc}"
        summary = (
            f"Blocked road corridor {from_loc}↔{to_loc} (simulated local road-graph exclusion; "
            f"shortest open detour recalculated)."
        )

    elif event_type == "urgent_order":
        oid = str(params.get("order_id", "")).strip() or f"URG{state.disruption_count + 1:02d}"
        if oid in order_map:
            raise ValueError(f"Order '{oid}' already exists.")
        ent_id = str(params.get("entrance_id", "E_URG01")).strip() or f"E_{oid}"
        lat = float(params.get("lat", state.settings.depot_lat))
        lon = float(params.get("lon", state.settings.depot_lon))
        if not math.isfinite(lat) or not math.isfinite(lon) or not (-90 <= lat <= 90 and -180 <= lon <= 180):
            raise ValueError("Urgent order coordinates must be finite, valid latitude and longitude.")
        if settings.region_id != "bengaluru" and (abs(lat - settings.depot_lat) > 2 or abs(lon - settings.depot_lon) > 2):
            raise ValueError("Urgent order coordinates must be inside the active regional service area.")
        if ent_id == settings.depot_id or ent_id.startswith(("CUR_", "HANDOVER_")):
            raise ValueError("Urgent order entrance ID is reserved for routing infrastructure.")
        if ent_id in state.base_matrix.coords:
            old_lat, old_lon = state.base_matrix.coords[ent_id]
            if abs(old_lat - lat) > 1e-6 or abs(old_lon - lon) > 1e-6:
                raise ValueError("Entrance ID already exists with different coordinates; use a unique entrance ID.")
        weight_g = int(params.get("weight_g", 1100))
        if weight_g <= 0 or weight_g > settings.rider_capacity_g:
            raise ValueError(f"Weight must be between 1 and {settings.rider_capacity_g} g.")
        ws = ist_to_seconds(str(params.get("window_start_ist", "14:00")))
        we = ist_to_seconds(str(params.get("window_end_ist", "17:30")))
        svc_s = (settings.entry_service_min + settings.per_parcel_service_min) * 60
        if max(ws, state.sim_time_s, settings.shift_start_s) + svc_s > min(we, settings.shift_end_s):
            raise ValueError("Urgent order window must allow service within the rider shift.")
        payment = "COD" if str(params.get("payment", "COD")).upper() == "COD" else "prepaid"
        addr_type = "office" if str(params.get("address_type", "home")).lower() == "office" else "home"

        new_order_obj = Order(
            order_id=oid,
            date=state.orders[0].date if state.orders else "2026-12-15",
            entrance_id=ent_id,
            lat=lat,
            lon=lon,
            weight_g=weight_g,
            window_start_s=ws,
            window_end_s=we,
            payment=payment,
            address_type=addr_type,
            address_complete=1,
            prior_attempts=0,
            prior_failures=0,
            preferred_slot="afternoon",
        )
        state.orders.append(new_order_obj)
        state.base_matrix = _extend_matrix_with_virtual_nodes(
            state.base_matrix, [(ent_id, lat, lon)], settings
        )
        state.effective_matrix = apply_matrix_perturbations(
            state.base_matrix, state.road_closures, state.traffic_multipliers
        )
        p_init = rb.score_order_slot(new_order_obj, slot_for_time(max(ws, state.sim_time_s)))[0] if rb.available else 0.0
        state.order_states[oid] = LiveOrderState(
            order_id=oid,
            status="unassigned",
            promised_end_s=we,
            failure_prob=p_init,
            onboard_physical=False,
            awaiting_hub_pickup=True,
        )
        if state.status == "completed":
            state.status = "paused"
        affected = oid
        title = f"Urgent Order Inserted: {oid}"
        summary = (
            f"Inserted urgent {weight_g} g {payment} order {oid} at ({lat:.4f}, {lon:.4f}), "
            f"window {seconds_to_ist(ws)}–{seconds_to_ist(we)} local time."
        )

    elif event_type == "order_cancellation":
        oid = str(params.get("order_id", "")).strip()
        if oid not in order_map:
            raise ValueError(f"Order '{oid}' not found.")
        ost = state.order_states[oid]
        if ost.status != "pending" and not (ost.status == "unassigned" and ost.awaiting_hub_pickup):
            raise ValueError(f"Order '{oid}' is '{ost.status}' and cannot be cancelled.")
        ost.status = "cancelled"
        ost.awaiting_hub_pickup = False
        ost.failure_prob = 0.0
        assigned_rid = ost.assigned_rider
        carried_back = False
        if assigned_rid:
            r_route = next((r for r in state.active_plan.routes if r.rider_id == assigned_rid), None)
            rs = state.rider_states.get(assigned_rid)
            if r_route and rs and ost.onboard_physical and not rider_can_load_at_hub(state, assigned_rid):
                if oid not in rs.carried_cancelled_order_ids:
                    rs.carried_cancelled_order_ids.append(oid)
                carried_back = True
        ost.onboard_physical = carried_back
        affected = oid
        event_extra = {"order_id": oid, "carried_on_van_to_hub": carried_back, "rider_id": assigned_rid}
        title = f"Order Cancelled: {oid}"
        summary = (
            f"Cancelled delivery obligation for {oid}. "
            + (
                f"Rider {assigned_rid} has already departed hub and physically carries {oid} ({order_map[oid].weight_g} g) until depot return."
                if carried_back
                else "Parcel remains at hub (zero load penalty)."
            )
        )

    elif event_type == "failed_delivery":
        oid = str(params.get("order_id", "")).strip()
        reason = str(params.get("failure_reason", "Customer not available")).strip() or "Customer not available"
        if oid not in order_map:
            raise ValueError(f"Order '{oid}' not found.")
        ost = state.order_states[oid]
        if ost.status != "pending":
            raise ValueError(f"Order '{oid}' is already '{ost.status}'.")
        if ost.attempt_count >= 2:
            raise ValueError(f"Order '{oid}' has already exhausted maximum 1 same-day retry.")

        ost.status = "failed"
        ost.attempt_count += 1
        ost.failure_reason = reason
        ost.completed_at_s = state.sim_time_s
        ost.eta_s = None
        state.incurred_retry_rs += settings.retry_cost_rs

        # Evaluate if same-day reattempt is requested
        evaluate_reattempt = bool(params.get("evaluate_same_day_reattempt", True))
        if evaluate_reattempt and ost.attempt_count == 1:
            # Make parcel re-eligible as pending for same-day afternoon/evening retry evaluation
            old_o = order_map[oid]
            re_s = max(state.sim_time_s + 900, old_o.effective_start_s)
            svc_s = (settings.entry_service_min + settings.per_parcel_service_min) * 60
            if (ost.assigned_rider in state.rider_states
                and state.rider_states[ost.assigned_rider].available
                and re_s + svc_s <= min(settings.shift_end_s, old_o.effective_end_s)):
                ost.retry_not_before_s = re_s
                retry_order = replace(old_o, window_start_s=re_s)
        affected = oid
        event_extra = {"order_id": oid, "failure_reason": reason, "attempt_number": ost.attempt_count}
        title = f"Failed Handover Attempt #{ost.attempt_count}: {oid}"
        summary = f"Recorded failure for {oid} ({reason}). Evaluated same-day reattempt vs ₹{settings.retry_cost_rs:.0f} later retry."

    else:
        raise ValueError(f"Unsupported disruption type '{event_type}'.")

    state.disruption_count += 1
    append_timeline_event(
        state,
        event_type=f"disruption_{event_type}",
        title=title,
        summary=summary,
        details=event_extra,
    )

    proposal, explanation = evaluate_disruption_and_propose(
        state,
        rb,
        trigger_event=title,
        affected_target=affected,
        new_order=new_order_obj,
        retry_order=retry_order,
        pre_disruption_cost=pre_disruption_cost,
    )
    state.pending_proposal = proposal
    eval_snap = settle_and_evaluate_simulation(state)

    return {
        "accepted": True,
        "deduplicated": False,
        "message": summary,
        "proposal": proposal,
        "explanation": explanation,
        "simulation": eval_snap,
    }


def accept_pending_proposal(state: SimulationState, proposal_id: str | None = None) -> dict[str, Any]:
    """Accept pending rolling-horizon proposal, saving rollback checkpoint and preserving completed deliveries."""
    prop = state.pending_proposal
    if prop is None:
        raise ValueError("No pending route proposal to accept.")
    if proposal_id and prop["proposal_id"] != proposal_id:
        raise ValueError(f"Proposal '{proposal_id}' does not match active pending proposal '{prop['proposal_id']}'.")

    # Exact timestamps are required; minute-formatted display strings cannot
    # establish whether a proposal is still valid at the execution horizon.
    if prop.get("created_at_s") is None or prop.get("created_disruption_count") is None:
        raise ValueError("Proposal timestamp or version cannot be verified. Reject it and compute a fresh proposal.")
    if prop["created_at_s"] != state.sim_time_s or prop["created_disruption_count"] != state.disruption_count:
        raise ValueError("This proposal is stale. Reject it and compute a fresh proposal from the current simulation.")

    new_plan = deserialize_plan(prop["proposed_plan_serialized"])
    hub_pickups = {oid: r.rider_id for r in new_plan.routes for st in r.stops for oid in st.order_ids
                   if oid in state.order_states and state.order_states[oid].awaiting_hub_pickup}
    if any(not rider_can_load_at_hub(state, rid) for rid in hub_pickups.values()):
        raise ValueError("An urgent parcel is still at the hub; the proposed rider cannot load it. Compute a fresh proposal.")

    # Validate actual post-acceptance custody rather than trusting a serialized
    # route's peak-load number (including proposals saved by older versions).
    preview = copy.copy(state)
    preview.order_states = copy.deepcopy(state.order_states)
    _sync_order_states_to_plan(preview, new_plan)
    weights = {order.order_id: order.weight_g for order in state.orders}
    for rid, rs in state.rider_states.items():
        if not rs.available:
            continue
        projected_load = sum(weights.get(oid, 0) for oid in physical_parcel_ids(preview, rid))
        if projected_load > state.settings.rider_capacity_g:
            raise ValueError(f"Rider {rid} capacity exceeded ({projected_load} g). Compute a fresh proposal.")

    # Save rollback snapshot BEFORE applying Scenario C (preserving completed delivery timestamps cleanly!)
    state.history_snapshots.append(
        {
            "snapshot_tag": f"BEFORE_{prop['proposal_id']}",
            "saved_at_ist": seconds_to_ist(state.sim_time_s),
            "saved_at_s": state.sim_time_s,
            "disruption_count": state.disruption_count,
            "rider_availability": {rid: rs.available for rid, rs in state.rider_states.items()},
            "trigger_event": prop["trigger_event"],
            "active_plan": _serialize_plan(state.active_plan),
            "rider_transfer_costs": {rid: rs.transfer_cost_rs for rid, rs in state.rider_states.items()},
            "hub_pickup_committed": sorted(hub_pickups),
            "availability_invalidated": any(
                ost.status == "pending" and ost.rescheduled_start_s is not None
                and not any(oid in st.order_ids and respects_rescheduled_window(ost, st)
                            for r in state.active_plan.routes if r.rider_id == ost.assigned_rider for st in r.stops)
                for oid, ost in state.order_states.items()
            ),
        }
    )

    state.active_plan = new_plan
    # Only an accepted, feasible new visit can reactivate a failed parcel.
    activated = []
    for oid in prop.get("retry_order_ids", []):
        ost = state.order_states.get(oid)
        if not ost or ost.status != "failed" or ost.retry_not_before_s is None:
            continue
        if any(r.rider_id == ost.assigned_rider and state.rider_states[r.rider_id].available
               and r.is_feasible and oid in st.order_ids and st.service_start_s >= ost.retry_not_before_s
               for r in new_plan.routes for st in r.stops):
            ost.status = "pending"
            ost.completed_at_s = None
            activated.append(oid)
    state.history_snapshots[-1]["retry_activated"] = activated

    # Update physical transfer charges and pending order ETAs
    for rid, tc in prop.get("rider_transfer_costs", {}).items():
        if rid in state.rider_states:
            state.rider_states[rid].transfer_cost_rs += float(tc)

    new_assignments = {
        oid: route.rider_id
        for route in new_plan.routes
        if state.rider_states[route.rider_id].available
        for stop in route.stops
        for oid in stop.order_ids
        if respects_rescheduled_window(state.order_states.get(oid), stop)
    }
    for oid in prop.get("handover_orders", []):
        ost = state.order_states.get(oid)
        if (
            ost and ost.status == "pending" and oid in new_assignments
            and ost.assigned_rider != new_assignments[oid]
        ):
            ost.transferred_from_rider = ost.assigned_rider

    _sync_order_states_to_plan(state, new_plan)
    # Clear old stored route geometries for re-routed riders so schematic/OSRM cleanly reflects updated sequence
    state.route_geometries = {}
    state.pending_proposal = None
    state.last_tick_mono = time.monotonic()

    append_timeline_event(
        state,
        event_type="proposal_accepted",
        title=f"Accepted Proposal ({prop['trigger_event']})",
        summary=(
            f"Dispatcher accepted dynamic reoptimisation {prop['proposal_id']}: "
            f"estimated fallback minus recovery cost ₹{prop['cost_analysis']['estimated_loss_avoided_rs']:.2f}."
        ),
        details={"proposal_id": prop["proposal_id"], "cost_analysis": prop["cost_analysis"], "explanation": prop.get("explanation")},
    )
    sim_view = settle_and_evaluate_simulation(state)
    return {"status": "accepted", "proposal_id": prop["proposal_id"], "simulation": sim_view}


def reject_pending_proposal(state: SimulationState, proposal_id: str | None = None) -> dict[str, Any]:
    """Reject proposed rolling-horizon changes while keeping current execution intact."""
    prop = state.pending_proposal
    if prop is None:
        raise ValueError("No pending route proposal to reject.")
    if proposal_id and prop["proposal_id"] != proposal_id:
        raise ValueError(f"Proposal '{proposal_id}' mismatch.")

    state.pending_proposal = None
    state.last_tick_mono = time.monotonic()
    stranded = sorted(stranded_order_ids(state))
    append_timeline_event(
        state,
        event_type="proposal_rejected",
        title=f"Rejected Proposal ({prop['trigger_event']})",
        summary=(
            f"Dispatcher rejected proposed route update {prop['proposal_id']}; continuing current plan."
            + (f" {len(stranded)} parcel(s) remain stranded and require recovery." if stranded else "")
        ),
        details={"proposal_id": prop["proposal_id"], "stranded_orders": stranded, "explanation": prop.get("explanation")},
    )
    sim_view = settle_and_evaluate_simulation(state)
    return {"status": "rejected", "proposal_id": prop["proposal_id"], "simulation": sim_view}


def restore_previous_plan(state: SimulationState) -> dict[str, Any]:
    """Restore a route-only checkpoint when doing so cannot undo live execution."""
    if not state.history_snapshots:
        raise ValueError("No previous plan snapshot available to restore.")
    block_reason = previous_plan_restore_block_reason(state)
    if block_reason:
        raise ValueError(block_reason)

    snap = state.history_snapshots[-1]
    restored = deserialize_plan(snap["active_plan"])
    state.history_snapshots.pop()
    state.active_plan = restored
    # Incurred costs are an execution ledger, never a rollback target.

    # IMPORTANT: Only pending ETAs are restored; completed/failed/cancelled statuses stay untouched!
    _sync_order_states_to_plan(state, restored)
    state.route_geometries = {}
    state.pending_proposal = None

    append_timeline_event(
        state,
        event_type="plan_restored",
        title=f"Restored Previous Plan ({snap['snapshot_tag']})",
        summary=(
            f"Restored route sequence from {snap['saved_at_ist']} local time while preserving all "
            f"completed deliveries and attempt records."
        ),
    )
    sim_view = settle_and_evaluate_simulation(state)
    return {"status": "restored", "restored_tag": snap["snapshot_tag"], "simulation": sim_view}
