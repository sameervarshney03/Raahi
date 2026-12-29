"""Planning algorithms A (baseline), B (PyVRP singletons), C (PyVRP grouped), and D (risk-aware)."""

from __future__ import annotations

import time
from dataclasses import dataclass, replace
from typing import Any

import pyvrp
import pyvrp.stop

from raahi.costs import compute_plan_cost
from raahi.grouping import build_compatible_visits, make_singleton_visits, split_visit_group
from raahi.models import (
    Order,
    ParcelRisk,
    PlanResult,
    RejectedMergeRecord,
    RiderRoute,
    ScenarioSettings,
    SlotName,
    TravelMatrix,
    UnassignedRecord,
    VisitGroup,
    seconds_to_ist,
    slot_bounds,
    slot_for_time,
)
from raahi.replay import replay_route, verify_plan_coverage
from raahi.risk import SLOTS, RiskModelBundle

# Cost scaling: 1 PyVRP cost unit = ₹1 / 60,000
# - travel: (metres / 1000) * rate_per_km * 60000 = metres * (60 * rate_per_km)
# - duration: (seconds / 60) * rate_per_min * 60000 = seconds * (1000 * rate_per_min)
COST_SCALE = 60_000
UNPLANNED_PRIZE = 10_000_000_000  # Dominates any feasible route cost while remaining safely < int64 max


def _diagnose_individual_visit(
    visit: VisitGroup,
    matrix: TravelMatrix,
    settings: ScenarioSettings,
) -> UnassignedRecord | None:
    """Check if a single visit violates basic capacity, window, or shift feasibility on its own."""
    if visit.total_weight_g > settings.rider_capacity_g:
        oid = visit.order_ids[0] if len(visit.order_ids) == 1 else ", ".join(visit.order_ids)
        return UnassignedRecord(
            order_id=oid,
            entrance_id=visit.entrance_id,
            reason_code="exceeds_capacity",
            detail=f"Weight {visit.total_weight_g} g exceeds rider limit {settings.rider_capacity_g} g.",
        )

    if visit.earliest_start_s > visit.latest_start_s:
        oid = visit.order_ids[0]
        return UnassignedRecord(
            order_id=oid,
            entrance_id=visit.entrance_id,
            reason_code="window_too_narrow",
            detail=(
                f"Window {seconds_to_ist(visit.earliest_start_s)}–{seconds_to_ist(visit.effective_window_end_s)} "
                f"cannot fit {visit.service_duration_s // 60} min service."
            ),
        )

    d_out = matrix.dur(settings.depot_id, visit.entrance_id)
    d_back = matrix.dur(visit.entrance_id, settings.depot_id)
    if d_out >= 10**9 or d_back >= 10**9 or matrix.dist(settings.depot_id, visit.entrance_id) >= 10**9:
        return UnassignedRecord(
            order_id=visit.order_ids[0],
            entrance_id=visit.entrance_id,
            reason_code="unavailable_road",
            detail=f"No reachable path between depot {settings.depot_id} and entrance {visit.entrance_id}.",
        )

    test_route = replay_route("TEST", [visit], matrix, settings)
    if not test_route.is_feasible:
        return UnassignedRecord(
            order_id=visit.order_ids[0],
            entrance_id=visit.entrance_id,
            reason_code="outside_shift",
            detail="; ".join(test_route.violations),
        )
    return None


def rescore_plan_risks(
    plan: PlanResult,
    order_map: dict[str, Order],
    risk_bundle: RiskModelBundle | None,
    slot_cache: dict[str, dict[SlotName, tuple[float, tuple[str, ...]]]] | None = None,
) -> dict[str, ParcelRisk]:
    """Score every assigned parcel at its final simulated ETA."""
    if risk_bundle is None or not risk_bundle.available:
        return {}

    cache = slot_cache if slot_cache is not None else risk_bundle.precompute_slot_scores(list(order_map.values()))
    risks: dict[str, ParcelRisk] = {}
    for route in plan.routes:
        for stop in route.stops:
            eta_slot = slot_for_time(stop.service_start_s)
            for oid in stop.order_ids:
                if oid in cache:
                    prob, factors = cache[oid][eta_slot]
                    risks[oid] = ParcelRisk(
                        order_id=oid,
                        slot=eta_slot,
                        failure_prob=prob,
                        model_version=risk_bundle.model_version,
                        top_factors=factors,
                        slot_probs={s: cache[oid][s][0] for s in SLOTS},
                    )
                elif oid in order_map:
                    risks[oid] = risk_bundle.score_order_at_eta(order_map[oid], stop.service_start_s)
    return risks


def _effective_labour_rate_per_min(settings: ScenarioSettings) -> float:
    """Variable marginal labour rate per route minute (0 under fixed_shift payroll)."""
    return 0.0 if settings.payment_model == "fixed_shift" else settings.labour_rate_per_min


def _route_cost_rs(route: RiderRoute, settings: ScenarioSettings) -> float:
    return (route.total_distance_m / 1000.0) * settings.travel_rate_per_km + (
        route.total_paid_s / 60.0
    ) * _effective_labour_rate_per_min(settings)


