"""Rolling-horizon dynamic route reoptimisation, physical handover checks, Scenario A/B/C cost analysis, and explainability."""

from __future__ import annotations

import copy
import math
import time
import uuid
from dataclasses import asdict, replace
from typing import Any

from raahi.costs import compute_labour_cost_rs
from raahi.grouping import build_compatible_visits, make_singleton_visits
from raahi.live.models import SimulationState, append_timeline_event, respects_rescheduled_window, rider_can_load_at_hub, physical_parcel_ids, unresolved_live_order_ids
from raahi.models import (
    Order,
    ParcelRisk,
    PlanResult,
    RiderRoute,
    RouteStop,
    ScenarioSettings,
    TravelMatrix,
    UnassignedRecord,
    VisitGroup,
    seconds_to_ist,
    slot_for_time,
)
from raahi.risk import RiskModelBundle
from raahi.travel import UNREACHABLE_SENTINEL, haversine_metres

HANDOVER_TRANSFER_TIME_S = 300  # 5 minutes physical parcel transfer at handover point
HANDOVER_TRANSFER_COST_RS = 25.0  # INR 25 operational handover surcharge


def _extend_matrix_with_virtual_nodes(
    base_matrix: TravelMatrix,
    virtual_nodes: list[tuple[str, float, float]],
    settings: ScenarioSettings,
    *,
    traffic_multipliers: list[dict[str, Any]] | None = None,
) -> TravelMatrix:
    """Augment a matrix; when replanning, preserve effective edges at known locations.

    Off-node positions have estimated geometric connections, not road topology.
    Only these fresh edges need active traffic applied; existing/aliased edges
    already contain the effective traffic and closure detours.
    """
    to_add = []
    seen = set(base_matrix.coords)
    for nid, lat, lon in virtual_nodes:
        if nid not in seen:
            seen.add(nid)
            to_add.append((nid, lat, lon))
    if not to_add:
        return base_matrix

    new_ids = list(base_matrix.location_ids) + [nid for nid, _, _ in to_add]
    new_coords = dict(base_matrix.coords)
    for nid, lat, lon in to_add:
        new_coords[nid] = (lat, lon)

    old_n = len(base_matrix.location_ids)
    total_n = len(new_ids)
    dist_m = [[0] * total_n for _ in range(total_n)]
    dur_s = [[0] * total_n for _ in range(total_n)]
    speed_mps = max(1.0, (settings.speed_kmh * 1000.0) / 3600.0)

    for i in range(old_n):
        for j in range(old_n):
            dist_m[i][j] = base_matrix.distance_m[i][j]
            dur_s[i][j] = base_matrix.duration_s[i][j]

    aliases = {i: i for i in range(old_n)}
    traffic_zones = []
    if traffic_multipliers is not None:
        # Local import avoids the disruption/replanning module dependency cycle.
        from raahi.live.disruptions import _location_matches_area

        for i in range(old_n, total_n):
            lat, lon = new_coords[new_ids[i]]
            for j in range(old_n):
                known_lat, known_lon = new_coords[new_ids[j]]
                if haversine_metres(lat, lon, known_lat, known_lon) <= 1.0:
                    aliases[i] = j
                    break
        for zone in traffic_multipliers:
            area = str(zone.get("area", "all"))
            affected = {
                i for i in range(total_n)
                if _location_matches_area(
                    new_ids[aliases.get(i, i)], *new_coords[new_ids[i]], area,
                    strict=bool(zone.get("exact_location")),
                )
            }
            traffic_zones.append((affected, max(1.0, float(zone.get("multiplier", 1.5)))))

    for i in range(total_n):
        lat1, lon1 = new_coords[new_ids[i]]
        for j in range(total_n):
            if i == j:
                continue
            if i < old_n and j < old_n:
                continue
            if i in aliases and j in aliases:
                # Inherit asymmetric routes and unreachable sentinels exactly.
                dist_m[i][j] = base_matrix.distance_m[aliases[i]][aliases[j]]
                dur_s[i][j] = base_matrix.duration_s[aliases[i]][aliases[j]]
                continue
            lat2, lon2 = new_coords[new_ids[j]]
            straight = haversine_metres(lat1, lon1, lat2, lon2)
            d_val = max(1, int(round(straight * settings.detour_factor))) if straight > 1.0 else 0
            t_val = max(1, int(round(d_val / speed_mps))) if d_val > 0 else 0
            edge_multiplier = max(
                (multiplier for affected, multiplier in traffic_zones if i in affected or j in affected),
                default=1.0,
            )
            t_val = int(round(t_val * edge_multiplier))
            dist_m[i][j] = d_val
            dur_s[i][j] = t_val

    return TravelMatrix(
        location_ids=new_ids,
        coords=new_coords,
        distance_m=dist_m,
        duration_s=dur_s,
        source=base_matrix.source,
        profile=base_matrix.profile,
        units=base_matrix.units,
        generated_date=base_matrix.generated_date,
        is_estimated=base_matrix.is_estimated,
        cache_key=base_matrix.cache_key,
        fallback_used=base_matrix.fallback_used,
        fallback_reason=base_matrix.fallback_reason,
        cache_hit=base_matrix.cache_hit,
    )


def _split_locked_and_open_stops(
    route: RiderRoute,
    t_now: int,
    order_states: dict[str, Any],
) -> tuple[list[RouteStop], list[str]]:
    """Split a rider route at sim_time_s into immutable committed stops vs re-optimisable pending order IDs.

    Locked stops include:
    - Stops already finished (service_end_s <= t_now)
    - Stops currently waiting or actively servicing (arrival_s <= t_now < service_end_s)
    - Stops with any already-settled delivery/failure/cancellation
    """
    locked_stops: list[RouteStop] = []
    open_order_ids: list[str] = []
    valid_rescheduled = {
        oid for st in route.stops for oid in st.order_ids
        if oid in order_states and order_states[oid].status == "pending"
        and order_states[oid].assigned_rider == route.rider_id
        and order_states[oid].rescheduled_start_s is not None
        and respects_rescheduled_window(order_states[oid], st)
    }

    for st in route.stops:
        statuses = [order_states[oid].status for oid in st.order_ids if oid in order_states]
        has_settled = any(s == "delivered" for s in statuses) or any(
            order_states[oid].status == "failed" and order_states[oid].retry_not_before_s is None
            for oid in st.order_ids if oid in order_states
        )
        ongoing = st.arrival_s <= t_now
        if ongoing or has_settled or (statuses and all(s == "cancelled" for s in statuses)):
            locked_stops.append(st)
            # Note: any still-pending sibling at an ongoing/locked stop remains committed there
        else:
            for oid in st.order_ids:
                if oid in order_states and order_states[oid].status == "pending" and (
                    order_states[oid].retry_not_before_s is None or st.service_start_s >= order_states[oid].retry_not_before_s
                ):
                    ost = order_states[oid]
                    if ost.assigned_rider != route.rider_id or (
                        ost.rescheduled_start_s is not None and oid in valid_rescheduled
                        and not respects_rescheduled_window(ost, st)
                    ):
                        continue
                    open_order_ids.append(oid)

    # Even a committed/finished old stop cannot freeze a parcel into a window
    # the customer has changed. Preserve the travelled waypoint, not the obligation.
    open_order_ids.extend(oid for oid, ost in order_states.items()
        if ost.status == "pending" and ost.rescheduled_start_s is not None
        and ost.assigned_rider == route.rider_id and oid not in valid_rescheduled)
    committed_ids = {
        oid for st in locked_stops for oid in st.order_ids
        if oid in order_states and order_states[oid].assigned_visit_id == st.visit_id
        and respects_rescheduled_window(order_states[oid], st)
        and (order_states[oid].retry_not_before_s is None
             or st.service_start_s >= order_states[oid].retry_not_before_s)
    }
    open_order_ids.extend(oid for oid, ost in order_states.items()
        if ost.status == "pending" and ost.onboard_physical
        and ost.assigned_rider == route.rider_id and oid not in committed_ids)
    return locked_stops, list(dict.fromkeys(open_order_ids))


