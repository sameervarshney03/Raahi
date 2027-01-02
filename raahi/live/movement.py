"""Polyline segment interpolation, deterministic delivery settlement, and live telemetry computation."""

from __future__ import annotations

import math
from typing import Any

from raahi.costs import compute_labour_cost_rs
from raahi.live.models import current_stops, planning_manifest_read_only
from raahi.live.models import SimulationState, append_timeline_event, previous_plan_restore_block_reason, respects_rescheduled_window, physical_parcel_ids, live_scheduled_stops, unresolved_live_order_ids
from raahi.models import RiderRoute, RouteStop, seconds_to_ist
from raahi.travel import classify_routing_mode, haversine_metres


def _polyline_distances(coords: list[list[float]]) -> tuple[list[float], float]:
    """Compute cumulative metres along a [[lon, lat], ...] polyline."""
    if len(coords) < 2:
        return [0.0], 0.0
    cum = [0.0]
    total = 0.0
    for i in range(1, len(coords)):
        lon1, lat1 = coords[i - 1][0], coords[i - 1][1]
        lon2, lat2 = coords[i][0], coords[i][1]
        seg = haversine_metres(lat1, lon1, lat2, lon2)
        total += seg
        cum.append(total)
    return cum, total


def _interpolate_polyline(coords: list[list[float]], frac: float) -> tuple[float, float, float]:
    """Interpolate (lat, lon, heading_deg) along [[lon, lat], ...] at fraction in [0, 1]."""
    if not coords:
        raise ValueError("Cannot interpolate an empty route geometry.")
    if len(coords) == 1:
        return coords[0][1], coords[0][0], 0.0
    f = max(0.0, min(1.0, float(frac)))
    cum, total = _polyline_distances(coords)
    if total <= 1e-6 or f <= 0.0:
        lon0, lat0 = coords[0][0], coords[0][1]
        lon1, lat1 = coords[1][0], coords[1][1]
        hdg = math.degrees(math.atan2(lon1 - lon0, max(1e-9, lat1 - lat0)))
        return lat0, lon0, hdg
    if f >= 1.0:
        lon0, lat0 = coords[-2][0], coords[-2][1]
        lon1, lat1 = coords[-1][0], coords[-1][1]
        hdg = math.degrees(math.atan2(lon1 - lon0, max(1e-9, lat1 - lat0)))
        return lat1, lon1, hdg

    target = f * total
    for i in range(1, len(cum)):
        if cum[i] >= target:
            seg_len = max(1e-9, cum[i] - cum[i - 1])
            local_f = (target - cum[i - 1]) / seg_len
            lon1, lat1 = coords[i - 1][0], coords[i - 1][1]
            lon2, lat2 = coords[i][0], coords[i][1]
            lat = lat1 + (lat2 - lat1) * local_f
            lon = lon1 + (lon2 - lon1) * local_f
            hdg = math.degrees(math.atan2(lon2 - lon1, lat2 - lat1)) if (lat2 != lat1 or lon2 != lon1) else 0.0
            return lat, lon, hdg
    return coords[-1][1], coords[-1][0], 0.0


def _split_polyline_prefix(coords: list[list[float]], frac: float) -> tuple[list[list[float]], list[list[float]]]:
    """Split a leg polyline into (completed_coords, remaining_coords) cleanly at fraction f."""
    if len(coords) < 2:
        return coords[:], coords[:]
    f = max(0.0, min(1.0, float(frac)))
    if f <= 0.0:
        return [coords[0]], coords[:]
    if f >= 1.0:
        return coords[:], [coords[-1]]
    cum, total = _polyline_distances(coords)
    if total <= 1e-6:
        return coords[:1], coords[:]
    target = f * total
    done: list[list[float]] = [coords[0]]
    for i in range(1, len(cum)):
        if cum[i] < target:
            done.append(coords[i])
        else:
            seg_len = max(1e-9, cum[i] - cum[i - 1])
            local_f = (target - cum[i - 1]) / seg_len
            lon1, lat1 = coords[i - 1][0], coords[i - 1][1]
            lon2, lat2 = coords[i][0], coords[i][1]
            mid = [round(lon1 + (lon2 - lon1) * local_f, 6), round(lat1 + (lat2 - lat1) * local_f, 6)]
            done.append(mid)
            rem = [mid] + coords[i:]
            return done, rem
    return coords[:], [coords[-1]]