def run_plan_a(
    orders: list[Order],
    matrix: TravelMatrix,
    settings: ScenarioSettings,
    risk_bundle: RiskModelBundle | None = None,
    slot_cache: dict[str, dict[SlotName, tuple[float, tuple[str, ...]]]] | None = None,
) -> PlanResult:
    """Plan A: Deterministic nearest feasible next order per rider (one order per visit),
    ties broken by earliest deadline then order_id, followed by a greedy repair pass.
    """
    t0 = time.perf_counter()
    visits = make_singleton_visits(orders, settings)
    order_map = {o.order_id: o for o in orders}

    unassigned: list[UnassignedRecord] = []
    feasible_pool: list[VisitGroup] = []
    for v in visits:
        diag = _diagnose_individual_visit(v, matrix, settings)
        if diag is not None:
            unassigned.append(diag)
        else:
            feasible_pool.append(v)

    remaining: dict[str, VisitGroup] = {v.visit_id: v for v in feasible_pool}
    rider_lists: list[list[VisitGroup]] = [[] for _ in range(settings.num_riders)]
    rider_loads: list[int] = [0 for _ in range(settings.num_riders)]
    rider_times: list[int] = [settings.shift_start_s for _ in range(settings.num_riders)]
    rider_locs: list[str] = [settings.depot_id for _ in range(settings.num_riders)]

    # Round-robin / earliest-available-rider deterministic nearest feasible construction
    while remaining:
        progressed = False
        # Order riders by current time then index for balanced utilization
        rider_order = sorted(range(settings.num_riders), key=lambda i: (rider_times[i], i))
        for r_idx in rider_order:
            if not remaining:
                break
            cur_loc = rider_locs[r_idx]
            cur_load = rider_loads[r_idx]
            cur_time = rider_times[r_idx]

            best_cand: tuple[int, int, str, VisitGroup, RiderRoute] | None = None
            for v in remaining.values():
                if cur_load + v.total_weight_g > settings.rider_capacity_g:
                    continue
                travel_s = matrix.dur(cur_loc, v.entrance_id)
                dist_m = matrix.dist(cur_loc, v.entrance_id)
                if dist_m >= 10**9 or travel_s >= 10**9:
                    continue
                # Quick lower-bound check before full replay
                est_start = max(cur_time + travel_s, v.earliest_start_s)
                if est_start > v.latest_start_s:
                    continue
                cand_seq = rider_lists[r_idx] + [v]
                replayed = replay_route(f"R{r_idx + 1}", cand_seq, matrix, settings)
                if not replayed.is_feasible:
                    continue

                key = (dist_m, v.effective_window_end_s, v.order_ids[0], v, replayed)
                if best_cand is None or key[:3] < best_cand[:3]:
                    best_cand = key

            if best_cand is not None:
                _, _, _, chosen_v, chosen_route = best_cand
                rider_lists[r_idx].append(chosen_v)
                rider_loads[r_idx] += chosen_v.total_weight_g
                # Keep tracking arrival+service end if starting from shift_start
                last_stop = chosen_route.stops[-1]
                rider_times[r_idx] = last_stop.service_end_s
                rider_locs[r_idx] = chosen_v.entrance_id
                del remaining[chosen_v.visit_id]
                progressed = True

        if not progressed:
            break

    # Repair pass: try inserting any remaining feasible visits into any position of any rider route
    if remaining:
        rem_sorted = sorted(remaining.values(), key=lambda v: (v.effective_window_end_s, v.order_ids[0]))
        for v in rem_sorted:
            best_ins: tuple[float, int, int] | None = None
            for r_idx in range(settings.num_riders):
                cur_seq = rider_lists[r_idx]
                if sum(x.total_weight_g for x in cur_seq) + v.total_weight_g > settings.rider_capacity_g:
                    continue
                base_route = replay_route(f"R{r_idx + 1}", cur_seq, matrix, settings)
                base_cost = _route_cost_rs(base_route, settings)
                for pos in range(len(cur_seq) + 1):
                    cand_seq = cur_seq[:pos] + [v] + cur_seq[pos:]
                    replayed = replay_route(f"R{r_idx + 1}", cand_seq, matrix, settings)
                    if replayed.is_feasible:
                        delta_cost = _route_cost_rs(replayed, settings) - base_cost
                        if best_ins is None or delta_cost < best_ins[0]:
                            best_ins = (delta_cost, r_idx, pos)
            if best_ins is not None:
                _, r_idx, pos = best_ins
                rider_lists[r_idx].insert(pos, v)
                del remaining[v.visit_id]

    for v in sorted(remaining.values(), key=lambda x: x.order_ids[0]):
        unassigned.append(
            UnassignedRecord(
                order_id=v.order_ids[0],
                entrance_id=v.entrance_id,
                reason_code="no_feasible_insertion",
                detail="Greedy nearest-feasible and repair insertion found no capacity/window slot across fleet.",
            )
        )

    routes = [
        replay_route(f"R{r_idx + 1}", seq, matrix, settings)
        for r_idx, seq in enumerate(rider_lists)
    ]
    is_feasible = all(r.is_feasible for r in routes)
    is_complete = (len(unassigned) == 0) and is_feasible

    plan = PlanResult(
        plan_name="A",
        label="Plan A · Nearest feasible baseline",
        routes=routes,
        visits=visits,
        unassigned=unassigned,
        is_complete=is_complete,
        is_feasible=is_feasible,
        status_note="All orders served feasibly." if is_complete else f"Partial plan: {len(unassigned)} unassigned.",
        runtime_ms=(time.perf_counter() - t0) * 1000.0,
    )
    plan.parcel_risks = rescore_plan_risks(plan, order_map, risk_bundle, slot_cache=slot_cache)
    return plan


