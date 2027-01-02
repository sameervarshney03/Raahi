"""Independent route replay, feasibility verification, and coverage checks."""

from __future__ import annotations

from raahi.models import (
    Order,
    PlanResult,
    RiderRoute,
    RouteStop,
    ScenarioSettings,
    TravelMatrix,
    VisitGroup,
    seconds_to_ist,
)


def compute_optimal_departure(
    visits: list[VisitGroup],
    matrix: TravelMatrix,
    settings: ScenarioSettings,
) -> int:
    """Compute the earliest depot departure within shift bounds that minimizes total waiting time.

    Uses Savelsbergh-style forward slack absorption bounded by the backward latest-feasible
    departure, matching PyVRP's route start-time scheduling without introducing artificial waits.
    """
    if not visits:
        return settings.shift_start_s

    # Backward pass from shift_end_s to find latest feasible depot departure
    last_ret = matrix.dur(visits[-1].entrance_id, settings.depot_id)
    latest_finish = settings.shift_end_s - last_ret

    for idx in range(len(visits) - 1, -1, -1):
        v = visits[idx]
        latest_start_v = min(v.latest_start_s, latest_finish - v.service_duration_s)
        prev_loc = settings.depot_id if idx == 0 else visits[idx - 1].entrance_id
        travel_s = matrix.dur(prev_loc, v.entrance_id)
        latest_finish = latest_start_v - travel_s

    latest_dep = latest_finish
    if latest_dep <= settings.shift_start_s:
        return settings.shift_start_s

    # Forward pass from shift_start_s absorbing avoidable waits into pre-departure slack
    dep = settings.shift_start_s
    cur_time = dep
    prev_loc = settings.depot_id
    upstream_slack = latest_dep - dep

    for v in visits:
        leg_s = matrix.dur(prev_loc, v.entrance_id)
        arr = cur_time + leg_s
        if arr < v.earliest_start_s and upstream_slack > 0:
            need = v.earliest_start_s - arr
            absorb = min(need, upstream_slack)
            dep += absorb
            arr += absorb
            cur_time += absorb
            upstream_slack -= absorb
        wait = max(0, v.earliest_start_s - arr)
        svc_start = arr + wait
        upstream_slack = min(upstream_slack, max(0, v.latest_start_s - svc_start))
        cur_time = svc_start + v.service_duration_s
        prev_loc = v.entrance_id

    return dep