def _offline_rider_stops_and_parcels(
    state: SimulationState, route: RiderRoute, order_map: dict[str, Order]
) -> tuple[list[RouteStop], list[str]]:
    """Keep historical outcomes, but never lock a pending parcel to an offline route.

    A previous accepted plan may have removed its stop entirely. The live order
    state, not the obsolete schedule, is the authority for outstanding custody.
    """
    locked = []
    for stop in route.stops:
        settled = tuple(
            oid for oid in stop.order_ids
            if oid in state.order_states
            and state.order_states[oid].status in ("delivered", "failed")
        )
        if settled:
            locked.append(
                stop if settled == stop.order_ids else replace(
                    stop, order_ids=settled,
                    visit_weight_g=sum(order_map[oid].weight_g for oid in settled),
                )
            )
    pending = [
        oid for oid, ost in state.order_states.items()
        if ost.status == "pending" and ost.assigned_rider == route.rider_id
    ]
    return locked, pending


def _reserved_load_for_replan(
    state: SimulationState, rider_id: str, locked_stops: list[RouteStop],
    suffix_visits: list[VisitGroup], order_map: dict[str, Order],
    outgoing_ids: set[str] | None = None,
) -> tuple[int, int]:
    """Return retained ballast and committed load, excluding the candidate suffix.

    Capacity is deliberately reserved before handovers; a parcel may be removed
    from its original rider only when another tentative route has taken it.
    Delivered history contributes no weight. A retry occupies one parcel slot.
    """
    suffix_ids = {oid for visit in suffix_visits for oid in visit.order_ids}
    remaining = physical_parcel_ids(state, rider_id) - suffix_ids - (outgoing_ids or set())
    committed_ids = {
        oid for stop in locked_stops for oid in stop.order_ids
        if oid in remaining and state.order_states[oid].status == "pending"
        and state.order_states[oid].assigned_visit_id == stop.visit_id
        and stop.service_end_s > state.sim_time_s
        and respects_rescheduled_window(state.order_states[oid], stop)
    }
    def weight(ids: set[str]) -> int:
        return sum(order_map[oid].weight_g for oid in ids if oid in order_map)
    return weight(remaining - committed_ids), weight(committed_ids)


def _replay_suffix_for_rider(
    rider_id: str,
    locked_stops: list[RouteStop],
    suffix_visits: list[VisitGroup],
    start_loc_id: str,
    start_time_s: int,
    already_dist_m: int,
    already_wait_s: int,
    already_svc_s: int,
    already_travel_s: int,
    departure_s: int,
    retained_weight_g: int,
    locked_weight_g: int,
    matrix: TravelMatrix,
    settings: ScenarioSettings,
    transfer_handovers: dict[str, tuple[str, float, float]] | None = None,
) -> tuple[RiderRoute, float]:
    """Simulate locked prefix + candidate suffix visits and return (RiderRoute, transfer_cost_rs)."""
    violations: list[str] = []
    suffix_weight = sum(v.total_weight_g for v in suffix_visits)
    peak_load_g = locked_weight_g + retained_weight_g + suffix_weight
    if peak_load_g > settings.rider_capacity_g:
        violations.append(
            f"Peak load {peak_load_g} g exceeds rider capacity {settings.rider_capacity_g} g."
        )

    stops_out: list[RouteStop] = list(locked_stops)
    cur_loc = start_loc_id
    cur_time = start_time_s
    rem_load = retained_weight_g + suffix_weight
    total_dist = already_dist_m
    total_travel = already_travel_s
    total_wait = already_wait_s
    total_svc = already_svc_s
    transfer_cost = 0.0
    visited_handovers: set[str] = set()

    seq = len(locked_stops)
    for v in suffix_visits:
        # Account for physical parcel handover if any order requires pickup from another rider's location
        if transfer_handovers:
            for oid in v.order_ids:
                if oid in transfer_handovers:
                    h_node, _, _ = transfer_handovers[oid]
                    if h_node not in visited_handovers:
                        visited_handovers.add(h_node)
                        h_dist = matrix.dist(cur_loc, h_node)
                        h_dur = matrix.dur(cur_loc, h_node)
                        if h_dist >= UNREACHABLE_SENTINEL or h_dur >= UNREACHABLE_SENTINEL:
                            violations.append(f"Unreachable handover path {cur_loc} -> {h_node}.")
                        else:
                            total_dist += h_dist
                            total_travel += h_dur
                            total_svc += HANDOVER_TRANSFER_TIME_S
                            cur_time += h_dur + HANDOVER_TRANSFER_TIME_S
                            cur_loc = h_node
                            transfer_cost += HANDOVER_TRANSFER_COST_RS

        seq += 1
        leg_dist = matrix.dist(cur_loc, v.entrance_id)
        leg_dur = matrix.dur(cur_loc, v.entrance_id)
        if leg_dist >= UNREACHABLE_SENTINEL or leg_dur >= UNREACHABLE_SENTINEL:
            violations.append(f"Blocked road segment {cur_loc} -> {v.entrance_id}.")
            leg_dist = min(leg_dist, 50000)
            leg_dur = min(leg_dur, 7200)

        arrival = cur_time + leg_dur
        wait = max(0, v.earliest_start_s - arrival)
        svc_start = arrival + wait
        svc_end = svc_start + v.service_duration_s

        if svc_start > v.latest_start_s or svc_end > v.effective_window_end_s:
            violations.append(
                f"Visit {v.visit_id} finishes {seconds_to_ist(svc_end)} > effective end {seconds_to_ist(v.effective_window_end_s)}."
            )
        if svc_end > settings.shift_end_s:
            violations.append(
                f"Visit {v.visit_id} finishes {seconds_to_ist(svc_end)} past shift end {seconds_to_ist(settings.shift_end_s)}."
            )

        rem_load = max(0, rem_load - v.total_weight_g)
        stops_out.append(
            RouteStop(
                sequence=seq,
                visit_id=v.visit_id,
                entrance_id=v.entrance_id,
                order_ids=v.order_ids,
                lat=v.lat,
                lon=v.lon,
                arrival_s=arrival,
                wait_s=wait,
                service_start_s=svc_start,
                service_end_s=svc_end,
                travel_from_prev_m=leg_dist,
                travel_from_prev_s=leg_dur,
                load_after_g=rem_load,
                visit_weight_g=v.total_weight_g,
                earliest_start_s=v.earliest_start_s,
                latest_start_s=v.latest_start_s,
                effective_window_end_s=v.effective_window_end_s,
                entry_time_saved_s=v.entry_time_saved_s,
                incoming_from_loc=cur_loc,
            )
        )
        total_dist += leg_dist
        total_travel += leg_dur
        total_wait += wait
        total_svc += v.service_duration_s
        cur_time = svc_end
        cur_loc = v.entrance_id

    if not stops_out:
        return (
            RiderRoute(
                rider_id=rider_id,
                stops=[],
                departure_s=departure_s,
                return_arrival_s=departure_s,
                return_distance_m=0,
                return_duration_s=0,
                total_distance_m=0,
                total_travel_s=0,
                total_wait_s=0,
                total_service_s=0,
                total_paid_s=0,
                peak_load_g=peak_load_g,
                is_feasible=(len(violations) == 0),
                violations=violations,
            ),
            transfer_cost,
        )

    ret_loc = cur_loc
    ret_dist = matrix.dist(ret_loc, settings.depot_id)
    ret_dur = matrix.dur(ret_loc, settings.depot_id)
    if ret_dist >= UNREACHABLE_SENTINEL or ret_dur >= UNREACHABLE_SENTINEL:
        violations.append(f"Blocked depot return {ret_loc} -> {settings.depot_id}.")
        ret_dist = min(ret_dist, 50000)
        ret_dur = min(ret_dur, 7200)

    ret_arrival = max(cur_time, stops_out[-1].service_end_s) + ret_dur
    if ret_arrival > settings.shift_end_s:
        violations.append(
            f"Depot return {seconds_to_ist(ret_arrival)} exceeds shift end {seconds_to_ist(settings.shift_end_s)}."
        )

    total_dist += ret_dist
    total_travel += ret_dur
    total_paid = total_travel + total_wait + total_svc

    return (
        RiderRoute(
            rider_id=rider_id,
            stops=stops_out,
            departure_s=departure_s,
            return_arrival_s=ret_arrival,
            return_distance_m=ret_dist,
            return_duration_s=ret_dur,
            total_distance_m=total_dist,
            total_travel_s=total_travel,
            total_wait_s=total_wait,
            total_service_s=total_svc,
            total_paid_s=total_paid,
            peak_load_g=peak_load_g,
            is_feasible=(len(violations) == 0),
            violations=violations,
        ),
        transfer_cost,
    )


