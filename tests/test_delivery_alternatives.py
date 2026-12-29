from dataclasses import replace

import pytest
from fastapi.testclient import TestClient

from backend.main import create_app
from backend.schemas.api import CollectionPreviewRequest, WalkingPreviewRequest
from raahi.alternatives import preview_balance, preview_collection, preview_walking
from raahi.fixtures import three_parcel_fixture_orders
from raahi.grouping import make_singleton_visits
from raahi.models import ScenarioSettings
from raahi.replay import replay_route
from raahi.travel import build_travel_matrix


def collection_req(**changes):
    params = dict(batch_id="batch", snapshot_id="snapshot", point_lat=12.9121,
                  point_lon=77.6448, open_start_s=15*3600, open_end_s=17*3600,
                  max_distance_m=500, capacity_parcels=2, capacity_weight_g=2000,
                  consented_order_ids=["A102", "A103"])
    return CollectionPreviewRequest(**(params | changes))


def test_collection_preview_preserves_original_orders_and_coverage():
    orders = three_parcel_fixture_orders()
    original = list(orders)
    result = preview_collection(orders, ScenarioSettings(), collection_req(), set())
    assert orders == original
    assert result["before"]["assigned"] == result["after"]["assigned"] == 3
    assert result["comparison_issue"] is None
    assert {row["order_id"] for row in result["orders"]} == {"A102", "A103"}
    assert all(row["proposed_rider"] for row in result["orders"])
    assert all(row["one_way_straight_line_m"] < 50 for row in result["orders"])


@pytest.mark.parametrize("changes,attempted,message", [
    ({"consented_order_ids": ["A101"]}, set(), "prepaid"),
    ({"consented_order_ids": ["A102", "A102"]}, set(), "at most once"),
    ({"consented_order_ids": ["missing"]}, set(), "active batch"),
    ({"capacity_parcels": 1}, set(), "capacity"),
    ({"capacity_weight_g": 500}, set(), "capacity"),
    ({"point_lat": 13.5}, set(), "radius"),
    ({"open_end_s": 15*3600+60}, set(), "receiving window"),
    ({}, {"A102"}, "attempt"),
])
def test_collection_rejects_ineligible_selection(changes, attempted, message):
    with pytest.raises(ValueError, match=message):
        preview_collection(three_parcel_fixture_orders(), ScenarioSettings(), collection_req(**changes), attempted)


def walking_fixture():
    settings = ScenarioSettings(num_riders=1)
    a, b, _ = three_parcel_fixture_orders()
    orders = [
        replace(a, entrance_id="E1", lat=12.9117, lon=77.6390, window_start_s=9*3600, window_end_s=17*3600),
        replace(b, entrance_id="E2", lat=12.9118, lon=77.6391, window_start_s=9*3600, window_end_s=17*3600),
    ]
    matrix = build_travel_matrix(orders, settings, use_memory_cache=False)
    route = replay_route("R1", make_singleton_visits(orders, settings), matrix, settings)
    params = dict(batch_id="b", snapshot_id="s", rider_id="R1", first_stop_index=0, stop_count=2,
                  parking_lat=12.9117, parking_lon=77.6390, walk_speed_kmh=4, walk_detour=1.1,
                  max_carry_g=3000, max_walk_m=1000, direct_search_min=4, parking_search_min=1,
                  parking_assumed_permitted=True)
    return route, settings, params


def test_walking_preview_returns_to_parking_checks_weight_and_windows():
    route, settings, params = walking_fixture()
    result = preview_walking(route, settings, WalkingPreviewRequest(**params))
    assert result["direct"]["feasible"] and result["park_and_walk"]["feasible"]
    assert result["park_and_walk"]["walking_m"] > 0
    assert result["park_and_walk"]["driving_m"] < result["direct"]["driving_m"]
    assert result["time_saving_min"] > 0
    assert result["carry_weight_g"] == 1400
    blocked = preview_walking(route, settings, WalkingPreviewRequest(**(params | {"max_carry_g": 1000, "parking_assumed_permitted": False})))
    assert blocked["time_saving_min"] is None and not blocked["park_and_walk"]["feasible"]
    assert len(blocked["park_and_walk"]["violations"]) >= 2
    short = replace(route, stops=[replace(st, latest_start_s=route.departure_s, effective_window_end_s=route.departure_s+60) for st in route.stops])
    blocked = preview_walking(short, settings, WalkingPreviewRequest(**params))
    assert not blocked["direct"]["feasible"] and not blocked["park_and_walk"]["feasible"]


