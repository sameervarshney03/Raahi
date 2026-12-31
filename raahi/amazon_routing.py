"""Offline matched-route evaluation using Amazon's supplied directed travel times.

The production solver and replay are reused, with a single vehicle and a
travel-time objective; no synthetic customer attributes, risk, or cost in scoring.
"""
from __future__ import annotations

import datetime as dt
import math
import time
from dataclasses import replace
from typing import Any

from raahi.models import ScenarioSettings, TravelMatrix, VisitGroup
from raahi.planning import _solve_visits_with_pyvrp
from raahi.replay import replay_route
from raahi.travel import haversine_metres, validate_travel_matrix

HORIZON = 48 * 3600
CITIES = {"DBO": "Boston", "DCH": "Chicago", "DLA": "Los Angeles", "DSE": "Seattle", "DAU": "Austin"}
METHODS = ("recorded", "nearest", "raahi")


def finite_nonnegative(x: Any) -> bool:
    return isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x) and x >= 0


def prepare(route, travel):
    stops = route["stops"]
    depots = [k for k, v in stops.items() if v["type"] == "Station"]
    if len(depots) != 1 or any(v["type"] not in {"Station", "Dropoff"} for v in stops.values()):
        raise ValueError("Expected exactly one station and dropoffs.")
    depot = depots[0]
    ids = [depot] + sorted(set(stops) - {depot})
    if len(ids) < 2 or set(travel) != set(ids) or any(set(travel[i]) != set(ids) for i in ids):
        raise ValueError("Incomplete directed matrix.")
    if any(not finite_nonnegative(travel[i][j]) for i in ids for j in ids):
        raise ValueError("Invalid travel times.")
    coords = {k: (float(stops[k]["lat"]), float(stops[k]["lng"])) for k in ids}
    if any(not (-90 <= a <= 90 and -180 <= b <= 180) for a, b in coords.values()):
        raise ValueError("Invalid coordinates.")
    distances = [[round(haversine_metres(*coords[i], *coords[j])) for j in ids] for i in ids]
    times = [[0 if i == j else math.ceil(travel[i][j]) for j in ids] for i in ids]
    matrix = TravelMatrix(ids, coords, distances, times, "Amazon supplied travel-time estimates; geodesic distance", "research", "m/s", route["date_YYYY_MM_DD"])
    if validate_travel_matrix(matrix):
        raise ValueError("Unusable matrix.")
    settings = ScenarioSettings(depot_id=depot, depot_lat=coords[depot][0], depot_lon=coords[depot][1],
        num_riders=1, rider_capacity_g=1, shift_start_s=0, shift_end_s=HORIZON,
        travel_rate_per_km=0, labour_rate_per_min=1, solver_max_iterations=350, solver_seed=42)
    return matrix, settings


def recorded_sequence(actual, ids):
    ranks = actual["actual"]
    if set(ranks) != set(ids) or any(type(v) is not int for v in ranks.values()) or set(ranks.values()) != set(range(len(ids))):
        raise ValueError("Recorded sequence is not a permutation.")
    seq = sorted(ranks, key=ranks.get)
    if seq[0] != ids[0]:
        raise ValueError("Recorded route does not start at station.")
    return seq[1:]


def nearest_sequence(ids, travel):
    cur = ids[0]
    remaining = set(ids[1:])
    seq = []
    while remaining:
        nxt = min(remaining, key=lambda k: (travel[cur][k], k))
        remaining.remove(nxt)
        seq.append(nxt)
        cur = nxt
    return seq


def create_visits(route, packages, matrix, constrained=False):
    """One visit per original stop, with conservative stop window intersection.

    The unconstrained comparison fixes coverage and vehicle count only. The
    constrained sensitivity uses sum of planned parcel service and full service
    inside every specified window, relative to the recorded departure.
    """
    if set(packages) != set(matrix.location_ids):
        raise ValueError("Package/stop mismatch.")
    departure = dt.datetime.fromisoformat(route["date_YYYY_MM_DD"] + "T" + route["departure_time_utc"])
    result = []
    for stop in matrix.location_ids[1:]:
        parcels = packages[stop]
        if not parcels:
            raise ValueError("Dropoff without parcels.")
        earliest, end, service = 0, HORIZON, 0
        if constrained:
            for pkg in parcels.values():
                s = pkg["planned_service_time_seconds"]
                if not finite_nonnegative(s):
                    raise ValueError("Missing planned service.")
                service += math.ceil(s)
                window = pkg["time_window"]
                a, b = window["start_time_utc"], window["end_time_utc"]
                if isinstance(a, str) != isinstance(b, str):
                    raise ValueError("Partial window.")
                if isinstance(a, str):
                    earliest = max(earliest, math.ceil((dt.datetime.fromisoformat(a)-departure).total_seconds()))
                    end = min(end, math.floor((dt.datetime.fromisoformat(b)-departure).total_seconds()))
                elif not (a is None or isinstance(a, float) and math.isnan(a)) or not (b is None or isinstance(b, float) and math.isnan(b)):
                    raise ValueError("Invalid window.")
        lat, lon = matrix.coords[stop]
        result.append(VisitGroup(stop, stop, lat, lon, tuple(sorted(parcels)), 0, service, earliest, end-service, end, 0))
    return result