def _rider_anchor_for_rolling_horizon(
    route: RiderRoute,
    locked_stops: list[RouteStop],
    rs: Any,
    t_now: int,
    settings: ScenarioSettings,
) -> tuple[str, int, int, int, int, int, int]:
    """Compute (anchor_node_id, anchor_time_s, departure_s, incurred_dist, incurred_wait, incurred_svc, incurred_travel)."""
    if not route.stops or t_now < route.departure_s:
        # Rider has not departed depot yet (still at hub): can depart as early as max(shift_start, t_now)
        return settings.depot_id, max(settings.shift_start_s, t_now), max(settings.shift_start_s, t_now), 0, 0, 0, 0

    if t_now >= route.return_arrival_s:
        # A finished trip's return is already paid. Idle time at the hub is
        # not active-route labour and must not be replayed as travel.
        return (settings.depot_id, t_now, route.departure_s, route.total_distance_m,
                route.total_wait_s, route.total_service_s, route.total_travel_s)

    if not locked_stops:
        # Departed hub, currently en_route toward old Stop 1 -> start dynamically from current pose!
        anchor_id = f"CUR_{route.rider_id}"
        elapsed = max(0, t_now - route.departure_s)
        return anchor_id, t_now, route.departure_s, int(rs.incurred_distance_m), 0, 0, elapsed

    last_locked = locked_stops[-1]
    inc_dist = sum(st.travel_from_prev_m for st in locked_stops)
    inc_wait = sum(st.wait_s for st in locked_stops)
    inc_svc = sum(st.service_end_s - st.service_start_s for st in locked_stops)
    inc_travel = sum(st.travel_from_prev_s for st in locked_stops)

    if t_now <= last_locked.service_end_s:
        # Currently waiting/servicing at last_locked
        return (
            last_locked.entrance_id,
            last_locked.service_end_s,
            route.departure_s,
            inc_dist,
            inc_wait,
            inc_svc,
            inc_travel,
        )

    # Rider is currently driving beyond last_locked (either to old next stop or returning to hub)
    anchor_id = f"CUR_{route.rider_id}"
    extra_d = max(0, int(rs.incurred_distance_m) - inc_dist)
    extra_t = max(0, t_now - last_locked.service_end_s)
    return (
        anchor_id,
        t_now,
        route.departure_s,
        inc_dist + extra_d,
        inc_wait,
        inc_svc,
        inc_travel + extra_t,
    )


def _score_plan_risks(
    plan: PlanResult,
    order_map: dict[str, Order],
    rb: RiskModelBundle,
    precomputed: dict[str, dict[Any, tuple[float, tuple[str, ...]]]] | None = None,
) -> dict[str, Any]:
    slot_cache = precomputed if precomputed is not None else rb.precompute_slot_scores(list(order_map.values()))
    risks = {}
    for r in plan.routes:
        for st in r.stops:
            eta_slot = slot_for_time(st.service_start_s)
            for oid in st.order_ids:
                if oid not in order_map:
                    continue
                if oid in slot_cache:
                    slots_dict = slot_cache[oid]
                    prob, factors = slots_dict[eta_slot]
                    risks[oid] = ParcelRisk(
                        order_id=oid,
                        slot=eta_slot,
                        failure_prob=prob,
                        model_version=rb.model_version,
                        top_factors=factors,
                        slot_probs={k: float(v[0]) for k, v in slots_dict.items()},
                    )
                else:
                    risks[oid] = rb.score_order_at_eta(order_map[oid], st.service_start_s)
    plan.parcel_risks = risks
    return risks


def _scenario_cost_summary(
    plan: PlanResult,
    settings: ScenarioSettings,
    order_states: dict[str, Any],
    cancelled_ids: set[str],
    incurred_retry_rs: float,
    contact_rs: float,
    transfer_cost_rs: float,
    penalty_unassigned_rs: float = 0.0,
    retry_order_ids: frozenset[str] = frozenset(),
) -> dict[str, Any]:
    """Compute exact cost components for Scenario A/B/C without double counting."""
    dist_km = sum(r.total_distance_m for r in plan.routes) / 1000.0
    paid_min = sum(r.total_paid_s for r in plan.routes) / 60.0
    travel_rs = dist_km * settings.travel_rate_per_km
    labour_rs = compute_labour_cost_rs(paid_min, settings)

    pending_exp_fails = 0.0
    delayed_count = 0
    unresolved_ids = {u.order_id for u in plan.unassigned}
    seen: set[str] = set()
    for r in plan.routes:
        for st in r.stops:
            for oid in st.order_ids:
                if oid in cancelled_ids or oid in unresolved_ids or oid in seen:
                    continue
                ost = order_states.get(oid)
                if ost and ost.status == "pending" and not respects_rescheduled_window(ost, st):
                    continue
                if ost and ost.retry_not_before_s is not None and st.service_start_s < ost.retry_not_before_s:
                    continue
                seen.add(oid)
                if ost and (ost.status == "delivered" or (ost.status == "failed" and oid not in retry_order_ids)):
                    if ost.completed_at_s is not None and ost.completed_at_s > ost.promised_end_s:
                        delayed_count += 1
                    continue
                pr = plan.parcel_risks.get(oid)
                p = pr.failure_prob if pr else (ost.failure_prob if ost else 0.0)
                # Penalize late arrival beyond effective customer window
                if st.service_end_s > st.effective_window_end_s:
                    p = max(p, 0.85)
                    delayed_count += 1
                pending_exp_fails += p

    pending_retry_rs = pending_exp_fails * settings.retry_cost_rs
    retry_rs = incurred_retry_rs + pending_retry_rs + penalty_unassigned_rs
    immediate_cost_rs = travel_rs + labour_rs + incurred_retry_rs + contact_rs + transfer_cost_rs
    projected_retry_rs = pending_retry_rs + penalty_unassigned_rs
    total_rs = immediate_cost_rs + projected_retry_rs
    assigned_active = len({
        oid
        for r in plan.routes
        for st in r.stops
        for oid in st.order_ids
        if oid not in cancelled_ids and oid not in unresolved_ids and (oid not in order_states or order_states[oid].retry_not_before_s is None
            or st.service_start_s >= order_states[oid].retry_not_before_s)
        and (oid not in order_states or order_states[oid].status != "pending" or respects_rescheduled_window(order_states[oid], st))
    })
    return {
        "distance_km": round(dist_km, 2),
        "rider_min": round(paid_min, 1),
        "travel_rs": round(travel_rs, 2),
        "labour_rs": round(labour_rs, 2),
        "expected_failures": round(pending_exp_fails + len(plan.unassigned), 2),
        "expected_retry_rs": round(retry_rs, 2),
        "incurred_retry_rs": round(incurred_retry_rs, 2),
        "immediate_cost_rs": round(immediate_cost_rs, 2),
        "projected_retry_rs": round(projected_retry_rs, 2),
        "pending_risk_retry_rs": round(pending_retry_rs, 2),
        "unresolved_penalty_rs": round(penalty_unassigned_rs, 2),
        "transfer_cost_rs": round(transfer_cost_rs, 2),
        "contact_cost_rs": round(contact_rs, 2),
        "total_cost_rs": round(total_rs, 2),
        "delayed_deliveries": delayed_count,
        "unassigned_orders": len(plan.unassigned),
        "assigned_orders": assigned_active,
        "cost_per_order_rs": round(total_rs / max(1, assigned_active), 2),
    }


