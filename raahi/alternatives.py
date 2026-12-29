"""Read-only, assumption-labeled delivery alternatives. Never update a live route."""
from __future__ import annotations

from dataclasses import replace
from math import ceil
from typing import Any

from raahi.business import plan_comparison_issue
from raahi.costs import compute_plan_cost
from raahi.models import Order, RiderRoute, ScenarioSettings, seconds_to_ist
from raahi.planning import run_plan_c
from raahi.travel import build_travel_matrix, haversine_metres


def preview_collection(orders: list[Order], settings: ScenarioSettings, req: Any,
                       attempted: set[str]) -> dict:
    if req.open_end_s <= req.open_start_s:
        raise ValueError("Collection point closing time must follow opening time.")
    if len(orders) > 120:
        raise ValueError("Collection-point preview supports batches of up to 120 orders.")
    ids = req.consented_order_ids
    if len(set(ids)) != len(ids):
        raise ValueError("Select each order at most once.")
    lookup = {o.order_id: o for o in orders}
    if any(oid not in lookup for oid in ids):
        raise ValueError("An order is not in the active batch.")
    selected = [lookup[oid] for oid in ids]
    if len(selected) > req.capacity_parcels or sum(o.weight_g for o in selected) > req.capacity_weight_g:
        raise ValueError("Selected parcels exceed the assumed collection point storage capacity.")
    service_s = (settings.entry_service_min + settings.per_parcel_service_min) * 60
    previews = []
    point_id = "PREVIEW_COLLECTION"
    used = {o.entrance_id for o in orders} | {settings.depot_id}
    while point_id in used:
        point_id += "_"
    moved = {}
    for o in selected:
        distance = haversine_metres(o.lat, o.lon, req.point_lat, req.point_lon)
        start = max(o.effective_start_s, req.open_start_s, settings.shift_start_s)
        end = min(o.effective_end_s, req.open_end_s, settings.shift_end_s)
        if o.order_id in attempted:
            raise ValueError(f"{o.order_id} already has a delivery attempt; not eligible for relocation.")
        if o.payment != "prepaid":
            raise ValueError(f"{o.order_id} requires payment at handover; only prepaid parcels are eligible.")
        if distance > req.max_distance_m:
            raise ValueError(f"{o.order_id} is outside the assumed collection radius.")
        if end - start < service_s:
            raise ValueError(f"{o.order_id} has no compatible receiving window.")
        moved[o.order_id] = replace(o, entrance_id=point_id, lat=req.point_lat, lon=req.point_lon,
                                    window_start_s=start, window_end_s=end)
        previews.append({"order_id": o.order_id, "original_entrance": o.entrance_id,
                         "one_way_straight_line_m": round(distance),
                         "receiving_start_ist": seconds_to_ist(start),
                         "receiving_end_ist": seconds_to_ist(end)})
    # Same assumptions and same deterministic planner for both alternatives.
    # No live routing, risk inference, or customer notification.
    offline = replace(settings, routing_provider="offline_haversine",
                      solver_max_iterations=min(settings.solver_max_iterations, 150))
    after_orders = [moved.get(o.order_id, o) for o in orders]
    before = run_plan_c(orders, build_travel_matrix(orders, offline, use_memory_cache=False), offline)
    after = run_plan_c(after_orders, build_travel_matrix(after_orders, offline, use_memory_cache=False), offline)
    issue = ("Both collection and door-delivery alternatives must feasibly serve the same complete batch."
             if plan_comparison_issue(orders, before, after, False) else None)

    def metrics(plan):
        cost = compute_plan_cost(plan, len(orders), 0, offline, risk_available=False)
        return {"assigned": len(set(plan.assigned_order_ids)), "visits": sum(len(r.stops) for r in plan.routes),
                "distance_km": round(plan.total_distance_m / 1000, 2),
                "route_minutes": round(plan.total_paid_s / 60, 1),
                "operating_cost_rs": round(cost.travel_rs + cost.labour_rs, 2),
                "feasible": plan.is_feasible and plan.is_complete}
    b, a = metrics(before), metrics(after)
    placements = {oid: (route.rider_id, seconds_to_ist(stop.service_start_s))
                  for route in after.routes for stop in route.stops for oid in stop.order_ids if oid in moved}
    for row in previews:
        row["proposed_rider"], row["proposed_ist"] = placements.get(row["order_id"], (None, None))
    return {"before": b, "after": a, "comparison_issue": issue,
            "operating_saving_rs": None if issue else round(b["operating_cost_rs"]-a["operating_cost_rs"], 2),
            "orders": previews, "source": "offline_hypothetical_collection",
            "note": "Hypothetical prepaid handover to a collection point. Distances are straight-line estimates; customer consent, site availability, staffing and pickup completion are not verified. No live route is changed."}