def slice_route_leg_geometries(
    route: RiderRoute,
    depot_lat: float,
    depot_lon: float,
    stored_poly: list[list[float]] | None,
) -> list[list[list[float]]]:
    """Slice a route's full polyline cleanly into per-leg polylines aligned with [HUB, s1..sk, HUB].

    Falls back cleanly to two-point schematic segments when no detailed OSRM road polyline is available.
    """
    waypoints: list[tuple[float, float]] = [(depot_lat, depot_lon)]
    for s in route.stops:
        waypoints.append((s.lat, s.lon))
    if route.stops:
        waypoints.append((depot_lat, depot_lon))

    num_legs = max(0, len(waypoints) - 1)
    if num_legs == 0:
        return []

    if not stored_poly or len(stored_poly) <= len(waypoints):
        return [
            [
                [round(waypoints[i][1], 6), round(waypoints[i][0], 6)],
                [round(waypoints[i + 1][1], 6), round(waypoints[i + 1][0], 6)],
            ]
            for i in range(num_legs)
        ]

    # Monotonically snap intermediate waypoint coordinates onto stored OSRM polyline vertices
    anchor_indices = [0]
    cursor = 0
    for w_idx in range(1, len(waypoints) - 1):
        w_lat, w_lon = waypoints[w_idx]
        best_idx = cursor
        best_d = float("inf")
        search_end = len(stored_poly) - (len(waypoints) - 1 - w_idx)
        for p_idx in range(cursor, max(cursor + 1, search_end + 1)):
            d = haversine_metres(w_lat, w_lon, stored_poly[p_idx][1], stored_poly[p_idx][0])
            if d < best_d:
                best_d = d
                best_idx = p_idx
        anchor_indices.append(best_idx)
        cursor = best_idx
    anchor_indices.append(len(stored_poly) - 1)

    legs: list[list[list[float]]] = []
    for i in range(num_legs):
        a = anchor_indices[i]
        b = anchor_indices[i + 1]
        seg = stored_poly[a : b + 1] if b > a else [
            [round(waypoints[i][1], 6), round(waypoints[i][0], 6)],
            [round(waypoints[i + 1][1], 6), round(waypoints[i + 1][0], 6)],
        ]
        legs.append(seg)
    return legs


def stranded_order_ids(state: SimulationState) -> set[str]:
    """Pending parcels whose assigned rider is unavailable, not unassigned parcels."""
    return {
        oid
        for oid, ost in state.order_states.items()
        if ost.status == "pending"
        and ost.assigned_rider in state.rider_states
        and not state.rider_states[ost.assigned_rider].available
    }