def _complete_unassigned_records(
    state: SimulationState, routes: list[RiderRoute], existing: list[UnassignedRecord],
    retry_order: Order | None = None,
) -> list[UnassignedRecord]:
    outstanding = {oid for oid, ost in state.order_states.items()
                   if ost.status in ("pending", "unassigned")}
    if retry_order is not None:
        outstanding.add(retry_order.order_id)
    covered = {oid for r in routes if state.rider_states[r.rider_id].available
               for st in r.stops for oid in st.order_ids
               if oid in outstanding and respects_rescheduled_window(state.order_states[oid], st)
               and (state.order_states[oid].retry_not_before_s is None
                    or st.service_start_s >= state.order_states[oid].retry_not_before_s)}
    records = {u.order_id: u for u in existing if u.order_id in outstanding - covered}
    for o in state.orders:
        if o.order_id in outstanding - covered and o.order_id not in records:
            records[o.order_id] = UnassignedRecord(
                o.order_id, o.entrance_id, "no_scheduled_delivery",
                "Outstanding parcel has no valid delivery visit in this scenario.")
    return list(records.values())


def capture_pre_disruption_cost(state: SimulationState) -> dict[str, Any]:
    """Freeze the true pre-event cost, including earlier failures and unresolved work."""
    plan = copy.deepcopy(state.active_plan)
    unresolved = unresolved_live_order_ids(state)
    plan.unassigned = [UnassignedRecord(o.order_id, o.entrance_id,
                       "no_scheduled_delivery", "No valid current delivery visit.")
                       for o in state.orders if o.order_id in unresolved]
    for r in plan.routes:
        rs = state.rider_states[r.rider_id]
        if not rs.available:
            r.total_distance_m = rs.incurred_distance_m
            r.total_paid_s = rs.incurred_paid_s
        else:
            r.total_distance_m = max(r.total_distance_m, rs.incurred_distance_m)
            r.total_paid_s = max(r.total_paid_s, rs.incurred_paid_s)
    # Use the live probability (the active plan may predate a customer update).
    plan.parcel_risks = {}
    return _scenario_cost_summary(
        plan, state.settings, state.order_states,
        cancelled_ids={oid for oid, ost in state.order_states.items() if ost.status == "cancelled"},
        incurred_retry_rs=state.incurred_retry_rs, contact_rs=state.incurred_contact_rs,
        transfer_cost_rs=sum(rs.transfer_cost_rs for rs in state.rider_states.values()),
        penalty_unassigned_rs=len(unresolved) * state.settings.retry_cost_rs,
    )


def compute_service_recovery_metrics(
    sum_b: dict[str, Any],
    sum_c: dict[str, Any],
    original_outstanding_orders: int,
    unresolved_future_cost_rs: float,
) -> dict[str, Any]:
    """Compute service recovery metrics separating immediate operational recovery cost from future retry exposure."""
    unassigned_b = int(sum_b.get("unassigned_orders", 0))
    unassigned_c = int(sum_c.get("unassigned_orders", 0))
    rescued = max(0, unassigned_b - unassigned_c)
    recovery_pct = round(100.0 * rescued / unassigned_b, 1) if unassigned_b > 0 else 100.0

    imm_b = float(sum_b.get("immediate_cost_rs", sum_b["total_cost_rs"]))
    imm_c = float(sum_c.get("immediate_cost_rs", sum_c["total_cost_rs"]))
    addl_recovery_spend = round(imm_c - imm_b, 2)
    cost_per_rescued = round(addl_recovery_spend / rescued, 2) if rescued > 0 else None

    fut_b = round(float(sum_b.get("pending_risk_retry_rs", 0.0)) + round(unassigned_b * unresolved_future_cost_rs, 2), 2)
    fut_c = round(float(sum_c.get("pending_risk_retry_rs", 0.0)) + round(unassigned_c * unresolved_future_cost_rs, 2), 2)
    addl_handover = round(float(sum_c.get("transfer_cost_rs", 0.0)) - float(sum_b.get("transfer_cost_rs", 0.0)), 2)

    lower_cov_b = int(sum_b.get("assigned_orders", 0)) < int(sum_c.get("assigned_orders", 0))
    return {
        "original_outstanding_orders": original_outstanding_orders,
        "unassigned_before_recovery": unassigned_b,
        "rescued_orders": rescued,
        "remaining_unassigned_orders": unassigned_c,
        "recovery_pct": recovery_pct,
        "unresolved_future_cost_rs": round(unresolved_future_cost_rs, 2),
        "immediate_cost_b_rs": round(imm_b, 2),
        "immediate_cost_c_rs": round(imm_c, 2),
        "additional_recovery_expenditure_rs": addl_recovery_spend,
        "additional_cost_per_rescued_parcel_rs": cost_per_rescued,
        "estimated_future_retry_expenditure_b_rs": fut_b,
        "estimated_future_retry_expenditure_c_rs": fut_c,
        "projected_total_with_future_b_rs": round(imm_b + fut_b, 2),
        "projected_total_with_future_c_rs": round(imm_c + fut_c, 2),
        "additional_handover_expenditure_rs": addl_handover,
        "lower_coverage_plan_suppressed": lower_cov_b,
        "policy_note": (
            "Scenario B has lower delivery coverage (abandoned parcels); immediate recovery spend is separated from "
            "future retry expenditure so abandoning deliveries never appears financially superior."
            if lower_cov_b
            else "Immediate operational cost and future retry exposure tracked separately."
        ),
    }


def _recovery_reason(sum_b: dict[str, Any], sum_c: dict[str, Any], net: float) -> str:
    rescued = sum_b["unassigned_orders"] - sum_c["unassigned_orders"]
    cost = (f"estimated cost reduction of INR {net:.2f}" if net >= 0
            else f"estimated additional cost of INR {-net:.2f}")
    if rescued > 0:
        return f"Recovery schedules {rescued} more parcel(s), with {cost} versus fallback."
    if rescued < 0:
        return f"Recovery schedules {-rescued} fewer parcel(s); {cost} is not comparable savings."
    return f"Same unassigned parcel count; {cost} versus fallback."