def _solve_visits_with_pyvrp(
    visits: list[VisitGroup],
    matrix: TravelMatrix,
    settings: ScenarioSettings,
) -> tuple[list[RiderRoute], list[VisitGroup], str]:
    """Solve VRPTW over a list of individually-feasible VisitGroups using PyVRP."""
    if not visits:
        return [replay_route(f"R{i + 1}", [], matrix, settings) for i in range(settings.num_riders)], [], "empty"

    model = pyvrp.Model()
    depot_lat, depot_lon = matrix.coords.get(settings.depot_id, (settings.depot_lat, settings.depot_lon))
    # PyVRP Location uses numeric x, y (we pass scaled integer coordinates; edges carry exact matrix dist/dur)
    loc_objs: dict[str, Any] = {}
    depot_loc = model.add_location(
        int(round(depot_lon * 1_000_000)),
        int(round(depot_lat * 1_000_000)),
        name=settings.depot_id,
    )
    loc_objs[settings.depot_id] = depot_loc
    model.add_depot(
        depot_loc,
        tw_early=settings.shift_start_s,
        tw_late=settings.shift_end_s,
        name=settings.depot_id,
    )

    used_entrances = sorted({v.entrance_id for v in visits})
    for eid in used_entrances:
        lat, lon = matrix.coords.get(eid, (0.0, 0.0))
        loc_objs[eid] = model.add_location(
            int(round(lon * 1_000_000)),
            int(round(lat * 1_000_000)),
            name=eid,
        )

    client_visits: list[VisitGroup] = []
    for v in visits:
        model.add_client(
            loc_objs[v.entrance_id],
            delivery=[v.total_weight_g],
            service_duration=v.service_duration_s,
            tw_early=v.earliest_start_s,
            tw_late=v.latest_start_s,
            required=False,
            prize=UNPLANNED_PRIZE,
            name=v.visit_id,
        )
        client_visits.append(v)

    unit_dist_cost = int(round(COST_SCALE * settings.travel_rate_per_km / 1000.0))
    unit_dur_cost = int(round(COST_SCALE * _effective_labour_rate_per_min(settings) / 60.0))

    model.add_vehicle_type(
        num_available=settings.num_riders,
        capacity=[settings.rider_capacity_g],
        tw_early=settings.shift_start_s,
        tw_late=settings.shift_end_s,
        unit_distance_cost=unit_dist_cost,
        unit_duration_cost=unit_dur_cost,
        name="Rider",
    )

    all_loc_ids = [settings.depot_id] + used_entrances
    for frm in all_loc_ids:
        for to in all_loc_ids:
            if frm == to:
                continue
            d = matrix.dist(frm, to)
            t = matrix.dur(frm, to)
            if d < 10**9 and t < 10**9:
                model.add_edge(loc_objs[frm], loc_objs[to], distance=d, duration=t)

    res = model.solve(
        stop=pyvrp.stop.MaxIterations(settings.solver_max_iterations),
        seed=settings.solver_seed,
        display=False,
    )

    if not res.best.is_feasible():
        # Solver hit iteration bound or all remaining visits conflict; fallback to greedy feasible packing
        fallback_routes, fallback_unplanned = _greedy_pack_visits(client_visits, matrix, settings)
        return fallback_routes, fallback_unplanned, "solver_infeasible_fallback"

    assigned_visit_indices: set[int] = set()
    routes: list[RiderRoute] = []
    raw_routes = list(res.best.routes())

    for r_idx in range(settings.num_riders):
        if r_idx < len(raw_routes):
            sched = raw_routes[r_idx].schedule()
            seq_visits: list[VisitGroup] = []
            for act in sched:
                if act.is_client():
                    assigned_visit_indices.add(act.idx)
                    seq_visits.append(client_visits[act.idx])
            routes.append(replay_route(f"R{r_idx + 1}", seq_visits, matrix, settings))
        else:
            routes.append(replay_route(f"R{r_idx + 1}", [], matrix, settings))

    unplanned_visits = [
        client_visits[i] for i in range(len(client_visits)) if i not in assigned_visit_indices
    ]
    solver_status = "optimal_or_converged" if not unplanned_visits else "partial_coverage"
    return routes, unplanned_visits, solver_status


def _greedy_pack_visits(
    visits: list[VisitGroup],
    matrix: TravelMatrix,
    settings: ScenarioSettings,
) -> tuple[list[RiderRoute], list[VisitGroup]]:
    """Deterministic greedy feasible packing fallback if PyVRP returns no feasible solution."""
    rider_seqs: list[list[VisitGroup]] = [[] for _ in range(settings.num_riders)]
    unplanned: list[VisitGroup] = []
    for v in sorted(visits, key=lambda x: (x.effective_window_end_s, x.visit_id)):
        best_ins: tuple[float, int, int] | None = None
        for r_idx in range(settings.num_riders):
            seq = rider_seqs[r_idx]
            if sum(x.total_weight_g for x in seq) + v.total_weight_g > settings.rider_capacity_g:
                continue
            base_cost = _route_cost_rs(replay_route(f"R{r_idx + 1}", seq, matrix, settings), settings)
            for pos in range(len(seq) + 1):
                cand = replay_route(f"R{r_idx + 1}", seq[:pos] + [v] + seq[pos:], matrix, settings)
                if cand.is_feasible:
                    dc = _route_cost_rs(cand, settings) - base_cost
                    if best_ins is None or dc < best_ins[0]:
                        best_ins = (dc, r_idx, pos)
        if best_ins is not None:
            _, r_idx, pos = best_ins
            rider_seqs[r_idx].insert(pos, v)
        else:
            unplanned.append(v)
    routes = [replay_route(f"R{i + 1}", seq, matrix, settings) for i, seq in enumerate(rider_seqs)]
    return routes, unplanned


