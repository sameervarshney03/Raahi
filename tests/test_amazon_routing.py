from copy import deepcopy
import json
import math

import pytest

from raahi.amazon_routing import prepare, create_visits, benchmark_route, summarize, pairwise, recorded_sequence
from raahi.amazon_routing_evidence import amazon_routing_evidence


def fixture():
    route={"station_code":"DBO1","date_YYYY_MM_DD":"2018-08-11","departure_time_utc":"10:00:00",
        "stops":{"D":{"type":"Station","lat":42.0,"lng":-71.0},
                 "A":{"type":"Dropoff","lat":42.01,"lng":-71.0},
                 "B":{"type":"Dropoff","lat":42.02,"lng":-71.0}}}
    p={"planned_service_time_seconds":10.2,"time_window":{"start_time_utc":float("nan"),"end_time_utc":float("nan")}}
    packages={"D":{},"A":{"p1":deepcopy(p)},"B":{"p2":deepcopy(p),"p3":deepcopy(p)}}
    matrix={"D":{"D":1.2,"A":5.5,"B":50},"A":{"D":50,"A":0,"B":5.5},"B":{"D":5.5,"A":50,"B":0}}
    actual={"actual":{"D":0,"A":2,"B":1}}
    return route,packages,matrix,actual


def test_matched_directed_sequence_and_return():
    r,p,t,a=fixture()
    result=benchmark_route(r,p,t,a)
    assert result["nonzero_source_diagonal"]==1
    assert result["parcels"]==3 and result["stops"]==2
    assert result["methods"]["recorded"]["travel_s"]==150
    assert result["methods"]["nearest"]["travel_s"]==16.5
    assert result["methods"]["raahi"]["travel_s"]==16.5
    assert all(m["complete"] and m["feasible"] for m in result["methods"].values())
    assert result["constrained"]["methods"]["raahi"]["planned_service_s"]==33
    assert result["constrained"]["methods"]["raahi"]["planned_elapsed_s"]==51


def test_invalid_matrix_and_sequence():
    r,p,t,a=fixture()
    t["A"]["B"]=float("nan")
    with pytest.raises(ValueError):
        prepare(r,t)
    with pytest.raises(ValueError):
        recorded_sequence({"actual":{"D":0,"A":1,"B":1}},["D","A","B"])


def test_window_conservative_intersection_and_partial_exclusion():
    r,p,t,a=fixture()
    p["A"]["p1"]["time_window"]={"start_time_utc":"2018-08-11 10:00:05","end_time_utc":"2018-08-11 10:00:25"}
    m,s=prepare(r,t)
    v=create_visits(r,p,m,True)[0]
    assert (v.earliest_start_s,v.latest_start_s,v.service_duration_s)==(5,14,11)
    result=benchmark_route(r,p,t,a)
    assert result["constrained"]["methods"]["recorded"]["feasible"] is False
    assert result["constrained"]["methods"]["raahi"]["feasible"] is True
    constrained=[{"methods":result["constrained"]["methods"]}]
    assert summarize(constrained)["paired_routes"]==0
    assert pairwise(constrained)["recorded"]["travel_reduction_pct"] is None
    assert pairwise(constrained)["nearest"]["routes"]==1


def test_local_evidence_gate(tmp_path,monkeypatch):
    row=benchmark_route(*fixture())
    summary=summarize([row])
    cv=[{"methods":row["constrained"]["methods"]}]
    report={"schema_version":1,"dataset":"test","cohort":"fictional","route_count":1,"stops":2,"parcels":3,"overall":summary,
        "by_city":{"Boston":summary},"constrained":summarize(cv),"constrained_pairwise":pairwise(cv),"constrained_unavailable":0,"duplicate_parcel_routes":0,
        "scaling":[],"notes":[],"solver_iterations":350}
    path=tmp_path/"amazon_routing_evaluation.json"
    path.write_text(json.dumps(report))
    monkeypatch.setenv("RAAHI_AMAZON_ROUTING_DIR",str(tmp_path))
    monkeypatch.setenv("RAAHI_PUBLIC_DEMO","0")
    assert amazon_routing_evidence()["available"] is True
    monkeypatch.setenv("RAAHI_PUBLIC_DEMO","1")
    assert amazon_routing_evidence()["available"] is False
    monkeypatch.setenv("RAAHI_PUBLIC_DEMO","0")
    report["overall"]["totals"]["raahi"]["travel_s"]=-1
    path.write_text(json.dumps(report))
    assert amazon_routing_evidence()["available"] is False
