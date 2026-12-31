"""Opt-in Phase 9 integration QA against local licensed fixture/evidence directories.

Run only on an isolated temporary database; emit aggregate measurements, never
parcel IDs, tracking tokens or coordinates. No external routing/network calls.
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import platform
import statistics
import tempfile
import time
from collections import Counter

from fastapi.testclient import TestClient
from backend.main import create_app

REGIONS = ("bengaluru", "bengaluru_inspired", "austin", "boston", "chicago", "los_angeles", "seattle")
PLANS = {"S1", "A", "S2", "S3", "B", "C", "D"}


def run(args):
    os.environ.update(RAAHI_PUBLIC_DEMO="0", RAAHI_PRIVATE_ACCESS="0",
        RAAHI_OFFLINE_DEMO="1", RAAHI_GPS_ENABLED="0",
        RAAHI_REGIONAL_DATA_DIR=str(args.regional.resolve()),
        RAAHI_AMAZON_RISK_DIR=str(args.risk.resolve()),
        RAAHI_AMAZON_ROUTING_DIR=str(args.routing.resolve()))
    try:
        import psutil
        rss = lambda: round(psutil.Process().memory_info().rss / 1024**2, 1)
    except ImportError:
        rss = lambda: None
    report = {"environment": {"os": platform.system(), "python": platform.python_version(),
                              "mode": "offline, in-process TestClient, single sequential run"},
              "regions": [], "api_samples_ms": {}, "initial_rss_mib": rss()}
    with tempfile.TemporaryDirectory(prefix="raahi-phase9-") as tmp:
        with TestClient(create_app(Path(tmp) / "qa.sqlite")) as client:
            def request(method, path, expected=200, payload=None, label=None):
                start = time.perf_counter()
                response = client.request(method, "/api/v1" + path, json=payload)
                elapsed = round((time.perf_counter() - start)*1000, 2)
                report["api_samples_ms"].setdefault(label or path.split("?")[0], []).append(elapsed)
                assert response.status_code == expected, (method, label or path.split("?")[0], response.status_code, expected)
                return response.json(), elapsed

            old_token = None
            prior_batch = None
            for region in args.regions:
                _, load_ms = request("POST", "/regions/"+region+"/load", label="region_load")
                health, _ = request("GET", "/health")
                sc, _ = request("GET", "/scenarios")
                comp, _ = request("GET", "/plans/compare")
                orders, _ = request("GET", "/orders?page_size=200")
                assert health["region"]["id"] == region
                bid = health["active_batch_id"]
                sid = sc["snapshot_id"]
                assert bid == sc["active_batch_id"] == comp["batch_id"] == orders["batch_id"]
                ids = {o["order_id"] for o in orders["items"]}
                assert len(ids) == len(orders["items"]) == orders["total"] == health["order_count"]
                assert set(p["plan_key"] for p in comp["plans"]) == PLANS
                plan_rows = []
                for p in comp["plans"]:
                    name = p["plan_key"]
                    result, _ = request("GET", "/riders/assignments?plan="+name)
                    assigned = [oid for rider in result["riders"] for st in rider["stops"] for oid in st["order_ids"]]
                    unassigned = [u["order_id"] for u in result["unassigned"]]
                    assert Counter(assigned+unassigned) == Counter(ids), (region, name, "parcel conservation")
                    assert len(assigned) == p["assigned_count"] and p["original_count"] == len(ids)
                    assert abs(sum(p[k] for k in ("travel_rs","labour_rs","retry_rs","contact_rs")) - p["expected_total_rs"]) <= 0.03
                    if result["is_feasible"]:
                        assert all(r["is_feasible"] and r["peak_load_g"] <= r["capacity_g"] for r in result["riders"])
                    if name == "D":
                        assert result["is_complete"] and result["is_feasible"], (region, "Plan D")
                    plan_rows.append({"plan": name, "assigned": len(assigned), "unassigned": len(unassigned),
                                      "complete": p["is_complete"], "feasible": p["is_feasible"], "solver_ms": p["runtime_ms"],
                                      "projected_cost_inr": p["expected_total_rs"]})
                for endpoint in ("/routes/geometry", "/risk/predictions", "/consolidation", "/analytics/geo",
                                 "/business/roi", "/costs/breakdown", "/snapshots", "/benchmarks/amazon-routing"):
                    request("GET", endpoint)
                ev, _ = request("GET", "/risk/amazon-evidence")
                assert ev["batch_id"] == bid
                screened = len((ev.get("screening") or {}).get("rows", []))
                assert screened == (0 if region.startswith("bengaluru") else len(ids))
                sim, _ = request("GET", "/sim/state")
                assert sim["batch_id"] == bid and sim["metrics"]["total_orders"] == len(ids)
                tokens, _ = request("GET", "/customer/tokens")
                token = tokens["tokens"][0]["token"]
                request("GET", "/customer/track/"+token, label="customer_tracking")
                if old_token and prior_batch != bid:
                    request("GET", "/customer/track/"+old_token, 404, label="stale_customer_token")
                old_token, prior_batch = token, bid
                request("POST", "/regions/not-a-region/load", 422, label="invalid_region")
                assert request("GET", "/health")[0]["active_batch_id"] == bid
                request("POST", "/alternatives/balance", 409, {"batch_id":bid,"snapshot_id":"stale",
                         "max_extra_cost_rs":100,"max_moves":1}, label="stale_preview")
                request("POST", "/disruptions/trigger", 400, {"event_type":"traffic_congestion",
                    "params":{"area":"ALL","multiplier":9,"duration_min":45}}, label="invalid_disruption")
                before, _ = request("GET", "/sim/state")
                key = "phase9-" + region
                payload = {"event_type":"traffic_congestion","params":{"area":"ALL","multiplier":1.5,"duration_min":30},"idempotency_key":key}
                tr, disruption_ms = request("POST", "/disruptions/trigger", payload=payload, label="traffic_replan")
                dup, _ = request("POST", "/disruptions/trigger", payload=payload, label="traffic_duplicate")
                assert dup["simulation"]["disruption_count"] == tr["simulation"]["disruption_count"] == before["disruption_count"]+1
                proposal = tr.get("proposal")
                resolution = "no proposal required"
                if proposal:
                    request("POST", "/disruptions/proposal/"+proposal["proposal_id"]+"/reject", label="reject_proposal")
                    resolution = "proposal rejected"
                request("POST", "/sim/control", payload={"action":"reset"}, label="simulation_reset")
                fresh, _ = request("GET", "/sim/state")
                assert fresh["batch_id"] == bid and fresh["metrics"]["total_orders"] == len(ids)
                assert fresh["disruption_count"] == 0
                entry = {"region":region,"orders":len(ids),"screened":screened,"region_load_ms":load_ms,
                    "traffic_replan_ms":disruption_ms,"traffic_resolution":resolution,"rss_mib":rss(),
                    "plans":plan_rows,"checks":"parcel conservation, costs, capacity, evidence, token isolation, invalid requests, traffic idempotency, reset"}
                report["regions"].append(entry)
                print(json.dumps({k:v for k,v in entry.items() if k!="plans"}),flush=True)
                args.out.write_text(json.dumps(report,indent=2),encoding="utf-8")
    report["api_summary"] = {k: {"n":len(v),"median_ms":round(statistics.median(v),2),"max_ms":max(v)}
                             for k,v in report["api_samples_ms"].items()}
    report["final_rss_mib"] = rss()
    args.out.write_text(json.dumps(report,indent=2),encoding="utf-8")
    print("Phase 9 regional QA complete",flush=True)


if __name__ == "__main__":
    p=argparse.ArgumentParser()
    p.add_argument("--regional", type=Path, required=True)
    p.add_argument("--risk", type=Path, required=True)
    p.add_argument("--routing", type=Path, required=True)
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--regions", nargs="+", choices=REGIONS, default=REGIONS)
    run(p.parse_args())