def _solve_to_plan(
    plan_name: str,
    label: str,
    orders: list[Order],
    visits: list[VisitGroup],
    matrix: TravelMatrix,
    settings: ScenarioSettings,
    risk_bundle: RiskModelBundle | None,
    rejected_merges: list[RejectedMergeRecord] | None = None,
    allow_split_retry: bool = False,
    slot_cache: dict[str, dict[SlotName, tuple[float, tuple[str, ...]]]] | None = None,
) -> PlanResult:
    t0 = time.perf_counter()
    order_map = {o.order_id: o for o in orders}

    unassigned: list[UnassignedRecord] = []
    feasible_visits: list[VisitGroup] = []
    for v in visits:
        diag = _diagnose_individual_visit(v, matrix, settings)
        if diag is not None:
            if len(v.order_ids) == 1:
                unassigned.append(diag)
            elif allow_split_retry:
                for sv in split_visit_group(v, order_map, settings):
                    sdiag = _diagnose_individual_visit(sv, matrix, settings)
                    if sdiag is not None:
                        unassigned.append(sdiag)
                    else:
                        feasible_visits.append(sv)
            else:
                for oid in v.order_ids:
                    unassigned.append(
                        UnassignedRecord(
                            order_id=oid,
                            entrance_id=v.entrance_id,
                            reason_code=diag.reason_code,
                            detail=diag.detail,
                        )
                    )
        else:
            feasible_visits.append(v)

    routes, unplanned_visits, solver_status = _solve_visits_with_pyvrp(feasible_visits, matrix, settings)

    # Split-and-retry if any grouped visit was left unplanned in Plan C
    if allow_split_retry and any(len(v.order_ids) > 1 for v in unplanned_visits):
        assigned_vids = {
            st.visit_id for r in routes for st in r.stops
        }
        kept_visits = [v for v in feasible_visits if v.visit_id in assigned_vids]
        expanded_visits = list(kept_visits)
        for uv in unplanned_visits:
            for sv in split_visit_group(uv, order_map, settings):
                sdiag = _diagnose_individual_visit(sv, matrix, settings)
                if sdiag is not None:
                    unassigned.append(sdiag)
                else:
                    expanded_visits.append(sv)
        feasible_visits = expanded_visits
        routes, unplanned_visits, solver_status = _solve_visits_with_pyvrp(feasible_visits, matrix, settings)

    # Try greedy insertion of any solver-unplanned visits before reporting unassigned
    if unplanned_visits:
        rider_seqs: list[list[VisitGroup]] = [
            [
                VisitGroup(
                    visit_id=st.visit_id,
                    entrance_id=st.entrance_id,
                    lat=st.lat,
                    lon=st.lon,
                    order_ids=st.order_ids,
                    total_weight_g=st.visit_weight_g,
                    service_duration_s=st.service_end_s - st.service_start_s,
                    earliest_start_s=st.earliest_start_s,
                    latest_start_s=st.latest_start_s,
                    effective_window_end_s=st.effective_window_end_s,
                    entry_time_saved_s=st.entry_time_saved_s,
                )
                for st in r.stops
            ]
            for r in routes
        ]
        still_unplanned: list[VisitGroup] = []
        for uv in unplanned_visits:
            best_ins: tuple[float, int, int] | None = None
            for r_idx in range(settings.num_riders):
                seq = rider_seqs[r_idx]
                if sum(x.total_weight_g for x in seq) + uv.total_weight_g > settings.rider_capacity_g:
                    continue
                base_cost = _route_cost_rs(replay_route(f"R{r_idx + 1}", seq, matrix, settings), settings)
                for pos in range(len(seq) + 1):
                    cand = replay_route(f"R{r_idx + 1}", seq[:pos] + [uv] + seq[pos:], matrix, settings)
                    if cand.is_feasible:
                        dc = _route_cost_rs(cand, settings) - base_cost
                        if best_ins is None or dc < best_ins[0]:
                            best_ins = (dc, r_idx, pos)
            if best_ins is not None:
                _, r_idx, pos = best_ins
                rider_seqs[r_idx].insert(pos, uv)
            else:
                still_unplanned.append(uv)
        routes = [replay_route(f"R{i + 1}", seq, matrix, settings) for i, seq in enumerate(rider_seqs)]
        unplanned_visits = still_unplanned

    for uv in unplanned_visits:
        for oid in uv.order_ids:
            unassigned.append(
                UnassignedRecord(
                    order_id=oid,
                    entrance_id=uv.entrance_id,
                    reason_code="capacity_or_window_shortfall",
                    detail=(
                        f"Solver ({settings.solver_max_iterations} iter limit) could not fit visit "
                        f"{uv.visit_id} within fleet capacity and shift windows."
                    ),
                )
            )

    # Deduplicate unassigned just in case
    seen_u: set[str] = set()
    dedup_u: list[UnassignedRecord] = []
    for u in unassigned:
        if u.order_id not in seen_u:
            seen_u.add(u.order_id)
            dedup_u.append(u)

    is_feasible = all(r.is_feasible for r in routes)
    is_complete = (len(dedup_u) == 0) and is_feasible

    assigned_visits = [
        VisitGroup(
            visit_id=st.visit_id,
            entrance_id=st.entrance_id,
            lat=st.lat,
            lon=st.lon,
            order_ids=st.order_ids,
            total_weight_g=st.visit_weight_g,
            service_duration_s=st.service_end_s - st.service_start_s,
            earliest_start_s=st.earliest_start_s,
            latest_start_s=st.latest_start_s,
            effective_window_end_s=st.effective_window_end_s,
            entry_time_saved_s=st.entry_time_saved_s,
        )
        for r in routes
        for st in r.stops
    ]

    plan = PlanResult(
        plan_name=plan_name,  # type: ignore[arg-type]
        label=label,
        routes=routes,
        visits=assigned_visits,
        unassigned=dedup_u,
        is_complete=is_complete,
        is_feasible=is_feasible,
        status_note="All orders served feasibly." if is_complete else f"Partial feasible plan: {len(dedup_u)} unassigned.",
        runtime_ms=(time.perf_counter() - t0) * 1000.0,
        solver_status=solver_status,
        rejected_merges=rejected_merges or [],
    )
    plan.parcel_risks = rescore_plan_risks(plan, order_map, risk_bundle, slot_cache=slot_cache)
    return plan


def run_plan_b(
    orders: list[Order],
    matrix: TravelMatrix,
    settings: ScenarioSettings,
    risk_bundle: RiskModelBundle | None = None,
    slot_cache: dict[str, dict[SlotName, tuple[float, tuple[str, ...]]]] | None = None,
) -> PlanResult:
    """Plan B: PyVRP on individual orders (one parcel per visit)."""
    visits = make_singleton_visits(orders, settings)
    return _solve_to_plan(
        plan_name="B",
        label="Plan B · PyVRP individual visits",
        orders=orders,
        visits=visits,
        matrix=matrix,
        settings=settings,
        risk_bundle=risk_bundle,
        slot_cache=slot_cache,
    )