def recalculate_proposal_service_recovery(
    proposal: dict[str, Any],
    unresolved_future_cost_rs: float,
) -> dict[str, Any]:
    """Recalculate service recovery & scenario projected totals for an adjustable unresolved parcel cost."""
    if not math.isfinite(unresolved_future_cost_rs) or unresolved_future_cost_rs < 0:
        raise ValueError("Unresolved future cost must be finite and non-negative.")
    sum_a = dict(proposal["scenario_a"])
    sum_b = dict(proposal["scenario_b"])
    sum_c = dict(proposal["scenario_c"])
    orig_out = int(proposal.get("service_recovery", {}).get("original_outstanding_orders", sum_c.get("assigned_orders", 0)))

    # Reprice all three scenarios using the same hypothetical assumption;
    # pre-event incurred costs and parcel counts remain frozen.
    for key, scenario in (("scenario_a", sum_a), ("scenario_b", sum_b), ("scenario_c", sum_c)):
        old = proposal[key]
        incurred = old.get("incurred_retry_rs", old["expected_retry_rs"] - old["projected_retry_rs"])
        penalty = scenario["unassigned_orders"] * unresolved_future_cost_rs
        if not math.isfinite(penalty):
            raise ValueError("Unresolved future cost is too large.")
        scenario["unresolved_penalty_rs"] = round(penalty, 2)
        scenario["projected_retry_rs"] = round(scenario["pending_risk_retry_rs"] + scenario["unresolved_penalty_rs"], 2)
        scenario["expected_retry_rs"] = round(incurred + scenario["projected_retry_rs"], 2)
        scenario["total_cost_rs"] = round(scenario["immediate_cost_rs"] + scenario["projected_retry_rs"], 2)
        scenario["cost_per_order_rs"] = round(scenario["total_cost_rs"] / max(1, scenario["assigned_orders"]), 2)

    sr = compute_service_recovery_metrics(sum_b, sum_c, orig_out, unresolved_future_cost_rs)

    ca = dict(proposal["cost_analysis"])
    ca["disruption_impact_rs"] = round(sum_b["total_cost_rs"] - sum_a["total_cost_rs"], 2)
    ca["estimated_loss_avoided_rs"] = round(sum_b["total_cost_rs"] - sum_c["total_cost_rs"], 2)
    ca["residual_disruption_cost_rs"] = round(sum_c["total_cost_rs"] - sum_a["total_cost_rs"], 2)

    updated = dict(proposal)
    updated["scenario_a"] = sum_a
    updated["scenario_b"] = sum_b
    updated["scenario_c"] = sum_c
    updated["cost_analysis"] = ca
    updated["service_recovery"] = sr
    explanation = dict(proposal.get("explanation", {}))
    if explanation:
        explanation["net_expected_benefit_rs"] = ca["estimated_loss_avoided_rs"]
        explanation["expected_retry_cost_avoided_rs"] = round(sum_b["expected_retry_rs"] - sum_c["expected_retry_rs"], 2)
        explanation["additional_operating_cost_rs"] = round(sum_c["immediate_cost_rs"] - sum_a["immediate_cost_rs"], 2)
        explanation["recommended"] = (sum_c["unassigned_orders"] < sum_b["unassigned_orders"]
            or (sum_c["unassigned_orders"] == sum_b["unassigned_orders"]
                and not ca.get("coverage_differs", False) and ca["estimated_loss_avoided_rs"] >= -0.01))
        explanation["reason"] = _recovery_reason(sum_b, sum_c, ca["estimated_loss_avoided_rs"])
        updated["explanation"] = explanation
    return updated