def test_alternatives_api_requires_current_snapshot_and_does_not_mutate(tmp_path):
    with TestClient(create_app(db_path=tmp_path/"alternatives.sqlite3")) as client:
        sc = client.get("/api/v1/scenarios").json()
        before = client.get("/api/v1/orders?page_size=500").json()
        candidates = [o for o in before["items"] if o["payment"]=="prepaid" and o["delivery_status"]=="pending"]
        point = candidates[0]
        request = collection_req(batch_id=sc["active_batch_id"], snapshot_id=sc["snapshot_id"],
                                 point_lat=point["lat"], point_lon=point["lon"],
                                 open_start_s=9*3600, open_end_s=18*3600,
                                 consented_order_ids=[point["order_id"]], capacity_weight_g=100000)
        response = client.post("/api/v1/alternatives/collection", json=request.model_dump())
        assert response.status_code == 200, response.text
        assert response.json()["source"] == "offline_hypothetical_collection"
        bad = client.post("/api/v1/alternatives/collection", json=request.model_dump()|{"snapshot_id":"old"})
        assert bad.status_code == 409
        route = next(r for r in client.get("/api/v1/riders/assignments").json()["riders"] if len(r["stops"])>=2)
        _,_,params = walking_fixture()
        payload = params|{"batch_id":sc["active_batch_id"],"snapshot_id":sc["snapshot_id"],
                          "rider_id":route["rider_id"], "parking_lat":route["stops"][0]["lat"],
                          "parking_lon":route["stops"][0]["lon"]}
        response = client.post("/api/v1/alternatives/walking", json=payload)
        assert response.status_code == 200, response.text
        assert response.json()["source"] == "offline_estimated_segment"
        response = client.post("/api/v1/alternatives/balance", json={"batch_id":sc["active_batch_id"], "snapshot_id":sc["snapshot_id"], "max_extra_cost_rs":50, "max_moves":2})
        assert response.status_code == 200, response.text
        assert len(response.json()["moves"]) <= 2
        assert client.get("/api/v1/orders?page_size=500").json()==before
        assert client.get("/api/v1/scenarios").json()["snapshot_id"]==sc["snapshot_id"]


def test_balance_preview_improves_longest_route_without_altering_plan():
    from raahi.models import PlanResult
    settings = ScenarioSettings(num_riders=2)
    a,b,_ = three_parcel_fixture_orders()
    orders = [
        replace(a, entrance_id="E1", lat=12.9117, lon=77.6390, window_start_s=9*3600, window_end_s=17*3600),
        replace(b, entrance_id="E2", lat=12.9118, lon=77.6391, window_start_s=9*3600, window_end_s=17*3600),
    ]
    matrix = build_travel_matrix(orders, settings, use_memory_cache=False)
    visits = make_singleton_visits(orders, settings)
    donor = replay_route("R1", visits, matrix, settings)
    idle = replay_route("R2", [], matrix, settings)
    plan = PlanResult("D", "test", [donor,idle], visits, [], True, True, "", 0)
    result = preview_balance(orders, plan, matrix, settings, 50, 3)
    assert result["moves"]
    assert result["after"]["max_route_min"] < result["before"]["max_route_min"]
    assert sum(r["parcels"] for r in result["after"]["riders"]) == 2
    assert len(plan.routes[0].stops) == 2 and not plan.routes[1].stops
    budget = preview_balance(orders, plan, matrix, settings, 0, 3)
    assert budget["after"]["operating_cost_rs"] <= budget["before"]["operating_cost_rs"] + .01
