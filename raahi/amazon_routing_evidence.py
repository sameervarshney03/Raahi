"""Serve trusted, offline, aggregate routing evidence only."""
import json
import os
from pathlib import Path
import math

from raahi.config import is_public_demo


def _numeric(x):
    return type(x) in (int,float) and math.isfinite(x)


def _validate(report):
    if report["schema_version"] != 1 or not isinstance(report["dataset"],str):
        raise ValueError("Invalid schema.")
    for key in ("route_count","stops","parcels","constrained_unavailable","duplicate_parcel_routes"):
        if type(report[key]) is not int or report[key]<0:
            raise ValueError("Invalid count.")
    for section in (report["overall"], report["constrained"], *report["by_city"].values()):
        if not all(type(section[k]) is int and section[k]>=0 for k in ("routes","paired_routes","paired_stops","paired_parcel_entries")):
            raise ValueError("Invalid summary counts.")
        if section["paired_routes"]>section["routes"]:
            raise ValueError("Invalid paired count.")
        for method in ("recorded","nearest","raahi"):
            if not all(_numeric(section["totals"][method][k]) and section["totals"][method][k]>=0 for k in ("travel_s","geodesic_km","planned_elapsed_s")):
                raise ValueError("Invalid totals.")
            if not 0<=section["feasible_routes"][method]<=section["routes"]:
                raise ValueError("Invalid coverage.")
        for base in ("recorded","nearest"):
            val=section["travel_reduction_vs_"+base+"_pct"]
            if val is not None and not _numeric(val):
                raise ValueError("Invalid reduction.")
    for baseline in ("recorded","nearest"):
        pair=report["constrained_pairwise"][baseline]
        if not 0<=pair["routes"]<=report["constrained"]["routes"] or any(pair[k] is not None and not _numeric(pair[k]) for k in ("travel_reduction_pct","elapsed_reduction_pct")):
            raise ValueError("Invalid constrained pair.")
    if not isinstance(report["notes"],list) or not all(isinstance(n,str) for n in report["notes"]):
        raise ValueError("Invalid notes.")
    for row in report["scaling"]:
        if not all(_numeric(row[k]) and row[k]>=0 for k in ("stops","median_runtime_ms","min_runtime_ms","max_runtime_ms","complete_runs","runs")) or row["complete_runs"]>row["runs"]:
            raise ValueError("Invalid scale result.")
    return {k:report[k] for k in ("dataset","cohort","route_count","stops","parcels","overall","by_city","constrained","constrained_pairwise","constrained_unavailable","duplicate_parcel_routes","scaling","notes","solver_iterations")}


def amazon_routing_evidence():
    directory=os.getenv("RAAHI_AMAZON_ROUTING_DIR")
    if not directory or is_public_demo():
        return {"available":False,"reason":"Local Phase 5 routing benchmark not configured."}
    try:
        path=Path(directory)/"amazon_routing_evaluation.json"
        if path.stat().st_size>2_000_000:
            raise ValueError("Report too large.")
        report=json.loads(path.read_text(encoding="utf8"))
        json.dumps(report, allow_nan=False)
        return {"available":True,"evaluation":_validate(report)}
    except (OSError,ValueError,TypeError,KeyError,AttributeError):
        return {"available":False,"reason":"Local routing evidence is missing or invalid."}