def evaluate_disruption_and_propose(
    state: SimulationState,
    rb: RiskModelBundle,
    trigger_event: str,
    affected_target: str,
    new_order: Order | None = None,
    urgent_only: bool = False,
    retry_order: Order | None = None,
    pre_disruption_cost: dict[str, Any] | None = None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Build Scenario B (unoptimised disruption + fallback) & Scenario C (rolling-horizon optimised plan).

    Returns (proposal_dict, decision_explanation_dict).
    """
    t0 = time.perf_counter()
    t_now = state.sim_time_s
    settings = state.settings
    order_map = {o.order_id: o for o in state.orders}
    hub_orders = {oid: order_map[oid] for oid, ost in state.order_states.items()
                  if oid in order_map and ost.status == "unassigned" and ost.awaiting_hub_pickup}
    if new_order is not None:
        hub_orders.setdefault(new_order.order_id, new_order)
    hub_riders = {rid for rid in state.rider_states if rider_can_load_at_hub(state, rid)}
    for oid, ost in state.order_states.items():
        if oid in order_map and ost.retry_not_before_s is not None:
            order_map[oid] = replace(order_map[oid], window_start_s=max(order_map[oid].window_start_s, ost.retry_not_before_s))
    cancelled_ids = {oid for oid, ost in state.order_states.items() if ost.status == "cancelled"}
    precomputed_risks = rb.precompute_slot_scores(list(order_map.values()))

    # Capture Scenario A (pre-disruption baseline at current scenario settings)
    plan_a = copy.deepcopy(state.pre_disruption_plan)
    prev_transfer_rs = sum(rs.transfer_cost_rs for rs in state.rider_states.values())
    sum_a = pre_disruption_cost if pre_disruption_cost is not None else capture_pre_disruption_cost(state)

    # Augment effective matrix with all rider CUR_* pose nodes & handover nodes & new urgent order
    virtual_nodes: list[tuple[str, float, float]] = []
    for rid, rs in state.rider_states.items():
        virtual_nodes.append((f"CUR_{rid}", rs.lat, rs.lon))
        if not rs.available and rs.breakdown_lat is not None and rs.breakdown_lon is not None:
            virtual_nodes.append((f"HANDOVER_{rid}", rs.breakdown_lat, rs.breakdown_lon))
    for order in hub_orders.values():
        virtual_nodes.append((order.entrance_id, order.lat, order.lon))

    aug_matrix = _extend_matrix_with_virtual_nodes(
        state.effective_matrix, virtual_nodes, settings,
        traffic_multipliers=state.traffic_multipliers,
    )

    # ------------------------------------------------------------------
    # SCENARIO B: Disrupted plan WITHOUT corrective optimisation + fallback policy
    # ------------------------------------------------------------------
    b_routes: list[RiderRoute] = []
    b_unassigned: list[UnassignedRecord] = []

    for route in state.active_plan.routes:
        rs = state.rider_states[route.rider_id]
        locked_stops, open_oids = (
            _split_locked_and_open_stops(route, t_now, state.order_states)
            if rs.available else _offline_rider_stops_and_parcels(state, route, order_map)
        )

        if not rs.available:
            # Fallback policy for unavailable/broken-down rider: uncompleted parcels are stranded -> full retry charge
            for oid in open_oids:
                o = order_map[oid]
                b_unassigned.append(
                    UnassignedRecord(
                        order_id=oid,
                        entrance_id=o.entrance_id,
                        reason_code="rider_breakdown_unoptimised",
                        detail=f"Rider {route.rider_id} unavailable; unoptimised fallback drops pending delivery.",
                    )
                )
            # Keep only locked stops in Scenario B route record
            b_routes.append(
                RiderRoute(
                    rider_id=route.rider_id,
                    stops=locked_stops,
                    departure_s=route.departure_s,
                    return_arrival_s=rs.breakdown_at_s or t_now,
                    return_distance_m=0,
                    return_duration_s=0,
                    total_distance_m=rs.incurred_distance_m,
                    total_travel_s=rs.incurred_paid_s,
                    total_wait_s=0,
                    total_service_s=sum(st.service_end_s - st.service_start_s for st in locked_stops),
                    total_paid_s=rs.incurred_paid_s,
                    peak_load_g=sum(order_map[oid].weight_g for oid in physical_parcel_ids(state, route.rider_id) if oid in order_map),
                    is_feasible=False,
                    violations=[f"Rider {route.rider_id} broken down at {seconds_to_ist(rs.breakdown_at_s or t_now)}."],
                )
            )
            continue

        # Replay existing remaining stops unchanged against effective_matrix & new customer windows
        open_visits: list[VisitGroup] = []
        for st in route.stops:
            if st in locked_stops:
                continue
            rem_oids = tuple(oid for oid in st.order_ids if oid in order_map and oid in open_oids and oid not in cancelled_ids and state.order_states[oid].status == "pending")
            if not rem_oids:
                continue
            rem_orders = [order_map[oid] for oid in rem_oids]
            svc_s = (settings.entry_service_min + settings.per_parcel_service_min * len(rem_orders)) * 60
            open_visits.append(
                VisitGroup(
                    visit_id=st.visit_id,
                    entrance_id=st.entrance_id,
                    lat=st.lat,
                    lon=st.lon,
                    order_ids=rem_oids,
                    total_weight_g=sum(o.weight_g for o in rem_orders),
                    service_duration_s=svc_s,
                    earliest_start_s=max(o.effective_start_s for o in rem_orders),
                    latest_start_s=min(o.effective_end_s for o in rem_orders) - svc_s,
                    effective_window_end_s=min(o.effective_end_s for o in rem_orders),
                    entry_time_saved_s=max(0, (len(rem_orders) - 1) * settings.entry_service_min * 60),
                )
            )

        anchor_loc, anchor_t, dep_s, inc_d, inc_w, inc_s, inc_tr = _rider_anchor_for_rolling_horizon(
            route, locked_stops, rs, t_now, settings
        )
        ballast_w, locked_w = _reserved_load_for_replan(
            state, route.rider_id, locked_stops, open_visits, order_map
        )
        rep_r, _ = _replay_suffix_for_rider(
            route.rider_id,
            locked_stops,
            open_visits,
            anchor_loc,
            anchor_t,
            inc_d,
            inc_w,
            inc_s,
            inc_tr,
            dep_s,
            ballast_w,
            locked_w,
            aug_matrix,
            settings,
        )
        b_routes.append(rep_r)

    for order in hub_orders.values():
        b_unassigned.append(
            UnassignedRecord(
                order_id=order.order_id,
                entrance_id=order.entrance_id,
                reason_code="urgent_order_unassigned_static",
                detail="Urgent order cannot be served without dynamic insertion.",
            )
        )

    if retry_order is not None:
        b_unassigned.append(UnassignedRecord(retry_order.order_id, retry_order.entrance_id,
            "retry_requires_replan", "Failed handover requires a newly scheduled retry visit."))

    for oid, ost in state.order_states.items():
        if ost.status != "pending" or ost.rescheduled_start_s is None or any(u.order_id == oid for u in b_unassigned):
            continue
        if not any(oid in st.order_ids and respects_rescheduled_window(ost, st)
                   for route in b_routes if state.rider_states[route.rider_id].available for st in route.stops):
            b_unassigned.append(UnassignedRecord(oid, order_map[oid].entrance_id,
                "availability_requires_replan", "Updated customer availability requires a feasible new visit."))

    b_unassigned = _complete_unassigned_records(state, b_routes, b_unassigned, retry_order)
    b_penalty_retry_rs = len(b_unassigned) * settings.retry_cost_rs

    plan_b = PlanResult(
        plan_name="Scenario B (Unoptimised Disruption)",
        label="Disrupted Static Plan",
        routes=b_routes,
        visits=list(state.active_plan.visits),
        unassigned=b_unassigned,
        is_complete=(len(b_unassigned) == 0),
        is_feasible=all(r.is_feasible for r in b_routes),
        status_note=f"Unoptimised disruption impact: {len(b_unassigned)} unassigned, {sum(1 for r in b_routes if not r.is_feasible)} infeasible route(s).",
        runtime_ms=0.0,
    )
    _score_plan_risks(plan_b, order_map, rb, precomputed_risks)
    sum_b = _scenario_cost_summary(
        plan_b,
        settings,
        state.order_states,
        cancelled_ids=cancelled_ids,
        incurred_retry_rs=state.incurred_retry_rs,
        contact_rs=state.incurred_contact_rs,
        transfer_cost_rs=prev_transfer_rs,
        penalty_unassigned_rs=b_penalty_retry_rs,
    )

    # ------------------------------------------------------------------
    # SCENARIO C: Rolling-Horizon Dynamically Optimised Plan
    # ------------------------------------------------------------------
    # Identify open orders + physical handover locations if originating from a broken-down or already-departed rider
    locked_by_rider: dict[str, list[RouteStop]] = {}
    anchor_by_rider: dict[str, tuple[str, int, int, int, int, int, int]] = {}
    pool_orders: list[Order] = []
    origin_rider_of: dict[str, str | None] = {}
    handover_req: dict[str, tuple[str, float, float]] = {}

    for route in state.active_plan.routes:
        rs = state.rider_states[route.rider_id]
        locked_stops, open_oids = (
            _split_locked_and_open_stops(route, t_now, state.order_states)
            if rs.available else _offline_rider_stops_and_parcels(state, route, order_map)
        )
        locked_by_rider[route.rider_id] = locked_stops
        anchor_by_rider[route.rider_id] = _rider_anchor_for_rolling_horizon(
            route, locked_stops, rs, t_now, settings
        )

        for oid in open_oids:
            if oid not in order_map:
                continue
            o = order_map[oid]
            pool_orders.append(o)
            origin_rider_of[oid] = route.rider_id
            if not rs.available:
                h_lat = rs.breakdown_lat if rs.breakdown_lat is not None else rs.lat
                h_lon = rs.breakdown_lon if rs.breakdown_lon is not None else rs.lon
                handover_req[oid] = (f"HANDOVER_{route.rider_id}", h_lat, h_lon)
            elif t_now >= route.departure_s:
                # Active rider already out on road: cross-rider transfer requires physical handover
                pass

    for order in hub_orders.values():
        pool_orders.append(order)
        origin_rider_of[order.order_id] = None

    if retry_order is not None:
        pool_orders.append(retry_order)
        origin_rider_of[retry_order.order_id] = state.order_states[retry_order.order_id].assigned_rider

    # Build consolidated compatible visits over open orders, splitting groups if needed
    pool_map = {o.order_id: o for o in pool_orders}
    consolidated_visits, rejected_merges = build_compatible_visits(pool_orders, settings)

    # Keep track of each active rider's suffix VisitGroups
    active_rids = [r.rider_id for r in state.active_plan.routes if state.rider_states[r.rider_id].available]
    suffix_by_rider: dict[str, list[VisitGroup]] = {rid: [] for rid in active_rids}
    c_unassigned: list[UnassignedRecord] = []

    def _reserved_for(rid: str, visits: list[VisitGroup]) -> tuple[int, int]:
        outgoing = {oid for other, assigned in suffix_by_rider.items() if other != rid
                    for visit in assigned for oid in visit.order_ids}
        return _reserved_load_for_replan(state, rid, locked_by_rider[rid], visits, order_map, outgoing)

    def _effective_handovers_for(rid: str, visits_for_r: list[VisitGroup]) -> dict[str, tuple[str, float, float]]:
        req: dict[str, tuple[str, float, float]] = {}
        for v in visits_for_r:
            for oid in v.order_ids:
                if oid in handover_req:
                    req[oid] = handover_req[oid]
                else:
                    orig = origin_rider_of.get(oid)
                    if orig and orig != rid:
                        orig_rs = state.rider_states.get(orig)
                        orig_r = next((rt for rt in state.active_plan.routes if rt.rider_id == orig), None)
                        if orig_rs and orig_r and orig_r.stops and t_now >= orig_r.departure_s:
                            # Cross-rider handoff mid-shift uses current pose of originating rider
                            nid = f"CUR_{orig}"
                            if nid in aug_matrix.coords:
                                req[oid] = (nid, orig_rs.lat, orig_rs.lon)
        return req

    def _insert_visit_best_feasible(v: VisitGroup, preferred_rid: str | None = None) -> tuple[bool, str | None, float]:
        best_choice: tuple[float, str, list[VisitGroup]] | None = None
        cand_rids = sorted(active_rids, key=lambda x: (0 if x == preferred_rid else 1, x))
        for rid in cand_rids:
            if any(oid in hub_orders for oid in v.order_ids) and rid not in hub_riders:
                continue
            # A failed parcel is still physically carried by its original rider.
            if retry_order is not None and retry_order.order_id in v.order_ids and rid != origin_rider_of[retry_order.order_id]:
                continue
            anchor_loc, anchor_t, dep_s, inc_d, inc_w, inc_s, inc_tr = anchor_by_rider[rid]
            cur_list = suffix_by_rider[rid]
            cur_route, cur_tc = _replay_suffix_for_rider(
                rid,
                locked_by_rider[rid],
                cur_list,
                anchor_loc,
                anchor_t,
                inc_d,
                inc_w,
                inc_s,
                inc_tr,
                dep_s,
                *_reserved_for(rid, cur_list),
                aug_matrix,
                settings,
                _effective_handovers_for(rid, cur_list),
            )
            base_c = (cur_route.total_distance_m / 1000.0) * settings.travel_rate_per_km + compute_labour_cost_rs(
                cur_route.total_paid_s / 60.0, settings
            ) + cur_tc

            for pos in range(len(cur_list) + 1):
                cand_list = cur_list[:pos] + [v] + cur_list[pos:]
                cand_route, cand_tc = _replay_suffix_for_rider(
                    rid,
                    locked_by_rider[rid],
                    cand_list,
                    anchor_loc,
                    anchor_t,
                    inc_d,
                    inc_w,
                    inc_s,
                    inc_tr,
                    dep_s,
                    *_reserved_for(rid, cand_list),
                    aug_matrix,
                    settings,
                    _effective_handovers_for(rid, cand_list),
                )
                if not cand_route.is_feasible:
                    continue
                new_c = (cand_route.total_distance_m / 1000.0) * settings.travel_rate_per_km + compute_labour_cost_rs(
                    cand_route.total_paid_s / 60.0, settings
                ) + cand_tc
                # Include expected retry cost for the inserted parcels at their simulated ETA
                st_new = next((s for s in cand_route.stops if s.visit_id == v.visit_id), None)
                exp_r_rs = 0.0
                if st_new and rb.available:
                    eta_sl = slot_for_time(st_new.service_start_s)
                    for oid in v.order_ids:
                        if oid in precomputed_risks:
                            p_val = precomputed_risks[oid][eta_sl][0]
                            exp_r_rs += p_val * settings.retry_cost_rs
                        elif oid in pool_map:
                            p_val, _ = rb.score_order_slot(pool_map[oid], eta_sl)
                            exp_r_rs += p_val * settings.retry_cost_rs
                delta = (new_c - base_c) + exp_r_rs
                if best_choice is None or delta < best_choice[0]:
                    best_choice = (delta, rid, cand_list)

        if best_choice is None:
            return False, None, 0.0
        _, win_rid, win_list = best_choice
        suffix_by_rider[win_rid] = win_list
        return True, win_rid, best_choice[0]

    # Order insertion: keep high-urgency / tightest deadline visits first (or original rider preference)
    sorted_visits = sorted(
        consolidated_visits,
        key=lambda vg: (vg.latest_start_s - vg.earliest_start_s, vg.effective_window_end_s, vg.visit_id),
    )
    for vg in sorted_visits:
        # Check single originating rider if all parcels share same active rider
        orig_riders = {origin_rider_of.get(oid) for oid in vg.order_ids}
        pref = next(iter(orig_riders)) if len(orig_riders) == 1 else None
        ok, _, _ = _insert_visit_best_feasible(vg, preferred_rid=pref)
        if not ok:
            if len(vg.order_ids) > 1:
                # Parcel-level split fallback!
                sub_orders = [pool_map[oid] for oid in vg.order_ids]
                for sub_vg in make_singleton_visits(sub_orders, settings):
                    ok_sub, _, _ = _insert_visit_best_feasible(sub_vg, preferred_rid=origin_rider_of.get(sub_vg.order_ids[0]))
                    if not ok_sub:
                        oid = sub_vg.order_ids[0]
                        c_unassigned.append(
                            UnassignedRecord(
                                order_id=oid,
                                entrance_id=sub_vg.entrance_id,
                                reason_code="no_feasible_insertion",
                                detail=(
                                    f"No active rider has sufficient capacity/shift margin before "
                                    f"{seconds_to_ist(sub_vg.effective_window_end_s)} local time."
                                ),
                            )
                        )
            else:
                oid = vg.order_ids[0]
                c_unassigned.append(
                    UnassignedRecord(
                        order_id=oid,
                        entrance_id=vg.entrance_id,
                        reason_code="no_feasible_insertion",
                        detail=(
                            f"No active rider has sufficient capacity/shift margin before "
                            f"{seconds_to_ist(vg.effective_window_end_s)} local time."
                        ),
                    )
                )

    # Assemble Scenario C routes + compute transfer fees
    if not hub_riders:
        c_unassigned = [replace(u, reason_code="urgent_awaiting_hub_pickup",
            detail="Urgent parcel remains at the hub; no available rider is there to load it.")
            if u.order_id in hub_orders else u for u in c_unassigned]
    c_routes: list[RiderRoute] = []
    c_transfer_total = prev_transfer_rs
    c_new_transfers: dict[str, float] = {}
    c_visits_all: list[VisitGroup] = []

    for route in state.active_plan.routes:
        rid = route.rider_id
        rs = state.rider_states[rid]
        if not rs.available:
            c_routes.append(copy.deepcopy(plan_b.routes[state.active_plan.routes.index(route)]))
            c_routes[-1].violations = [f"Rider {rid} offline (parcels reassigned where feasible)."]
            continue
        anchor_loc, anchor_t, dep_s, inc_d, inc_w, inc_s, inc_tr = anchor_by_rider[rid]
        r_c, tc_c = _replay_suffix_for_rider(
            rid,
            locked_by_rider[rid],
            suffix_by_rider[rid],
            anchor_loc,
            anchor_t,
            inc_d,
            inc_w,
            inc_s,
            inc_tr,
            dep_s,
            *_reserved_for(rid, suffix_by_rider[rid]),
            aug_matrix,
            settings,
            _effective_handovers_for(rid, suffix_by_rider[rid]),
        )
        c_routes.append(r_c)
        c_new_transfers[rid] = tc_c
        c_transfer_total += tc_c
        c_visits_all.extend(suffix_by_rider[rid])

    c_unassigned = _complete_unassigned_records(state, c_routes, c_unassigned, retry_order)

    plan_c = PlanResult(
        plan_name="Scenario C (Dynamically Optimised)",
        label="Rolling-Horizon Reoptimised Plan",
        routes=c_routes,
        visits=c_visits_all,
        unassigned=c_unassigned,
        is_complete=(len(c_unassigned) == 0),
        is_feasible=all(r.is_feasible for r in c_routes if state.rider_states[r.rider_id].available),
        status_note=(
            f"Reoptimised remaining stops: {len(c_unassigned)} unassigned, "
            f"transfer cost ₹{round(c_transfer_total, 2):.2f}."
        ),
        runtime_ms=round((time.perf_counter() - t0) * 1000.0, 2),
        rejected_merges=rejected_merges,
    )
    _score_plan_risks(plan_c, order_map, rb, precomputed_risks)
    c_penalty_retry_rs = len(c_unassigned) * settings.retry_cost_rs
    sum_c = _scenario_cost_summary(
        plan_c,
        settings,
        state.order_states,
        cancelled_ids=cancelled_ids,
        incurred_retry_rs=state.incurred_retry_rs,
        contact_rs=state.incurred_contact_rs,
        transfer_cost_rs=c_transfer_total,
        penalty_unassigned_rs=c_penalty_retry_rs,
        retry_order_ids=frozenset([retry_order.order_id]) if retry_order is not None else frozenset(),
    )

    # Step 6 Cost Reconciliation Equations
    disruption_impact_rs = round(sum_b["total_cost_rs"] - sum_a["total_cost_rs"], 2)
    estimated_loss_avoided_rs = round(sum_b["total_cost_rs"] - sum_c["total_cost_rs"], 2)
    residual_disruption_cost_rs = round(sum_c["total_cost_rs"] - sum_a["total_cost_rs"], 2)

    coverage_differs = ({u.order_id for u in b_unassigned} != {u.order_id for u in c_unassigned}) or (
        sum_b["assigned_orders"] != sum_c["assigned_orders"]
    )
    service_recovery = compute_service_recovery_metrics(
        sum_b,
        sum_c,
        original_outstanding_orders=sum(ost.status in ('pending', 'unassigned') for ost in state.order_states.values()) + int(retry_order is not None),
        unresolved_future_cost_rs=settings.retry_cost_rs,
    )
    suppression_reason = ""
    if coverage_differs:
        suppression_reason = (
            f"Coverage differs: Scenario B leaves {sum_b['unassigned_orders']} unassigned vs "
            f"Scenario C {sum_c['unassigned_orders']} ({service_recovery['rescued_orders']} parcel(s) rescued, "
            f"{service_recovery['recovery_pct']}% recovery). Never rank Scenario B cheaper solely for abandoning deliveries."
        )

    operational_exception = None
    if c_unassigned:
        operational_exception = {
            "severity": "warning" if len(c_unassigned) < len(pool_orders) else "critical",
            "unassigned_count": len(c_unassigned),
            "reasons": [asdict(u) for u in c_unassigned],
            "recommended_action": (
                "Dispatch standby rider or defer unplaceable parcel(s) to next-day priority slot; "
                "no silent order dropping permitted."
            ),
        }

    # Build order-level before/after diff & Explainable Decision (Step 8)
    b_map: dict[str, tuple[str, str, float]] = {}
    for r in plan_b.routes:
        for st in r.stops:
            for oid in st.order_ids:
                if not respects_rescheduled_window(state.order_states.get(oid), st):
                    continue
                pr = plan_b.parcel_risks.get(oid)
                b_map[oid] = (r.rider_id, seconds_to_ist(st.service_start_s), pr.failure_prob if pr else 0.0)

    c_map: dict[str, tuple[str, str, float]] = {}
    for r in plan_c.routes:
        for st in r.stops:
            for oid in st.order_ids:
                if not respects_rescheduled_window(state.order_states.get(oid), st):
                    continue
                pr = plan_c.parcel_risks.get(oid)
                c_map[oid] = (r.rider_id, seconds_to_ist(st.service_start_s), pr.failure_prob if pr else 0.0)

    target_oid = affected_target if affected_target in order_map else (pool_orders[0].order_id if pool_orders else "")
    prev_info = b_map.get(target_oid, ("Unassigned", "—", 1.0))
    new_info = c_map.get(target_oid, ("Unassigned", "—", 1.0))
    a_info_eta = "—"
    a_rider = prev_info[0]
    a_fail = prev_info[2]
    for r in plan_a.routes:
        for st in r.stops:
            if target_oid in st.order_ids:
                a_rider = r.rider_id
                a_info_eta = seconds_to_ist(st.service_start_s)
                a_pr = plan_a.parcel_risks.get(target_oid)
                a_fail = a_pr.failure_prob if a_pr else a_fail

    reassigned_orders = [
        oid
        for oid, (new_r, new_eta, _) in c_map.items()
        if b_map.get(oid, (None, None, None))[0] != new_r or b_map.get(oid, (None, None, None))[1] != new_eta
    ]

    extra_dist_km = round(sum_c["distance_km"] - sum_a["distance_km"], 2)
    extra_op_cost = round(sum_c["immediate_cost_rs"] - sum_a["immediate_cost_rs"], 2)
    retry_avoided_rs = round(sum_b["expected_retry_rs"] - sum_c["expected_retry_rs"], 2)
    net_benefit_rs = estimated_loss_avoided_rs
    accept_recommended = len(c_unassigned) < len(b_unassigned) or (
        len(c_unassigned) == len(b_unassigned) and not coverage_differs and estimated_loss_avoided_rs >= -0.01
    )
    reason_text = _recovery_reason(sum_b, sum_c, estimated_loss_avoided_rs)

    explanation = {
        "decision_id": f"DEC_{uuid.uuid4().hex[:8].upper()}",
        "sim_time_ist": seconds_to_ist(t_now),
        "triggering_event": trigger_event,
        "affected_entity": affected_target,
        "previous_assignment": f"{a_rider} @ {a_info_eta}",
        "new_assignment": f"{new_info[0]} @ {new_info[1]}" if target_oid in c_map else "Operational Exception",
        "previous_eta_ist": a_info_eta,
        "updated_eta_ist": new_info[1],
        "previous_failure_prob": round(a_fail, 4),
        "updated_failure_prob": round(new_info[2], 4),
        "additional_distance_km": extra_dist_km,
        "additional_operating_cost_rs": extra_op_cost,
        "expected_retry_cost_avoided_rs": retry_avoided_rs,
        "net_expected_benefit_rs": net_benefit_rs,
        "constraints_considered": [
            f"Completed orders frozen ({sum(1 for o in state.order_states.values() if o.status == 'delivered')})",
            f"Rider capacity <= {settings.rider_capacity_g} g (incl. cancelled ballast)",
            f"Shift end <= {seconds_to_ist(settings.shift_end_s)} local time",
            "Customer effective windows & ongoing service commitments",
            "Physical parcel ownership & handover stops" if handover_req else "Existing rider parcel ownership",
        ],
        "reassigned_count": len(reassigned_orders),
        "recommended": accept_recommended,
        "reason": reason_text,
    }

    proposal_id = f"PROP_{uuid.uuid4().hex[:8].upper()}"
    proposal = {
        "proposal_id": proposal_id,
        "status": "pending",
        "retry_order_ids": [retry_order.order_id] if retry_order is not None else [],
        "created_at_ist": seconds_to_ist(t_now),
        "created_at_s": t_now,
        "created_disruption_count": state.disruption_count,
        "trigger_event": trigger_event,
        "affected_target": affected_target,
        "scenario_a": sum_a,
        "scenario_b": sum_b,
        "scenario_c": sum_c,
        "cost_analysis": {
            "disruption_impact_rs": disruption_impact_rs,
            "estimated_loss_avoided_rs": estimated_loss_avoided_rs,
            "residual_disruption_cost_rs": residual_disruption_cost_rs,
            "additional_distance_km_vs_a": round(sum_c["distance_km"] - sum_a["distance_km"], 2),
            "additional_rider_min_vs_a": round(sum_c["rider_min"] - sum_a["rider_min"], 1),
            "coverage_differs": coverage_differs,
            "savings_suppressed": coverage_differs,
            "suppression_reason": suppression_reason,
        },
        "service_recovery": service_recovery,
        "operational_exception": operational_exception,
        "reassigned_orders": reassigned_orders[:25],
        "explanation": explanation,
        "proposed_plan_serialized": _plan_to_dict(plan_c),
        "rider_transfer_costs": c_new_transfers,
        "handover_orders": sorted({
            oid
            for rid in active_rids
            for oid in _effective_handovers_for(rid, suffix_by_rider[rid])
        }),
    }

    append_timeline_event(
        state,
        event_type="reoptimisation_proposed",
        title=f"Proposed Rolling Replan ({trigger_event})",
        summary=reason_text,
        details={"proposal_id": proposal_id, "explanation": explanation},
    )
    return proposal, explanation


def _plan_to_dict(plan: PlanResult) -> dict[str, Any]:
    from raahi.storage import _serialize_plan

    return _serialize_plan(plan)