def solve_sequence(visits, matrix, settings):
    """Call Raahi's existing production PyVRP solver, then verify coverage."""
    start = time.perf_counter()
    routes, unplanned, status = _solve_visits_with_pyvrp(visits, matrix, settings)
    elapsed = (time.perf_counter()-start)*1000
    seq = [s.entrance_id for r in routes for s in r.stops]
    return seq, elapsed, status, len(unplanned)


def evaluate_sequence(seq, visits, matrix, settings, raw_times, runtime_ms=None):
    by_id = {v.entrance_id: v for v in visits}
    if len(seq) != len(set(seq)) or not set(seq) <= set(by_id):
        raise ValueError("Duplicate or unknown stop.")
    r = replay_route("research", [by_id[i] for i in seq], matrix, settings, departure_s=0)
    full = len(seq) == len(visits)
    path = [settings.depot_id, *seq, settings.depot_id]
    # Original decimal source times, not rounded solver seconds.
    travel_s = sum(raw_times[a][b] for a,b in zip(path,path[1:]) if a != b)
    dist_km = sum(haversine_metres(*matrix.coords[a], *matrix.coords[b]) for a,b in zip(path,path[1:]))/1000
    return dict(stops_served=len(seq), parcels_served=sum(len(by_id[i].order_ids) for i in seq),
        complete=full, feasible=full and r.is_feasible, duplicate_parcel_violations=sum(v.startswith("Duplicate order_id") for v in r.violations), travel_s=travel_s, geodesic_km=dist_km,
        planned_elapsed_s=r.total_paid_s, planned_service_s=r.total_service_s,
        planned_wait_s=r.total_wait_s, violations=len(r.violations), runtime_ms=runtime_ms)


def benchmark_route(route, packages, travel, actual):
    matrix, settings = prepare(route, travel)
    visits = create_visits(route, packages, matrix)
    # The optimizer never sees the recorded sequence.
    n0 = time.perf_counter()
    nn = nearest_sequence(matrix.location_ids, travel)
    nn_ms = (time.perf_counter()-n0)*1000
    opt, ms, status, _ = solve_sequence(visits, matrix, settings)
    recorded = recorded_sequence(actual, matrix.location_ids)
    methods = {name: evaluate_sequence(seq, visits, matrix, settings, travel, runtime)
        for name, seq, runtime in (("recorded", recorded, None), ("nearest", nn, nn_ms), ("raahi", opt, ms))}
    constraint = {}
    try:
        cv = create_visits(route, packages, matrix, constrained=True)
        # Invalid intersections cannot be represented by the solver.
        if any(v.earliest_start_s > v.latest_start_s for v in cv):
            raise ValueError("Incompatible window intersection or expired window.")
        cs, cms, cstatus, _ = solve_sequence(cv, matrix, settings)
        constraint = {"available": True, "solver_status": cstatus, "methods": {
            name: evaluate_sequence(seq, cv, matrix, settings, travel, runtime)
            for name, seq, runtime in (("recorded", recorded, None), ("nearest", nn, nn_ms), ("raahi", cs, cms))}}
    except (ValueError, KeyError, TypeError) as exc:
        constraint = {"available": False, "reason": str(exc)}
    return dict(city=CITIES.get(route["station_code"][:3], "Other"), stops=len(visits),
        parcels=sum(len(v.order_ids) for v in visits), nonzero_source_diagonal=sum(travel[i][i]!=0 for i in matrix.location_ids), methods=methods, solver_status=status, constrained=constraint)


def summarize(rows, field="methods"):
    paired = [r for r in rows if all(r[field][m]["feasible"] for m in METHODS)]
    total = {m: {k:sum(r[field][m][k] for r in paired) for k in ("travel_s","geodesic_km","planned_elapsed_s")} for m in METHODS}
    result = dict(routes=len(rows), paired_routes=len(paired), paired_stops=sum(r[field]["recorded"]["stops_served"] for r in paired), paired_parcel_entries=sum(r[field]["recorded"]["parcels_served"] for r in paired), totals=total,
        feasible_routes={m:sum(r[field][m]["feasible"] for r in rows) for m in METHODS})
    for baseline in ("recorded", "nearest"):
        base=total[baseline]["travel_s"]
        result["travel_reduction_vs_"+baseline+"_pct"] = (100*(base-total["raahi"]["travel_s"])/base if base else None)
        result["wins_vs_"+baseline] = sum(r[field]["raahi"]["travel_s"] < r[field][baseline]["travel_s"] for r in paired)
    return result
def pairwise(rows, field="methods"):
    """Compare each baseline independently on complete feasible matched routes."""
    result = {}
    for baseline in ("recorded", "nearest"):
        pairs = [r[field] for r in rows if r[field][baseline]["feasible"] and r[field]["raahi"]["feasible"]]
        totals = {m:{k:sum(r[m][k] for r in pairs) for k in ("travel_s","geodesic_km","planned_elapsed_s")}
                  for m in (baseline,"raahi")}
        result[baseline] = {"routes":len(pairs),"totals":totals,
            "travel_reduction_pct":100*(1-totals["raahi"]["travel_s"]/totals[baseline]["travel_s"]) if totals[baseline]["travel_s"] else None,
            "elapsed_reduction_pct":100*(1-totals["raahi"]["planned_elapsed_s"]/totals[baseline]["planned_elapsed_s"]) if totals[baseline]["planned_elapsed_s"] else None,
            "wins":sum(r["raahi"]["travel_s"] < r[baseline]["travel_s"] for r in pairs)}
    return result
