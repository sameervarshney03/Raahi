"""Evaluate all locally available Amazon model-apply routes and save aggregate evidence."""
from pathlib import Path
import argparse
import json
import sys
import time
import statistics
import hashlib

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from raahi.amazon_routing import (benchmark_route, summarize, pairwise, prepare, create_visits, solve_sequence, evaluate_sequence)

def main(root, out, checkpoint=False, start=1, end=13, aggregate=False):
    paths = {k:root / "model_apply_inputs" / f"new_{k}.json" for k in ("route_data","package_data","travel_times")}
    paths["actual_sequences"] = root / "model_score_inputs" / "new_actual_sequences.json"
    inputs = {k:json.loads(p.read_text(encoding="utf8")) for k,p in paths.items()}
    routes, packages, travel, actual = (inputs[k] for k in ("route_data","package_data","travel_times","actual_sequences"))
    if not set(routes) == set(packages) == set(travel) == set(actual):
        raise ValueError("Route sets differ; no silent exclusion.")
    source_hash = {k:hashlib.sha256(p.read_bytes()).hexdigest() for k,p in paths.items()}
    rows = []
    checkpoint_dir = out.parent / "checkpoints"
    if checkpoint or aggregate:
        checkpoint_dir.mkdir(parents=True, exist_ok=True)
    for i, rid in enumerate(sorted(routes), 1):
        if checkpoint and not start <= i <= end:
            continue
        path = checkpoint_dir / f"route_{i:02d}.json"
        if aggregate:
            saved = json.loads(path.read_text(encoding="utf8"))
            if saved["source_sha256"] != source_hash or saved["row"]["sample"] != i:
                raise ValueError("Checkpoint mismatch.")
            row = saved["row"]
        else:
            row = benchmark_route(routes[rid], packages[rid], travel[rid], actual[rid])
            row["sample"] = i
            if checkpoint:
                path.write_text(json.dumps({"source_sha256":source_hash,"row":row},allow_nan=False),encoding="utf8")
        rows.append(row)
        print(i, row["city"], row["stops"], round(row["methods"]["recorded"]["travel_s"]), round(row["methods"]["raahi"]["travel_s"]), row["constrained"]["available"], flush=True)
    if checkpoint:
        return
    constrained = [{"methods":r["constrained"]["methods"]} for r in rows if r["constrained"]["available"]]
    by_city = {city:summarize([r for r in rows if r["city"]==city]) for city in sorted({r["city"] for r in rows})}
    # Nested subsets selected deterministically by stop identifier, never outcome/order.
    rid = max(sorted(routes), key=lambda k:len(routes[k]["stops"]))
    matrix, settings = prepare(routes[rid], travel[rid])
    visits = create_visits(routes[rid], packages[rid], matrix)
    scaling = []
    for n in sorted({min(n,len(visits)) for n in (50,100,150,200)}):
        sample = visits[:n]
        runs = []
        for _ in range(3):
            seq, ms, status, missed = solve_sequence(sample,matrix,settings)
            result=evaluate_sequence(seq,sample,matrix,settings,travel[rid],ms)
            runs.append(result)
        scaling.append(dict(stops=n,median_runtime_ms=statistics.median(r["runtime_ms"] for r in runs),
                            min_runtime_ms=min(r["runtime_ms"] for r in runs),max_runtime_ms=max(r["runtime_ms"] for r in runs),
                            complete_runs=sum(r["feasible"] for r in runs),runs=3))
        print("scale", scaling[-1],flush=True)
    report=dict(schema_version=1,dataset="Amazon Last Mile Routing Research Challenge 2021",
        cohort="All locally available model-apply routes with supplied travel-time matrices", route_count=len(rows),
        stops=sum(r["stops"] for r in rows), parcels=sum(r["parcels"] for r in rows), rows=rows,
        overall=summarize(rows), by_city=by_city, constrained=summarize(constrained), constrained_pairwise=pairwise(constrained), constrained_unavailable=len(rows)-len(constrained),
        scaling=scaling, solver_iterations=350, solver_seed=42, nonzero_source_diagonal=sum(r["nonzero_source_diagonal"] for r in rows), duplicate_parcel_routes=sum(r["methods"]["recorded"]["duplicate_parcel_violations"]>0 for r in rows),
        source_sha256=source_hash,
        notes=["One vehicle, identical station and dropoff stops, depot return included. No use of actual sequence by solver.",
            "Primary test relaxes service, time windows and capacity; not operationally feasible delivery plans.",
            "Nonzero source diagonal entries normalized to zero for solver; self travel never counted.",
            "Travel matrix represents Amazon-supplied estimates, not measured GPS journey time. Distances are geodesic, not road mileage.",
            "Sensitivity intersects package windows, sums rounded-up service and fixes recorded departure for replay; 48-hour bound, no actual shift/capacity validation.",
            "Only complete, independently replay-feasible routes enter each paired comparison; no savings based on partial routes. Duplicate source parcel IDs invalidate route replay.",
            "Four-city local subset, not representative of Amazon or India. No actual fuel, emissions, wages or savings measured."])
    out.parent.mkdir(parents=True,exist_ok=True)
    out.write_text(json.dumps(report,indent=2,allow_nan=False),encoding="utf8")
    print("OVERALL",json.dumps(report["overall"]),flush=True)
    print("CONSTRAINED",json.dumps(report["constrained"]),flush=True)

if __name__ == "__main__":
    p=argparse.ArgumentParser()
    p.add_argument("--source",required=True,type=Path);p.add_argument("--out",required=True,type=Path)
    p.add_argument("--checkpoint",action="store_true");p.add_argument("--start",type=int,default=1);p.add_argument("--end",type=int,default=13);p.add_argument("--aggregate",action="store_true")
    a=p.parse_args();main(a.source,a.out,a.checkpoint,a.start,a.end,a.aggregate)