def run_plan_c(
    orders: list[Order],
    matrix: TravelMatrix,
    settings: ScenarioSettings,
    risk_bundle: RiskModelBundle | None = None,
    slot_cache: dict[str, dict[SlotName, tuple[float, tuple[str, ...]]]] | None = None,
) -> PlanResult:
    """Plan C: PyVRP on compatible shared-entrance visits with split-and-retry."""
    visits, rejected_merges = build_compatible_visits(orders, settings)
    return _solve_to_plan(
        plan_name="C",
        label="Plan C · PyVRP grouped visits",
        orders=orders,
        visits=visits,
        matrix=matrix,
        settings=settings,
        risk_bundle=risk_bundle,
        rejected_merges=rejected_merges,
        allow_split_retry=True,
        slot_cache=slot_cache,
    )


def _route_to_visit_groups(route: RiderRoute) -> list[VisitGroup]:
    return [
        VisitGroup(
            visit_id=st.visit_id,
            entrance_id=st.entrance_id,
            lat=st.lat,
            lon=st.lon,
            order_ids=st.order_ids,
            total_weight_g=st.visit_weight_g,
            service_duration_s=st.service_end_s - st.service_start_s,
            earliest_start_s=st.earliest_start_s,
            latest_start_s=st.latest_start_s,
            effective_window_end_s=st.effective_window_end_s,
            entry_time_saved_s=st.entry_time_saved_s,
        )
        for st in route.stops
    ]


def _constrain_visit_to_slot(visit: VisitGroup, slot: SlotName) -> VisitGroup | None:
    s_lo, s_hi = slot_bounds(slot)
    new_earliest = max(visit.earliest_start_s, s_lo)
    new_latest = min(visit.latest_start_s, s_hi)
    if new_earliest > new_latest:
        return None
    return replace(
        visit,
        earliest_start_s=new_earliest,
        latest_start_s=new_latest,
        effective_window_end_s=min(visit.effective_window_end_s, new_latest + visit.service_duration_s),
    )


def _build_visit_from_orders(
    group_orders: list[Order],
    visit_id: str,
    settings: ScenarioSettings,
) -> VisitGroup:
    svc_s = (settings.entry_service_min + settings.per_parcel_service_min * len(group_orders)) * 60
    earliest = max(o.effective_start_s for o in group_orders)
    eff_end = min(o.effective_end_s for o in group_orders)
    return VisitGroup(
        visit_id=visit_id,
        entrance_id=group_orders[0].entrance_id,
        lat=group_orders[0].lat,
        lon=group_orders[0].lon,
        order_ids=tuple(o.order_id for o in group_orders),
        total_weight_g=sum(o.weight_g for o in group_orders),
        service_duration_s=svc_s,
        earliest_start_s=earliest,
        latest_start_s=eff_end - svc_s,
        effective_window_end_s=eff_end,
        entry_time_saved_s=max(0, (len(group_orders) - 1) * settings.entry_service_min * 60),
    )


def _total_plan_cost_for_routes(
    routes: list[RiderRoute],
    order_map: dict[str, Order],
    risk_bundle: RiskModelBundle,
    settings: ScenarioSettings,
    contact_count: int,
    slot_cache: dict[str, dict[SlotName, tuple[float, tuple[str, ...]]]],
) -> tuple[float, dict[str, ParcelRisk]]:
    total_dist_m = sum(r.total_distance_m for r in routes)
    total_paid_s = sum(r.total_paid_s for r in routes)
    risks: dict[str, ParcelRisk] = {}
    expected_failures = 0.0
    for r in routes:
        for st in r.stops:
            eta_slot = slot_for_time(st.service_start_s)
            for oid in st.order_ids:
                if oid in slot_cache:
                    prob, factors = slot_cache[oid][eta_slot]
                    pr = ParcelRisk(
                        order_id=oid,
                        slot=eta_slot,
                        failure_prob=prob,
                        model_version=risk_bundle.model_version,
                        top_factors=factors,
                        slot_probs={s: slot_cache[oid][s][0] for s in SLOTS},
                    )
                else:
                    pr = risk_bundle.score_order_at_eta(order_map[oid], st.service_start_s)
                risks[oid] = pr
                expected_failures += pr.failure_prob

    labour_rs = compute_plan_cost_labour(total_paid_s / 60.0, settings)
    total_rs = (
        (total_dist_m / 1000.0) * settings.travel_rate_per_km
        + labour_rs
        + expected_failures * settings.retry_cost_rs
        + contact_count * settings.contact_cost_rs
    )
    return total_rs, risks


def compute_plan_cost_labour(total_paid_min: float, settings: ScenarioSettings) -> float:
    from raahi.costs import compute_labour_cost_rs

    return compute_labour_cost_rs(total_paid_min, settings)