def preview_walking(route: RiderRoute, settings: ScenarioSettings, req: Any) -> dict:
    i = req.first_stop_index
    selected = route.stops[i:i+req.stop_count]
    if len(selected) != req.stop_count:
        raise ValueError("Select a contiguous range of stops on this route.")
    if not route.is_feasible:
        raise ValueError("A feasible source route is required.")
    prev = route.stops[i-1] if i else None
    nxt = route.stops[i+req.stop_count] if i+req.stop_count < len(route.stops) else None
    depot = (settings.depot_lat, settings.depot_lon)
    origin = (prev.lat, prev.lon) if prev else depot
    end = (nxt.lat, nxt.lon) if nxt else depot
    start_s = prev.service_end_s if prev else route.departure_s
    deadline = nxt.service_start_s if nxt else settings.shift_end_s
    park = (req.parking_lat, req.parking_lon)
    coords = [(st.lat, st.lon) for st in selected]

    def distance(a, b, detour):
        return haversine_metres(*a, *b) * detour

    def evaluate(walking):
        t = start_s
        driving_m = walking_m = 0.0
        violations = []
        rows = []
        search_s = ceil((req.parking_search_min if walking else req.direct_search_min)*60)
        def leg(a, b, walk=False):
            nonlocal t, driving_m, walking_m
            d = distance(a, b, req.walk_detour if walk else settings.detour_factor)
            speed = req.walk_speed_kmh if walk else settings.speed_kmh
            t += ceil(d * 3.6 / speed)
            if walk:
                walking_m += d
            else:
                driving_m += d
        current = origin
        if walking:
            if not req.parking_assumed_permitted:
                violations.append("Parking permission was not assumed.")
            if sum(st.visit_weight_g for st in selected) > req.max_carry_g:
                violations.append("Combined parcel weight exceeds the assumed walking carry limit.")
            leg(origin, park)
            t += search_s
            current = park
        for st, coord in zip(selected, coords):
            leg(current, coord, walk=walking)
            if not walking:
                t += search_s
            t = max(t, st.earliest_start_s)
            service_start = t
            t += st.service_end_s - st.service_start_s
            if service_start > st.latest_start_s or t > st.effective_window_end_s:
                violations.append(f"Stop {st.sequence} misses its delivery window.")
            rows.append({"sequence": st.sequence, "entrance_id": st.entrance_id,
                         "start_ist": seconds_to_ist(service_start), "end_ist": seconds_to_ist(t)})
            current = coord
        if walking:
            leg(current, park, walk=True)
            if walking_m > req.max_walk_m:
                violations.append("Estimated walking loop exceeds the assumed maximum distance.")
            current = park
        leg(current, end)
        if t > deadline:
            violations.append("Cannot reach the next scheduled stop or depot by its deadline.")
        return {"feasible": not violations, "violations": violations,
                "driving_m": round(driving_m), "walking_m": round(walking_m),
                "elapsed_min": round((t-start_s)/60, 1), "end_ist": seconds_to_ist(t),
                "stops": rows}
    direct, walk = evaluate(False), evaluate(True)
    return {"direct": direct, "park_and_walk": walk,
            "time_saving_min": round(direct["elapsed_min"]-walk["elapsed_min"], 1)
                if direct["feasible"] and walk["feasible"] else None,
            "carry_weight_g": sum(st.visit_weight_g for st in selected),
            "source": "offline_estimated_segment",
            "note": "Estimated segment comparison using modeled driving and walking distances. Does not verify parking legality, pedestrian access, security or road conditions. No route is edited."}