def replay_route(
    rider_id: str,
    visits: list[VisitGroup],
    matrix: TravelMatrix,
    settings: ScenarioSettings,
    departure_s: int | None = None,
    allow_delayed_departure: bool = True,
) -> RiderRoute:
    """Independently simulate and verify one rider route from depot out and back."""
    violations: list[str] = []

    if not visits:
        dep = settings.shift_start_s if departure_s is None else departure_s
        return RiderRoute(
            rider_id=rider_id,
            stops=[],
            departure_s=dep,
            return_arrival_s=dep,
            return_distance_m=0,
            return_duration_s=0,
            total_distance_m=0,
            total_travel_s=0,
            total_wait_s=0,
            total_service_s=0,
            total_paid_s=0,
            peak_load_g=0,
            is_feasible=True,
            violations=[],
        )

    peak_load_g = sum(v.total_weight_g for v in visits)
    if peak_load_g > settings.rider_capacity_g:
        violations.append(
            f"Load {peak_load_g} g exceeds rider capacity {settings.rider_capacity_g} g."
        )

    seen_orders: set[str] = set()
    for v in visits:
        for oid in v.order_ids:
            if oid in seen_orders:
                violations.append(f"Duplicate order_id '{oid}' in route {rider_id}.")
            seen_orders.add(oid)

    if departure_s is None:
        dep = (
            compute_optimal_departure(visits, matrix, settings)
            if allow_delayed_departure
            else settings.shift_start_s
        )
    else:
        dep = departure_s

    if dep < settings.shift_start_s:
        violations.append(
            f"Departure {seconds_to_ist(dep)} is before shift start {seconds_to_ist(settings.shift_start_s)}."
        )

    cur_time = dep
    prev_loc = settings.depot_id
    remaining_load = peak_load_g
    stops: list[RouteStop] = []
    total_dist = 0
    total_travel = 0
    total_wait = 0
    total_svc = 0

    for seq, v in enumerate(visits, start=1):
        if v.earliest_start_s > v.latest_start_s:
            violations.append(
                f"Visit {v.visit_id} has infeasible window ({seconds_to_ist(v.earliest_start_s)} > {seconds_to_ist(v.latest_start_s)})."
            )

        leg_dist = matrix.dist(prev_loc, v.entrance_id)
        leg_dur = matrix.dur(prev_loc, v.entrance_id)
        if leg_dist >= 10**9 or leg_dur >= 10**9:
            violations.append(f"Unavailable road edge {prev_loc} -> {v.entrance_id}.")

        arrival = cur_time + leg_dur
        wait = max(0, v.earliest_start_s - arrival)
        svc_start = arrival + wait
        svc_end = svc_start + v.service_duration_s

        if svc_start > v.latest_start_s or svc_end > v.effective_window_end_s:
            violations.append(
                f"Stop {v.visit_id} ({', '.join(v.order_ids)}) finishes at {seconds_to_ist(svc_end)}, "
                f"past effective end {seconds_to_ist(v.effective_window_end_s)}."
            )
        if svc_start < settings.shift_start_s or svc_end > settings.shift_end_s:
            violations.append(
                f"Stop {v.visit_id} service {seconds_to_ist(svc_start)}–{seconds_to_ist(svc_end)} "
                f"outside shift {seconds_to_ist(settings.shift_start_s)}–{seconds_to_ist(settings.shift_end_s)}."
            )

        remaining_load -= v.total_weight_g
        stops.append(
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
                load_after_g=remaining_load,
                visit_weight_g=v.total_weight_g,
                earliest_start_s=v.earliest_start_s,
                latest_start_s=v.latest_start_s,
                effective_window_end_s=v.effective_window_end_s,
                entry_time_saved_s=v.entry_time_saved_s,
                incoming_from_loc=prev_loc,
            )
        )

        total_dist += leg_dist
        total_travel += leg_dur
        total_wait += wait
        total_svc += v.service_duration_s
        cur_time = svc_end
        prev_loc = v.entrance_id

    ret_dist = matrix.dist(prev_loc, settings.depot_id)
    ret_dur = matrix.dur(prev_loc, settings.depot_id)
    if ret_dist >= 10**9 or ret_dur >= 10**9:
        violations.append(f"Unavailable return road edge {prev_loc} -> {settings.depot_id}.")

    ret_arrival = cur_time + ret_dur
    if ret_arrival > settings.shift_end_s:
        violations.append(
            f"Depot return at {seconds_to_ist(ret_arrival)} exceeds shift end {seconds_to_ist(settings.shift_end_s)}."
        )

    total_dist += ret_dist
    total_travel += ret_dur
    total_paid = total_travel + total_wait + total_svc

    return RiderRoute(
        rider_id=rider_id,
        stops=stops,
        departure_s=dep,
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
    )


def verify_plan_coverage(plan: PlanResult, orders: list[Order]) -> list[str]:
    """Verify exact-once accounting and route feasibility across a PlanResult."""
    errors: list[str] = []
    expected_ids = [o.order_id for o in orders]
    expected_set = set(expected_ids)

    assigned_list: list[str] = []
    for route in plan.routes:
        if not route.is_feasible:
            errors.append(f"Route {route.rider_id} failed replay: {'; '.join(route.violations)}")
        for stop in route.stops:
            assigned_list.extend(stop.order_ids)

    unassigned_list = [u.order_id for u in plan.unassigned]

    if len(assigned_list) != len(set(assigned_list)):
        errors.append("Duplicate parcel assignment detected across rider routes.")
    if len(unassigned_list) != len(set(unassigned_list)):
        errors.append("Duplicate parcel ID detected in unassigned records.")

    overlap = set(assigned_list) & set(unassigned_list)
    if overlap:
        errors.append(f"Parcel(s) appear in both assigned and unassigned: {sorted(overlap)}.")

    combined = set(assigned_list) | set(unassigned_list)
    if combined != expected_set:
        missing = sorted(expected_set - combined)
        extra = sorted(combined - expected_set)
        if missing:
            errors.append(f"Missing original parcel(s): {missing}.")
        if extra:
            errors.append(f"Unexpected parcel(s) not in input: {extra}.")

    return errors