def run_plan_d(
    plan_c: PlanResult,
    orders: list[Order],
    matrix: TravelMatrix,
    settings: ScenarioSettings,
    risk_bundle: RiskModelBundle | None,
    contact_count: int = 0,
    max_candidates: int = 15,
    max_evaluations: int = 300,
    slot_cache: dict[str, dict[SlotName, tuple[float, tuple[str, ...]]]] | None = None,
    allow_parcel_split: bool = True,
) -> PlanResult:
    """Plan D: Start from Plan C and evaluate constrained slot windows, feasible reinsertions,
    and optional parcel-level splitting for high-risk parcels inside shared visits.
    Retains a move only if fully feasible, equal coverage, and strictly cheaper in expected total cost.
    Keeps Plan C if C wins or risk is unavailable.
    """
    t0 = time.perf_counter()
    order_map = {o.order_id: o for o in orders}

    if risk_bundle is None or not risk_bundle.available:
        return PlanResult(
            plan_name="D",
            label="Plan D · Risk-aware rescheduling (fallback to C)",
            routes=list(plan_c.routes),
            visits=list(plan_c.visits),
            unassigned=list(plan_c.unassigned),
            is_complete=plan_c.is_complete,
            is_feasible=plan_c.is_feasible,
            status_note="Risk model unavailable; routing-only Plan C retained.",
            runtime_ms=(time.perf_counter() - t0) * 1000.0,
            parcel_risks={},
            solver_status="risk_unavailable_kept_c",
            rejected_merges=list(plan_c.rejected_merges),
        )

    cache = slot_cache if slot_cache is not None else risk_bundle.precompute_slot_scores(orders)
    cur_routes = list(plan_c.routes)
    cur_seqs: list[list[VisitGroup]] = [_route_to_visit_groups(r) for r in cur_routes]
    cur_cost, cur_risks = _total_plan_cost_for_routes(
        cur_routes, order_map, risk_bundle, settings, contact_count, cache
    )

    evals_used = 0
    accepted_moves = 0
    accepted_splits = 0

    for _pass in range(2):
        # 1. Rank whole-visit slot shift candidates AND individual parcel-level split candidates
        # Tuple: (potential_gain, move_kind, src_r, src_idx, orig_v, split_oid_or_None, alt_slots)
        candidates: list[tuple[float, str, int, int, VisitGroup, str | None, list[SlotName]]] = []
        for r_idx, route in enumerate(cur_routes):
            for s_idx, stop in enumerate(route.stops):
                v = cur_seqs[r_idx][s_idx]
                cur_slot = stop.eta_slot
                cur_retry_rs = sum(cur_risks[oid].failure_prob for oid in v.order_ids) * settings.retry_cost_rs

                better_slots: list[tuple[float, SlotName]] = []
                for alt_slot in SLOTS:
                    if alt_slot == cur_slot:
                        continue
                    if _constrain_visit_to_slot(v, alt_slot) is None:
                        continue
                    alt_retry_rs = (
                        sum(cache[oid][alt_slot][0] for oid in v.order_ids)
                        * settings.retry_cost_rs
                    )
                    gain = cur_retry_rs - alt_retry_rs
                    if gain > 0.01:
                        better_slots.append((gain, alt_slot))

                if better_slots:
                    better_slots.sort(reverse=True)
                    candidates.append(("whole" and better_slots[0][0], "whole", r_idx, s_idx, v, None, [s for _, s in better_slots]))  # type: ignore[arg-type]

                if allow_parcel_split and len(v.order_ids) >= 2:
                    for oid in v.order_ids:
                        p_order = order_map[oid]
                        p_cur_retry = cur_risks[oid].failure_prob * settings.retry_cost_rs
                        p_singleton = _build_visit_from_orders([p_order], f"V_{oid}", settings)
                        p_better: list[tuple[float, SlotName]] = []
                        for alt_slot in SLOTS:
                            if alt_slot == cur_slot:
                                continue
                            if _constrain_visit_to_slot(p_singleton, alt_slot) is None:
                                continue
                            p_alt_retry = cache[oid][alt_slot][0] * settings.retry_cost_rs
                            p_gain = p_cur_retry - p_alt_retry
                            if p_gain > 0.01:
                                p_better.append((p_gain, alt_slot))
                        if p_better:
                            p_better.sort(reverse=True)
                            candidates.append((p_better[0][0], "split", r_idx, s_idx, v, oid, [s for _, s in p_better]))

        candidates.sort(key=lambda x: x[0], reverse=True)
        candidates = candidates[:max_candidates]

        improved_this_pass = False
        for _, kind, src_r, src_idx, orig_v, split_oid, alt_slots in candidates:
            if evals_used >= max_evaluations:
                break
            if src_idx >= len(cur_seqs[src_r]) or cur_seqs[src_r][src_idx].visit_id != orig_v.visit_id:
                continue

            best_move: tuple[float, list[RiderRoute], list[list[VisitGroup]], dict[str, ParcelRisk]] | None = None

            if kind == "whole":
                for alt_slot in alt_slots:
                    constrained_v = _constrain_visit_to_slot(orig_v, alt_slot)
                    if constrained_v is None:
                        continue

                    for dst_r in range(settings.num_riders):
                        if dst_r != src_r:
                            dst_load = sum(x.total_weight_g for x in cur_seqs[dst_r])
                            if dst_load + constrained_v.total_weight_g > settings.rider_capacity_g:
                                continue

                        base_dst_seq = [x for i, x in enumerate(cur_seqs[dst_r]) if not (dst_r == src_r and i == src_idx)]
                        src_without = (
                            base_dst_seq
                            if dst_r == src_r
                            else [x for i, x in enumerate(cur_seqs[src_r]) if i != src_idx]
                        )

                        if dst_r != src_r:
                            replayed_src = replay_route(f"R{src_r + 1}", src_without, matrix, settings)
                            if not replayed_src.is_feasible:
                                continue
                        else:
                            replayed_src = None

                        for ins_pos in range(len(base_dst_seq) + 1):
                            if evals_used >= max_evaluations:
                                break
                            evals_used += 1
                            new_dst_seq = base_dst_seq[:ins_pos] + [constrained_v] + base_dst_seq[ins_pos:]
                            replayed_dst = replay_route(f"R{dst_r + 1}", new_dst_seq, matrix, settings)
                            if not replayed_dst.is_feasible:
                                continue

                            cand_routes = list(cur_routes)
                            cand_seqs = [list(s) for s in cur_seqs]
                            if dst_r == src_r:
                                cand_routes[dst_r] = replayed_dst
                                cand_seqs[dst_r] = new_dst_seq
                            else:
                                cand_routes[src_r] = replayed_src  # type: ignore[assignment]
                                cand_seqs[src_r] = src_without
                                cand_routes[dst_r] = replayed_dst
                                cand_seqs[dst_r] = new_dst_seq

                            cand_cost, cand_risks = _total_plan_cost_for_routes(
                                cand_routes, order_map, risk_bundle, settings, contact_count, cache
                            )
                            if cand_cost < cur_cost - 1e-6:
                                if best_move is None or cand_cost < best_move[0]:
                                    best_move = (cand_cost, cand_routes, cand_seqs, cand_risks)

            elif kind == "split" and split_oid is not None:
                rem_orders = [order_map[o_id] for o_id in orig_v.order_ids if o_id != split_oid]
                rem_vid = f"V_{rem_orders[0].order_id}" if len(rem_orders) == 1 else f"{orig_v.visit_id}_rem"
                rem_visit = _build_visit_from_orders(rem_orders, rem_vid, settings)
                if rem_visit.earliest_start_s > rem_visit.latest_start_s:
                    continue
                split_base = _build_visit_from_orders([order_map[split_oid]], f"V_{split_oid}", settings)

                src_with_rem = [
                    rem_visit if i == src_idx else x
                    for i, x in enumerate(cur_seqs[src_r])
                ]
                replayed_src_rem = replay_route(f"R{src_r + 1}", src_with_rem, matrix, settings)
                if not replayed_src_rem.is_feasible:
                    continue

                for alt_slot in alt_slots:
                    constrained_split = _constrain_visit_to_slot(split_base, alt_slot)
                    if constrained_split is None:
                        continue
                    for dst_r in range(settings.num_riders):
                        if dst_r != src_r:
                            dst_load = sum(x.total_weight_g for x in cur_seqs[dst_r])
                            if dst_load + constrained_split.total_weight_g > settings.rider_capacity_g:
                                continue
                            base_dst_seq = list(cur_seqs[dst_r])
                        else:
                            base_dst_seq = list(src_with_rem)

                        for ins_pos in range(len(base_dst_seq) + 1):
                            if evals_used >= max_evaluations:
                                break
                            evals_used += 1
                            new_dst_seq = base_dst_seq[:ins_pos] + [constrained_split] + base_dst_seq[ins_pos:]
                            replayed_dst = replay_route(f"R{dst_r + 1}", new_dst_seq, matrix, settings)
                            if not replayed_dst.is_feasible:
                                continue

                            cand_routes = list(cur_routes)
                            cand_seqs = [list(s) for s in cur_seqs]
                            if dst_r == src_r:
                                cand_routes[dst_r] = replayed_dst
                                cand_seqs[dst_r] = new_dst_seq
                            else:
                                cand_routes[src_r] = replayed_src_rem
                                cand_seqs[src_r] = src_with_rem
                                cand_routes[dst_r] = replayed_dst
                                cand_seqs[dst_r] = new_dst_seq

                            cand_cost, cand_risks = _total_plan_cost_for_routes(
                                cand_routes, order_map, risk_bundle, settings, contact_count, cache
                            )
                            if cand_cost < cur_cost - 1e-6:
                                if best_move is None or cand_cost < best_move[0]:
                                    best_move = (cand_cost, cand_routes, cand_seqs, cand_risks)

            if best_move is not None:
                cur_cost, cur_routes, cur_seqs, cur_risks = best_move
                accepted_moves += 1
                if kind == "split":
                    accepted_splits += 1
                improved_this_pass = True

        if not improved_this_pass:
            break

    final_visits = [v for seq in cur_seqs for v in seq]
    is_feasible = all(r.is_feasible for r in cur_routes)
    is_complete = (len(plan_c.unassigned) == 0) and is_feasible

    note = (
        f"Accepted {accepted_moves} risk-reducing move(s) ({accepted_splits} parcel split(s), {evals_used} evaluations)."
        if accepted_moves > 0
        else f"Retained Plan C schedule ({evals_used} evaluations; no cheaper feasible slot shift found)."
    )

    return PlanResult(
        plan_name="D",
        label="Plan D · Risk-aware rescheduling",
        routes=cur_routes,
        visits=final_visits,
        unassigned=list(plan_c.unassigned),
        is_complete=is_complete,
        is_feasible=is_feasible,
        status_note=note,
        runtime_ms=(time.perf_counter() - t0) * 1000.0,
        parcel_risks=cur_risks,
        solver_status="improved_c" if accepted_moves > 0 else "kept_c",
        rejected_merges=list(plan_c.rejected_merges),
    )