def settle_and_evaluate_simulation(state: SimulationState) -> dict[str, Any]:
    """Deterministically evaluate deliveries, rider movement poses, segment geometries, and live costs at sim_time_s."""
    t = state.sim_time_s
    settings = state.settings
    order_map = {o.order_id: o for o in state.orders}

    # Expire temporary traffic disruptions cleanly once past their duration
    still_active_traffic = []
    expired_any = False
    for tz in state.traffic_multipliers:
        if t >= int(tz.get("expires_at_s", t + 1)):
            expired_any = True
            append_timeline_event(
                state,
                event_type="traffic_cleared",
                title=f"Traffic Cleared ({tz.get('area', 'corridor')})",
                summary=f"Temporary {tz.get('multiplier', 1.0)}x traffic congestion expired at {seconds_to_ist(t)} local time.",
            )
        else:
            still_active_traffic.append(tz)
    state.traffic_multipliers = still_active_traffic
    if expired_any:
        _recompute_effective_matrix_after_expiry(state)

    # Settle completed stops up to sim_time_s (freezing delivered/failed/cancelled statuses)
    newly_delivered: list[str] = []
    for route in state.active_plan.routes:
        rs = state.rider_states.get(route.rider_id)
        if rs is None or not rs.available:
            continue
        for st in route.stops:
            if t >= st.service_end_s:
                for oid in st.order_ids:
                    ost = state.order_states.get(oid)
                    if (ost and ost.status == "pending" and ost.onboard_physical
                            and ost.assigned_rider == route.rider_id
                            and ost.assigned_visit_id == st.visit_id):
                        if ost.rescheduled_start_s is not None and (
                            not respects_rescheduled_window(ost, st)
                            or ost.assigned_rider != route.rider_id
                            or ost.assigned_visit_id != st.visit_id
                        ):
                            continue
                        if ost.retry_not_before_s is not None and (
                            st.service_start_s < ost.retry_not_before_s
                            or ost.assigned_rider != route.rider_id
                            or ost.assigned_visit_id != st.visit_id
                        ):
                            continue
                        ost.status = "delivered"
                        ost.completed_at_s = st.service_end_s
                        ost.attempt_count += 1
                        ost.onboard_physical = False
                        if oid not in rs.completed_order_ids:
                            rs.completed_order_ids.append(oid)
                        newly_delivered.append(oid)

    if newly_delivered:
        append_timeline_event(
            state,
            event_type="deliveries_completed",
            title=f"Completed {len(newly_delivered)} Delivery(s)",
            summary=f"Settled parcels {', '.join(newly_delivered[:6])}{'...' if len(newly_delivered) > 6 else ''} by {seconds_to_ist(t)} local time.",
            details={"order_ids": newly_delivered},
        )

    # A rejected recovery proposal cannot undo a physical breakdown. Keep custody
    # and pending status, but invalidate ETAs and track overdue stranded parcels.
    stranded_ids = stranded_order_ids(state)
    for oid in stranded_ids:
        ost = state.order_states[oid]
        ost.eta_s = None
        ost.is_delayed = t > ost.promised_end_s
    for ost in state.order_states.values():
        if ost.status == "pending" and ost.eta_s is None:
            ost.is_delayed = t > ost.promised_end_s

    # Compute live rider telemetry, positions, completed/remaining polylines, and incurred travel/time
    riders_telemetry: list[dict[str, Any]] = []
    total_incurred_dist_m = 0
    total_incurred_paid_s = 0
    total_transfer_cost_rs = 0.0
    projected_dist_m = 0
    projected_paid_s = 0

    for route in state.active_plan.routes:
        rs = state.rider_states[route.rider_id]
        legs = slice_route_leg_geometries(
            route,
            settings.depot_lat,
            settings.depot_lon,
            state.route_geometries.get(route.rider_id),
        )

        # An accepted recovery plan can omit unrescued stops without moving
        # those parcels. Include live custody in telemetry and physical load.
        assigned_oids = list(dict.fromkeys(oid for st in route.stops for oid in st.order_ids))
        assigned_oids = [oid for oid in assigned_oids if not (
            oid in state.order_states and state.order_states[oid].status in ("pending", "failed")
            and state.order_states[oid].assigned_rider != route.rider_id
        )]
        assigned_oids.extend(oid for oid, ost in state.order_states.items()
            if ost.status == "pending" and ost.rescheduled_start_s is not None
            and ost.assigned_rider == route.rider_id and oid not in assigned_oids)
        assigned_oids.extend(
            oid for oid in sorted(stranded_ids)
            if state.order_states[oid].assigned_rider == route.rider_id
            and oid not in assigned_oids
        )

        # Pending/failed parcels can remain in the bag without a route visit.
        assigned_oids.extend(oid for oid in sorted(physical_parcel_ids(state, route.rider_id))
                             if oid not in assigned_oids)

        completed_coords_list: list[list[list[float]]] = []
        remaining_coords_list: list[list[list[float]]] = []

        if not rs.available:
            # Broken down: freeze at breakdown coordinates, preserve incurred dist up to breakdown
            rs.status = "broken_down"
            rs.lat = rs.breakdown_lat if rs.breakdown_lat is not None else rs.lat
            rs.lon = rs.breakdown_lon if rs.breakdown_lon is not None else rs.lon
            incurred_dist_m = rs.incurred_distance_m
            incurred_paid_s = rs.incurred_paid_s
            rem_dist_m = 0
            next_dest = "Unavailable (Breakdown)"
            next_eta = "—"
            heading_deg = 0.0
        elif not route.stops:
            rs.status = "at_depot_idle"
            rs.lat = settings.depot_lat
            rs.lon = settings.depot_lon
            incurred_dist_m = 0
            incurred_paid_s = 0
            rem_dist_m = 0
            next_dest = "Idle at Hub"
            next_eta = "—"
            heading_deg = 0.0
        else:
            lat, lon, heading_deg, status_label, incurred_dist_m, incurred_paid_s, rem_dist_m, next_dest, next_eta, completed_coords_list, remaining_coords_list = _compute_route_pose(
                route, legs, t, settings.depot_lat, settings.depot_lon, state
            )
            rs.lat = lat
            rs.lon = lon
            rs.status = status_label
            rs.incurred_distance_m = incurred_dist_m
            rs.incurred_paid_s = incurred_paid_s

        # Unload cancelled/failed returns at the hub, but do not erase any
        # remaining pending parcel's reserved capacity.
        if rs.status == "returned":
            for oid in physical_parcel_ids(state, route.rider_id):
                ost = state.order_states.get(oid)
                if ost and ost.status in ("cancelled", "failed"):
                    ost.onboard_physical = False
            rs.carried_cancelled_order_ids.clear()
        current_load_g = sum(order_map[oid].weight_g
                             for oid in physical_parcel_ids(state, route.rider_id) if oid in order_map)
        rs.remaining_capacity_g = max(0, settings.rider_capacity_g - current_load_g)

        total_incurred_dist_m += incurred_dist_m
        total_incurred_paid_s += incurred_paid_s
        total_transfer_cost_rs += rs.transfer_cost_rs
        projected_dist_m += max(incurred_dist_m, route.total_distance_m) if rs.available else incurred_dist_m
        projected_paid_s += max(incurred_paid_s, route.total_paid_s) if rs.available else incurred_paid_s

        completed_oids = [
            oid for oid in assigned_oids if state.order_states.get(oid) and state.order_states[oid].status == "delivered"
        ]
        failed_oids = [
            oid for oid in assigned_oids if state.order_states.get(oid) and state.order_states[oid].status == "failed"
        ]
        pending_oids = [
            oid for oid in assigned_oids if state.order_states.get(oid) and state.order_states[oid].status == "pending"
        ]

        # Per-rider operating cost accrued + expected
        if settings.payment_model == "fixed_shift":
            rider_labour_rs = ((settings.shift_end_s - settings.shift_start_s) / 60.0) * settings.labour_rate_per_min
        else:
            paid_s = max(incurred_paid_s, route.total_paid_s) if rs.available else incurred_paid_s
            rider_labour_rs = (paid_s / 60.0) * settings.labour_rate_per_min
        distance_m = max(incurred_dist_m, route.total_distance_m) if rs.available else incurred_dist_m
        rider_travel_rs = (distance_m / 1000.0) * settings.travel_rate_per_km
        rider_retry_rs = sum(
            (1.0 if oid in stranded_ids else state.order_states[oid].failure_prob) * settings.retry_cost_rs
            for oid in assigned_oids
            if oid in state.order_states and state.order_states[oid].status == "pending"
        )
        rider_op_cost_rs = round(rider_travel_rs + rider_labour_rs + rider_retry_rs + rs.transfer_cost_rs, 2)

        riders_telemetry.append(
            {
                "rider_id": route.rider_id,
                "available": rs.available,
                "status": rs.status,
                "lat": round(rs.lat, 6),
                "lon": round(rs.lon, 6),
                "heading_deg": round(heading_deg, 1),
                "assigned_orders": assigned_oids,
                "completed_orders": completed_oids,
                "failed_orders": failed_oids,
                "pending_orders": pending_oids,
                "remaining_capacity_g": rs.remaining_capacity_g,
                "capacity_g": settings.rider_capacity_g,
                "remaining_distance_km": round(rem_dist_m / 1000.0, 2),
                "incurred_distance_km": round(incurred_dist_m / 1000.0, 2),
                "total_distance_km": round(distance_m / 1000.0, 2),
                "next_destination": next_dest,
                "next_eta_ist": next_eta,
                "expected_return_ist": seconds_to_ist(route.return_arrival_s) if rs.available and route.stops else "—",
                "operating_cost_rs": rider_op_cost_rs,
                "transfer_cost_rs": round(rs.transfer_cost_rs, 2),
                "completed_segments": completed_coords_list,
                "remaining_segments": remaining_coords_list,
                "carried_cancelled_orders": list(rs.carried_cancelled_order_ids),
            }
        )

    # Check if all active riders completed their shifts & no pending orders remain
    any_pending = any(ost.status == "pending" or (
        ost.status == "unassigned" and ost.awaiting_hub_pickup
        and oid in order_map and max(t, order_map[oid].effective_start_s)
        + (settings.entry_service_min + settings.per_parcel_service_min) * 60
        <= min(settings.shift_end_s, order_map[oid].effective_end_s)
    ) for oid, ost in state.order_states.items())
    all_returned_or_idle = all(
        (not rs.available) or rs.status in ("returned", "at_depot_idle")
        for rs in state.rider_states.values()
    )
    if state.status == "running" and not any_pending and all_returned_or_idle:
        state.status = "completed"
        append_timeline_event(
            state,
            event_type="simulation_completed",
            title="All Routes Completed",
            summary=f"All active riders returned to hub by {seconds_to_ist(t)} local time.",
        )

    # Stop marker statuses for MapLibre
    stop_markers: list[dict[str, Any]] = []
    for route in state.active_plan.routes:
        for st in route.stops:
            obsolete_window = bool(st.order_ids) and all(oid in state.order_states and state.order_states[oid].status == "pending"
                and not respects_rescheduled_window(state.order_states[oid], st) for oid in st.order_ids)
            statuses = [state.order_states[oid].status for oid in st.order_ids if oid in state.order_states]
            max_risk = max(
                (state.order_states[oid].failure_prob for oid in st.order_ids if oid in state.order_states),
                default=0.0,
            )
            delayed = any(
                state.order_states[oid].is_delayed for oid in st.order_ids if oid in state.order_states
            )
            if statuses and all(s == "delivered" for s in statuses):
                marker_state = "completed"
            elif any(s == "failed" for s in statuses):
                marker_state = "failed"
            elif statuses and all(s == "cancelled" for s in statuses):
                marker_state = "cancelled"
            elif max_risk >= settings.review_threshold:
                marker_state = "high_risk"
            else:
                marker_state = "pending"

            stop_markers.append(
                {
                    "rider_id": route.rider_id,
                    "sequence": st.sequence,
                    "visit_id": st.visit_id,
                    "entrance_id": st.entrance_id,
                    "lat": st.lat,
                    "lon": st.lon,
                    "order_ids": list(st.order_ids),
                    "eta_ist": "\u2014" if obsolete_window or any(oid in stranded_ids for oid in st.order_ids) else seconds_to_ist(st.service_start_s),
                    "service_end_ist": "\u2014" if obsolete_window or any(oid in stranded_ids for oid in st.order_ids) else seconds_to_ist(st.service_end_s),
                    "marker_state": marker_state,
                    "max_risk": round(max_risk, 4),
                    "delayed": delayed,
                    "weight_g": st.visit_weight_g,
                }
            )

    delivered_cnt = sum(1 for o in state.order_states.values() if o.status == "delivered")
    failed_cnt = sum(1 for o in state.order_states.values() if o.status == "failed")
    cancelled_cnt = sum(1 for o in state.order_states.values() if o.status == "cancelled")
    unassigned_cnt = sum(1 for o in state.order_states.values() if o.status == "unassigned")
    pending_cnt = sum(1 for o in state.order_states.values() if o.status == "pending")
    delayed_cnt = sum(
        1 for o in state.order_states.values() if o.is_delayed and o.status in ("pending", "delivered")
    )

    # Projected total cost respecting live incurred + remaining plan + transfers without double counting
    # Match Scenario B's fallback policy: stranded parcels incur one full
    # projected retry each, rather than a normal delivery-risk probability.
    # Do not charge future travel or active-route labour for broken riders.
    stranded_retry_rs = len(stranded_ids) * settings.retry_cost_rs
    unresolved_ids = unresolved_live_order_ids(state)
    scheduled = live_scheduled_stops(state)
    pending_exp_retry = settings.retry_cost_rs * (
        len(unresolved_ids) + sum(
            max(state.order_states[oid].failure_prob,
                0.85 if stop.service_end_s > stop.effective_window_end_s else 0.0)
            for oid, stop in scheduled.items()
        )
    )
    incurred_travel_rs = (total_incurred_dist_m / 1000.0) * settings.travel_rate_per_km
    if settings.payment_model == "fixed_shift":
        incurred_labour_rs = compute_labour_cost_rs(0.0, settings)
    else:
        incurred_labour_rs = (total_incurred_paid_s / 60.0) * settings.labour_rate_per_min

    incurred_total_rs = round(
        incurred_travel_rs + incurred_labour_rs + state.incurred_retry_rs + state.incurred_contact_rs + total_transfer_cost_rs,
        2,
    )
    projected_total_rs = round(
        (projected_dist_m / 1000.0) * settings.travel_rate_per_km
        + compute_labour_cost_rs(projected_paid_s / 60.0, settings)
        + state.incurred_retry_rs
        + pending_exp_retry
        + state.incurred_contact_rs
        + total_transfer_cost_rs,
        2,
    )

    restore_block_reason = previous_plan_restore_block_reason(state)
    mat = state.effective_matrix
    routing_mode = classify_routing_mode(
        settings.routing_provider, mat.is_estimated, mat.fallback_used, mat.cache_hit
    )

    return {
        "sim_id": state.sim_id,
        "batch_id": state.batch_id,
        "disruption_count": state.disruption_count,
        "order_statuses": {oid: ost.status for oid, ost in state.order_states.items()},
        "status": state.status,
        "speed": state.speed,
        "sim_time_s": state.sim_time_s,
        "sim_time_ist": seconds_to_ist(state.sim_time_s),
        "payment_model": settings.payment_model,
        "routing_provider": settings.routing_provider,
        "routing_mode": routing_mode,
        "matrix_source": mat.source,
        "fallback_used": mat.fallback_used,
        "depot": {
            "depot_id": settings.depot_id,
            "depot_name": settings.depot_name,
            "lat": settings.depot_lat,
            "lon": settings.depot_lon,
        },
        "metrics": {
            "total_orders": len(state.orders),
            "pending_parcels": pending_cnt,
            "completed_deliveries": delivered_cnt,
            "failed_deliveries": failed_cnt,
            "cancelled_orders": cancelled_cnt,
            "unassigned_orders": unassigned_cnt,
            "stranded_orders": len(stranded_ids),
            "stranded_retry_exposure_rs": round(stranded_retry_rs, 2),
            "delayed_deliveries": delayed_cnt,
            "active_riders": sum(1 for r in riders_telemetry if r["available"]),
            "total_riders": len(riders_telemetry),
            "incurred_operating_cost_rs": incurred_total_rs,
            "projected_operating_cost_rs": projected_total_rs,
            "transfer_cost_rs": round(total_transfer_cost_rs, 2),
            "incurred_retry_rs": round(state.incurred_retry_rs, 2),
            "contact_cost_rs": round(state.incurred_contact_rs, 2),
        },
        "stranded_order_ids": sorted(stranded_ids),
        "hub_waiting_order_ids": sorted(oid for oid, ost in state.order_states.items()
                                        if ost.status == "unassigned" and ost.awaiting_hub_pickup),
        "riders": riders_telemetry,
        "stop_markers": stop_markers,
        "current_stops": current_stops(state),
        "planning_manifest_read_only": planning_manifest_read_only(state),
        "active_disruptions": {
            "traffic_multipliers": state.traffic_multipliers,
            "road_closures": state.road_closures,
            "broken_riders": [rid for rid, rs in state.rider_states.items() if not rs.available],
        },
        "pending_proposal": state.pending_proposal,
        "can_restore_previous": bool(state.history_snapshots) and restore_block_reason is None,
        "restore_block_reason": restore_block_reason,
        "timeline": state.timeline,
        "customer_requests": state.customer_requests,
        "demo_mode_step": state.demo_mode_step,
        "attribution": (
            "OpenStreetMap / OSRM road geometry (static road network)"
            if routing_mode in ("osrm_live", "osrm_cached")
            else "Offline Haversine × detour schematic geometry (Estimated distances · simulated travel times)"
        ),
    }