def preview_balance(orders, plan, matrix, settings, max_extra_cost_rs: float, max_moves: int) -> dict:
    """Try whole-visit transfers with route replay; never mutate the dispatch plan."""
    from raahi.models import VisitGroup
    from raahi.replay import replay_route

    if len(orders) > 120 or len(plan.routes) > 20:
        raise ValueError("Balancing preview supports up to 120 orders and 20 riders.")
    if plan_comparison_issue(orders, plan, plan, False):
        raise ValueError("A complete feasible source plan is required.")

    def groups(route):
        return [VisitGroup(visit_id=s.visit_id, entrance_id=s.entrance_id, lat=s.lat, lon=s.lon,
                           order_ids=s.order_ids, total_weight_g=s.visit_weight_g,
                           service_duration_s=s.service_end_s-s.service_start_s,
                           earliest_start_s=s.earliest_start_s, latest_start_s=s.latest_start_s,
                           effective_window_end_s=s.effective_window_end_s,
                           entry_time_saved_s=s.entry_time_saved_s) for s in route.stops]

    def operating_cost(routes):
        candidate = replace(plan, routes=routes)
        cost = compute_plan_cost(candidate, len(orders), 0, settings, risk_available=False)
        return cost.travel_rs + cost.labour_rs

    def rank(routes):
        times = [r.total_paid_s for r in routes]
        return (max(times, default=0), max(times, default=0)-min(times, default=0),
                sum(times), sum(r.total_distance_m for r in routes))

    def metrics(routes):
        longest, spread, _, _ = rank(routes)
        return {"max_route_min": round(longest/60, 1), "spread_min": round(spread/60, 1),
                "operating_cost_rs": round(operating_cost(routes), 2),
                "riders": [{"rider_id": r.rider_id, "route_min": round(r.total_paid_s/60, 1),
                            "parcels": sum(len(s.order_ids) for s in r.stops),
                            "peak_load_g": r.peak_load_g} for r in routes]}

    routes = list(plan.routes)
    baseline_cost = operating_cost(routes)
    before = metrics(routes)
    moves = []
    for _ in range(max_moves):
        current_rank = rank(routes)
        best = None
        best_rank = current_rank
        # Work on the longest route, using deterministic iteration/tie breaks.
        donor_idx = max(range(len(routes)), key=lambda i: routes[i].total_paid_s, default=-1)
        if donor_idx < 0:
            break
        donor = routes[donor_idx]
        donor_groups = groups(donor)
        receiver_indices = sorted((i for i in range(len(routes)) if i != donor_idx),
                                  key=lambda i: (routes[i].total_paid_s, routes[i].rider_id))
        for v_idx, visit in enumerate(donor_groups):
            shorter = replay_route(donor.rider_id, donor_groups[:v_idx]+donor_groups[v_idx+1:], matrix, settings)
            if not shorter.is_feasible:
                continue
            for target_idx in receiver_indices:
                receiver = routes[target_idx]
                target_groups = groups(receiver)
                if receiver.peak_load_g + visit.total_weight_g > settings.rider_capacity_g:
                    continue
                for pos in range(len(target_groups)+1):
                    longer = replay_route(receiver.rider_id, target_groups[:pos]+[visit]+target_groups[pos:], matrix, settings)
                    if not longer.is_feasible:
                        continue
                    changed = list(routes)
                    changed[donor_idx], changed[target_idx] = shorter, longer
                    score = rank(changed)
                    if score[:2] >= current_rank[:2] or score >= best_rank or operating_cost(changed) > baseline_cost + max_extra_cost_rs + 1e-6:
                        continue
                    best_rank = score
                    best = changed, {"order_ids": list(visit.order_ids), "from_rider": donor.rider_id,
                                     "to_rider": receiver.rider_id}
        if best is None:
            break
        routes, move = best
        moves.append(move)
    if plan_comparison_issue(orders, plan, replace(plan, routes=routes), False):
        raise ValueError("Candidate failed the coverage check.")
    return {"before": before, "after": metrics(routes), "moves": moves,
            "note": "Pre-dispatch whole-visit transfer preview. Preserves planned windows, rider load and shift feasibility; no live custody or assignments are changed. Risk must be rescored before dispatch."}