@dataclass(frozen=True)
class ReviewQueueItem:
    """Actionable review entry for dispatcher inspection and simulated confirmation."""

    order_id: str
    entrance_id: str
    rider_id: str
    visit_id: str
    current_eta_ist: str
    current_slot: SlotName
    current_prob: float
    suggested_slot: SlotName | None
    suggested_window_ist: str
    suggested_prob: float
    avoidable_retry_rs: float
    estimated_route_delta_rs: float | None
    fit_status: str
    fit_reason: str
    top_factors: tuple[str, ...]
    confirmed: bool
    alternatives: tuple[dict, ...] = ()


def build_review_queue(
    plan: PlanResult,
    orders: list[Order],
    risk_bundle: RiskModelBundle | None,
    matrix: TravelMatrix,
    settings: ScenarioSettings,
) -> list[ReviewQueueItem]:
    """Build dispatcher review queue sorted by expected avoidable retry cost."""
    if risk_bundle is None or not risk_bundle.available:
        return []

    order_map = {o.order_id: o for o in orders}
    cache = risk_bundle.precompute_slot_scores(orders)
    items: list[ReviewQueueItem] = []

    for r_idx, route in enumerate(plan.routes):
        for s_idx, stop in enumerate(route.stops):
            v = _route_to_visit_groups(route)[s_idx]
            for oid in stop.order_ids:
                order = order_map[oid]
                pr = plan.parcel_risks.get(oid) or risk_bundle.score_order_at_eta(order, stop.service_start_s)
                cur_slot = pr.slot
                cur_prob = pr.failure_prob

                # Check best feasible alternative slot inside the parcel's promised/effective window
                options: list[tuple[float, SlotName, float, int, int]] = []
                for alt_slot in SLOTS:
                    if alt_slot == cur_slot:
                        continue
                    s_lo, s_hi = slot_bounds(alt_slot)
                    eff_lo = max(order.effective_start_s, s_lo)
                    eff_hi = min(order.effective_end_s, s_hi + 1, settings.shift_end_s)  # slot_bounds hi is 11:59:59 / 15:59:59 / 23:59:59
                    svc_s = (settings.entry_service_min + settings.per_parcel_service_min) * 60
                    if eff_lo > eff_hi - svc_s:
                        continue
                    alt_prob = cache[oid][alt_slot][0] if oid in cache else risk_bundle.score_order_slot(order, alt_slot)[0]
                    saving = (cur_prob - alt_prob) * settings.retry_cost_rs
                    if saving > 0.01:
                        options.append((saving, alt_slot, alt_prob, eff_lo, eff_hi))

                if order.has_confirmation or not options:
                    # Still include high-risk orders above threshold so dispatcher sees why no better slot exists
                    if order.has_confirmation or cur_prob >= settings.review_threshold:
                        items.append(
                            ReviewQueueItem(
                                order_id=oid,
                                entrance_id=order.entrance_id,
                                rider_id=route.rider_id,
                                visit_id=stop.visit_id,
                                current_eta_ist=seconds_to_ist(stop.service_start_s),
                                current_slot=cur_slot,
                                current_prob=cur_prob,
                                suggested_slot=None,
                                suggested_window_ist="—",
                                suggested_prob=cur_prob,
                                avoidable_retry_rs=0.0,
                                estimated_route_delta_rs=None,
                                fit_status="no_better_slot",
                                fit_reason=("Customer confirmed this delivery window."
                                            if order.has_confirmation else
                                            "No other slot inside the promised window has lower predicted failure risk."),
                                top_factors=pr.top_factors,
                                confirmed=order.has_confirmation,
                            )
                        )
                    continue

                candidates = []
                for option in options:
                    avoidable_rs, sug_slot, sug_prob, win_lo, win_hi = option
                    # Test whether tightening this stop's visit to sug_slot fits in route
                    constrained = _constrain_visit_to_slot(v, sug_slot)
                    if constrained is not None:
                        latest = min(constrained.latest_start_s, win_hi - constrained.service_duration_s)
                        constrained = (replace(constrained, latest_start_s=latest)
                                       if latest >= constrained.earliest_start_s else None)
                    fit_status = "fits_route"
                    fit_reason = "Fits within current rider route or reinsertion."
                    route_delta_rs: float | None = None

                    if constrained is None:
                        fit_status = "blocked_by_group_window"
                        fit_reason = (
                            f"Shared visit {v.visit_id} cannot shift to {sug_slot} without splitting from co-grouped parcels."
                        )
                    else:
                        seq = _route_to_visit_groups(route)
                        base_cost = _route_cost_rs(route, settings)
                        best_delta: float | None = None
                        for pos in range(len(seq)):
                            base_without = [x for i, x in enumerate(seq) if i != s_idx]
                            ins_seq = base_without[:pos] + [constrained] + base_without[pos:]
                            rep = replay_route(route.rider_id, ins_seq, matrix, settings)
                            if rep.is_feasible:
                                d_rs = _route_cost_rs(rep, settings) - base_cost
                                if best_delta is None or d_rs < best_delta:
                                    best_delta = d_rs
                        if best_delta is not None:
                            route_delta_rs = best_delta
                            fit_reason = (
                                f"Fits in {route.rider_id} route (route cost change {best_delta:+.2f} ₹)."
                            )
                        else:
                            fit_status = "route_conflict"
                            fit_reason = (
                                f"Moving {v.visit_id} to {sug_slot} violates downstream windows or shift return on {route.rider_id}."
                            )

                    candidates.append(
                        ReviewQueueItem(
                            order_id=oid,
                            entrance_id=order.entrance_id,
                            rider_id=route.rider_id,
                            visit_id=stop.visit_id,
                            current_eta_ist=seconds_to_ist(stop.service_start_s),
                            current_slot=cur_slot,
                            current_prob=cur_prob,
                            suggested_slot=sug_slot,
                            suggested_window_ist=f"{seconds_to_ist(win_lo)}–{seconds_to_ist(min(win_hi, settings.shift_end_s))}",
                            suggested_prob=sug_prob,
                            avoidable_retry_rs=avoidable_rs,
                            estimated_route_delta_rs=route_delta_rs,
                            fit_status=fit_status,
                            fit_reason=fit_reason,
                            top_factors=pr.top_factors,
                            confirmed=order.has_confirmation,
                        )
                    )

                # Prefer a feasible move even when a blocked slot has lower risk.
                candidates.sort(key=lambda item: (
                    item.fit_status != "fits_route", -item.avoidable_retry_rs,
                    item.estimated_route_delta_rs or 0,
                ))
                alternatives = tuple({
                    "slot": item.suggested_slot, "window": item.suggested_window_ist,
                    "probability": item.suggested_prob, "status": item.fit_status,
                    "reason": item.fit_reason,
                } for item in candidates)
                items.append(replace(candidates[0], alternatives=alternatives))

    items.sort(key=lambda x: (x.avoidable_retry_rs, x.current_prob), reverse=True)
    return items