def _compute_route_pose(
    route: RiderRoute,
    legs: list[list[list[float]]],
    t: int,
    depot_lat: float,
    depot_lon: float,
    state: SimulationState,
) -> tuple[
    float,
    float,
    float,
    str,
    int,
    int,
    int,
    str,
    str,
    list[list[list[float]]],
    list[list[list[float]]],
]:
    """Compute exact pose, status, incurred/remaining metrics, and polyline split along route legs."""
    total_dist = route.total_distance_m
    completed_segs: list[list[list[float]]] = []
    remaining_segs: list[list[list[float]]] = []

    # Before depot departure
    if t < route.departure_s:
        return (
            depot_lat,
            depot_lon,
            0.0,
            "at_depot_idle",
            0,
            0,
            total_dist,
            f"Stop 1 ({route.stops[0].entrance_id})",
            seconds_to_ist(route.stops[0].service_start_s),
            [],
            legs[:],
        )

    # Returned to depot
    if t >= route.return_arrival_s:
        return (
            depot_lat,
            depot_lon,
            0.0,
            "returned",
            total_dist,
            route.total_paid_s,
            0,
            "Hub Return Complete",
            seconds_to_ist(route.return_arrival_s),
            legs[:],
            [],
        )

    # Walk through each stop leg: leg_idx 0 = Depot -> Stop 0, ..., leg_idx N = Stop N-1 -> Depot
    incurred_dist = 0
    prev_end_s = route.departure_s
    stops = route.stops

    for idx, st in enumerate(stops):
        previous = [stops[idx-1].lon, stops[idx-1].lat] if idx else [depot_lon, depot_lat]
        leg_poly = (legs[idx] if idx < len(legs) else None) or [previous, [st.lon, st.lat]]
        leg_dur = max(1, st.arrival_s - prev_end_s)

        if t < st.arrival_s:
            frac = (t - prev_end_s) / leg_dur
            lat, lon, hdg = _interpolate_polyline(leg_poly, frac)
            done_seg, rem_seg = _split_polyline_prefix(leg_poly, frac)
            completed_segs.append(done_seg)
            remaining_segs.append(rem_seg)
            remaining_segs.extend(legs[idx + 1 :])

            cur_leg_dist = int(round(st.travel_from_prev_m * max(0.0, min(1.0, frac))))
            inc_d = incurred_dist + cur_leg_dist
            return (
                lat,
                lon,
                hdg,
                "en_route",
                inc_d,
                t - route.departure_s,
                max(0, total_dist - inc_d),
                f"Stop {st.sequence} ({st.entrance_id})",
                seconds_to_ist(st.service_start_s),
                completed_segs,
                remaining_segs,
            )

        # Arrived at stop idx -> entire leg idx completed
        completed_segs.append(leg_poly)
        incurred_dist += st.travel_from_prev_m

        if t < st.service_end_s:
            status_lbl = "waiting" if t < st.service_start_s else "servicing"
            remaining_segs.extend(legs[idx + 1 :])
            return (
                st.lat,
                st.lon,
                0.0,
                status_lbl,
                incurred_dist,
                t - route.departure_s,
                max(0, total_dist - incurred_dist),
                f"Stop {st.sequence} ({st.entrance_id}) · {'Waiting' if status_lbl == 'waiting' else 'Handover'}",
                seconds_to_ist(st.service_end_s),
                completed_segs,
                remaining_segs,
            )

        prev_end_s = st.service_end_s

    # Return leg: last stop -> depot
    ret_poly = (legs[-1] if len(legs) > len(stops) else None) or [[stops[-1].lon, stops[-1].lat], [depot_lon, depot_lat]]
    ret_dur = max(1, route.return_arrival_s - prev_end_s)
    frac = (t - prev_end_s) / ret_dur
    lat, lon, hdg = _interpolate_polyline(ret_poly, frac)
    done_seg, rem_seg = _split_polyline_prefix(ret_poly, frac)
    completed_segs.append(done_seg)
    remaining_segs.append(rem_seg)
    cur_ret_dist = int(round(route.return_distance_m * max(0.0, min(1.0, frac))))
    inc_d = incurred_dist + cur_ret_dist

    return (
        lat,
        lon,
        hdg,
        "returning",
        inc_d,
        t - route.departure_s,
        max(0, total_dist - inc_d),
        "Returning to Hub",
        seconds_to_ist(route.return_arrival_s),
        completed_segs,
        remaining_segs,
    )


def _recompute_effective_matrix_after_expiry(state: SimulationState) -> None:
    """Rebuild effective_matrix from base_matrix + remaining road closures + active traffic multipliers."""
    from raahi.live.disruptions import apply_matrix_perturbations

    state.effective_matrix = apply_matrix_perturbations(
        state.base_matrix,
        road_closures=state.road_closures,
        traffic_multipliers=state.traffic_multipliers,
    )