def run_all_plans(
    orders: list[Order],
    matrix: TravelMatrix,
    settings: ScenarioSettings,
    risk_bundle: RiskModelBundle | None,
    contact_count: int = 0,
) -> dict[str, PlanResult]:
    """Run Plans A, B, C, and D on identical orders, matrix, settings, and contact count."""
    slot_cache = (
        risk_bundle.precompute_slot_scores(orders)
        if risk_bundle is not None and risk_bundle.available
        else None
    )
    plan_a = run_plan_a(orders, matrix, settings, risk_bundle=risk_bundle, slot_cache=slot_cache)
    plan_b = run_plan_b(orders, matrix, settings, risk_bundle=risk_bundle, slot_cache=slot_cache)
    plan_c = run_plan_c(orders, matrix, settings, risk_bundle=risk_bundle, slot_cache=slot_cache)
    plan_d = run_plan_d(
        plan_c,
        orders,
        matrix,
        settings,
        risk_bundle=risk_bundle,
        contact_count=contact_count,
        slot_cache=slot_cache,
    )
    for p in (plan_a, plan_b, plan_c, plan_d):
        cov_errs = verify_plan_coverage(p, orders)
        if cov_errs:
            p.is_feasible = False
            p.is_complete = False
            p.status_note = "Verification error: " + "; ".join(cov_errs)
    return {"A": plan_a, "B": plan_b, "C": plan_c, "D": plan_d}

