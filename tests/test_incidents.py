from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from backend.main import create_app

API = "/api/v1"
INBOX = API + "/incidents"


@pytest.fixture
def demo(tmp_path, monkeypatch):
    monkeypatch.setenv("RAAHI_PUBLIC_DEMO", "1")
    monkeypatch.setenv("RAAHI_GPS_ENABLED", "0")
    with TestClient(create_app(db_path=tmp_path / "demo.sqlite3")) as client:
        client.headers["X-Raahi-Session"] = uuid4().hex
        sim = client.get(API + "/sim/state").json()
        stop = next(s for s in sim["current_stops"] if s["rider_id"] == "R2" and s["from_loc"])
        report = dict(batch_id=sim["batch_id"], simulation_id=sim["sim_id"], rider_id="R2",
                      category="vehicle_breakdown", idempotency_key=uuid4().hex)
        yield client, sim, stop, report


def test_validation_and_session_boundary(demo):
    client, sim, stop, report = demo
    for patch in (dict(category="invalid"), dict(rider_id="missing"), dict(batch_id="stale"),
                  dict(simulation_id="stale"), dict(description="x" * 161),
                  dict(category="road_closure", from_loc="unknown", to_loc=stop["entrance_id"]),
                  dict(category="customer_unavailable", order_id=stop["order_ids"][0],
                       new_start_ist="08:00", new_end_ist="08:30"),
                  dict(category="failed_delivery", order_id=stop["order_ids"][0],
                       rider_id="R1", failure_reason="Customer not available")):
        assert client.post(INBOX, json={**report, **patch}).status_code in (409, 422)
    assert client.post(INBOX, json={k: v for k, v in report.items() if k != "category"}).status_code == 422
    assert client.post(INBOX, json={**report, "source": "real_gps"}).status_code == 422
    assert client.post(INBOX, content=b"x" * 2049).status_code == 413
    assert client.get(INBOX).json() == []
    assert client.get(API + "/sim/state").json()["metrics"] == sim["metrics"]
    client.headers.clear()
    for method in ("GET", "POST"):
        assert client.request(method, INBOX, json=report).status_code == 400


def test_upload_provenance_survives_cloning(demo, monkeypatch):
    client, sim, _, report = demo
    monkeypatch.setenv("RAAHI_ALLOW_CSV_UPLOADS", "1")
    sample = client.get(API + "/orders/sample").content
    assert client.post(API + "/orders/upload", files={"file": ("sample.csv", sample)}).status_code == 200
    for index in range(3):
        if index:
            clone = client.post(API + "/scenarios", json={"batch_name": f"Clone {index}", "fixture": "clone_active"})
            assert clone.status_code == 200
        health = client.get(API + "/health").json()
        assert (health["dataset_kind"], health["source_label"]) == ("custom", "csv_upload")
        current = client.get(API + "/sim/state").json()
        payload = {**report, "batch_id": current["batch_id"], "simulation_id": current["sim_id"],
                   "rider_id": current["current_stops"][0]["rider_id"]}
        assert client.get(INBOX).status_code == 409
        assert client.post(INBOX, json=payload).status_code == 409
    assert client.post(API + "/demo/reset").status_code == 200
    assert client.get(API + "/health").json()["dataset_kind"] == "synthetic"
    assert client.get(INBOX).json() == []


def test_incident_notes_reject_contact_details_without_echo(demo):
    client, _, _, report = demo
    for note in ("contact example@example.com", "Call +91 (98765) 43210", "Phone 555-0100", "example＠example.com"):
        result = client.post(INBOX, json={**report, "description": note})
        assert result.status_code == 422
        assert "phone numbers" in result.json()["detail"]
        assert note not in result.text
    assert client.get(INBOX).json() == []
    note = "Vehicle stopped near gate 3 at 10:30."
    assert client.post(INBOX, json={**report, "description": note}).json()["description"] == note


def test_incident_openapi_and_streaming_body_limit(demo):
    client, _, _, report = demo
    paths = client.get("/openapi.json").json()["paths"]
    body = paths[INBOX]["post"]["requestBody"]
    assert body["required"]
    schema = body["content"]["application/json"]["schema"]
    assert set(schema["required"]) == set(report)
    assert schema["properties"]["description"]["maxLength"] == 160
    assert len(schema["properties"]["category"]["enum"]) == 4
    action = paths[INBOX + "/{incident_id}/{action}"]["post"]["requestBody"]
    assert not action["required"]
    assert "confirmed" in action["content"]["application/json"]["schema"]["properties"]
    assert client.post(INBOX, content=iter([b" " * 1024, b" " * 1025])).status_code == 413
    assert client.get(INBOX).json() == []


def test_duplicate_and_isolation(demo):
    client, sim, _, report = demo
    with ThreadPoolExecutor(2) as pool:
        results = list(pool.map(lambda _: client.post(INBOX, json=report).json(), range(2)))
    assert results[0] == results[1]
    assert "idempotency_key" not in results[0]
    assert client.get(API + "/sim/state").json()["metrics"] == sim["metrics"]
    path = INBOX + "/" + results[0]["incident_id"]
    client.headers["X-Raahi-Session"] = uuid4().hex
    assert client.get(INBOX).json() == []
    assert client.get(path).status_code == 404
    assert client.post(path + "/dismiss").status_code == 404
    assert client.post(INBOX, json=report).status_code == 409


@pytest.mark.parametrize("category,choice", [
    ("vehicle_breakdown", "accept"), ("vehicle_breakdown", "reject"),
    ("customer_unavailable", "accept"), ("road_closure", "accept"), ("failed_delivery", "reject"),
])
def test_recovery(demo, category, choice):
    client, sim, stop, report = demo
    report["category"] = category
    order = stop["order_ids"][0]
    decision = {}
    if category == "customer_unavailable":
        report.update(order_id=order, new_start_ist="16:00", new_end_ist="17:30")
        decision = {"confirmed": True}
    if category == "failed_delivery":
        report.update(order_id=order, failure_reason="Customer not available")
    if category == "road_closure":
        report.update(from_loc=stop["from_loc"], to_loc=stop["entrance_id"])
    created = client.post(INBOX, json=report)
    assert created.status_code == 200, created.text
    path = INBOX + "/" + created.json()["incident_id"]
    assert client.post(path + "/acknowledge").json()["incident"]["status"] == "acknowledged"
    if decision:
        assert client.post(path + "/propose-recovery").status_code == 409
    response = client.post(path + "/propose-recovery", json=decision)
    assert response.status_code == 200, response.text
    proposal = response.json()["simulation"]["pending_proposal"]
    assert proposal["proposal_id"] == response.json()["incident"]["proposal_id"]
    changes = {row["order_id"]: row for row in proposal["incident_changes"]}
    assert set(proposal["incident_affected"]) <= changes.keys()
    routes = proposal["proposed_plan_serialized"]["routes"]
    svc = client.app.state.demo_sessions.get(client.headers["X-Raahi-Session"])
    state = svc.get_or_init_simulation()
    assert all(r["peak_load_g"] <= state.settings.rider_capacity_g for r in routes if r["is_feasible"])
    if category == "vehicle_breakdown":
        transferred = {oid for oid in proposal["incident_affected"] if changes[oid]["after"]}
        assert transferred <= set(proposal["handover_orders"])
    if category == "customer_unavailable":
        target = next(s for r in routes for s in r["stops"] if order in s["order_ids"])
        assert 16 * 3600 <= target["service_start_s"] <= target["service_end_s"] <= 17.5 * 3600
    assert client.post(path + "/propose-recovery", json=decision).status_code == 409
    assert client.post(API + "/disruptions/trigger", json={"event_type": "rider_breakdown",
                                                          "params": {"rider_id": "R1"}}).status_code == 400
    assert proposal["cost_analysis"]["estimated_loss_avoided_rs"] == pytest.approx(
        proposal["scenario_b"]["total_cost_rs"] - proposal["scenario_c"]["total_cost_rs"], abs=.01)
    result = client.post(API + "/disruptions/proposal/" + proposal["proposal_id"] + "/" + choice)
    assert result.status_code == 200, result.text
    after = result.json()["simulation"]
    assert after["pending_proposal"] is None
    item = client.get(path).json()
    assert item["status"] == ("recovery_accepted" if choice == "accept" else "recovery_rejected")
    assert len(item["history"]) >= 5
    ids = [oid for s in after["current_stops"] for oid in s["order_ids"]]
    assert len(ids) == len(set(ids))
    assert set(ids).isdisjoint(after["stranded_order_ids"])
    assert set(ids) | set(after["stranded_order_ids"]) | {
        oid for oid, status in after["order_statuses"].items() if status in ("failed", "delivered", "cancelled")
    } == set(sim["order_statuses"])
    if category == "vehicle_breakdown" and choice == "reject":
        assert item["exceptions"]
    if category == "failed_delivery":
        assert after["metrics"]["incurred_retry_rs"] > 0
        assert client.post(INBOX, json=report).json()["status"] == "recovery_rejected"
        assert client.get(API + "/sim/state").json()["metrics"] == after["metrics"]
    if choice == "reject":
        assert state.active_plan == svc.get_or_init_simulation().active_plan
    if category == "customer_unavailable":
        assert any(order in s["order_ids"] and "16:00" <= s["eta"] <= "17:30" for s in after["current_stops"])
    assert client.post(API + "/sim/control", json={"action": "reset"}).status_code == 200
    assert client.get(INBOX).json() == []
    assert client.post(path + "/dismiss").status_code == 404


def test_failed_solver_and_rate_limit(demo, monkeypatch):
    client, sim, _, report = demo
    item = client.post(INBOX, json=report).json()
    path = INBOX + "/" + item["incident_id"]
    def fail(*args):
        raise ValueError("Cannot calculate recovery")
    monkeypatch.setattr("backend.services.engine.trigger_disruption", fail)
    assert client.post(path + "/propose-recovery").status_code == 409
    assert client.get(path).json() == item
    assert client.get(API + "/sim/state").json()["metrics"] == sim["metrics"]
    assert client.post(path + "/dismiss").json()["incident"]["status"] == "dismissed"
    for _ in range(9):
        assert client.post(INBOX, json=report).status_code == 200
    assert client.post(INBOX, json=report).status_code == 429


def test_session_expiry(demo):
    client, sim, _, report = demo
    item = client.post(INBOX, json=report).json()
    sessions = client.app.state.demo_sessions
    sessions.ttl_seconds = 0
    assert sessions.prune_expired() == 1
    sessions.ttl_seconds = 1800
    assert client.get(INBOX).json() == []
    assert client.post(INBOX + "/" + item["incident_id"] + "/acknowledge").status_code == 404
    assert client.post(INBOX, json=report).status_code == 409


def test_stale_attempt_and_pending_conflict(demo):
    client, sim, stop, report = demo
    report.update(category="failed_delivery", order_id=stop["order_ids"][0],
                  failure_reason="Customer not available")
    item = client.post(INBOX, json=report).json()
    path = INBOX + "/" + item["incident_id"]
    assert client.post(INBOX, json={**report, "idempotency_key": uuid4().hex}).status_code == 409
    other = client.post(API + "/disruptions/trigger", json={"event_type": "failed_delivery",
                                                             "params": {"order_id": report["order_id"]}}).json()
    assert client.post(path + "/propose-recovery").status_code == 409
    pid = other["proposal"]["proposal_id"]
    client.post(API + "/disruptions/proposal/" + pid + "/reject")
    assert client.post(path + "/propose-recovery").status_code == 409
    assert client.get(API + "/sim/state").json()["metrics"]["incurred_retry_rs"] == other["simulation"]["metrics"]["incurred_retry_rs"]


def test_reload_active_simulation(demo):
    client, sim, _, report = demo
    sessions = client.app.state.demo_sessions
    current = client.get(API + "/sim/state").json()
    report.update(simulation_id=current["sim_id"])
    assert client.post(INBOX, json=report).status_code == 200
    svc = sessions.get(client.headers["X-Raahi-Session"])
    svc.load_demo_batch(batch_id=sim["batch_id"])
    assert client.get(INBOX).json() == []
    assert client.post(INBOX, json=report).status_code == 409


def test_regional_segment_and_switch(tmp_path, monkeypatch):
    from test_regional_scenarios import _test_fixture
    _test_fixture(tmp_path)
    monkeypatch.setenv("RAAHI_PUBLIC_DEMO", "0")
    monkeypatch.setenv("RAAHI_REGIONAL_DATA_DIR", str(tmp_path))
    with TestClient(create_app(tmp_path / "region.sqlite")) as client:
        assert client.post(API + "/regions/austin/load").status_code == 200
        sim = client.get(API + "/sim/state").json()
        stop = next(s for s in sim["current_stops"] if s["from_loc"] == "HUB_TEST")
        report = dict(batch_id=sim["batch_id"], simulation_id=sim["sim_id"], rider_id=stop["rider_id"],
                      category="road_closure", from_loc=stop["from_loc"], to_loc=stop["entrance_id"],
                      idempotency_key=uuid4().hex)
        item = client.post(INBOX, json=report).json()
        path = INBOX + "/" + item["incident_id"]
        assert client.post(path + "/propose-recovery").status_code == 200
        assert client.post(API + "/regions/bengaluru/load").status_code == 200
        assert client.get(INBOX).json() == []
        assert client.post(path + "/dismiss").status_code == 404
        assert client.post(INBOX, json=report).status_code == 409


def test_planning_manifest_and_customer_portal_follow_simulation_boundary(demo):
    client, sim, stop, report = demo
    manifest = client.get(API + "/riders/assignments?plan=D").json()
    original = next(r for r in manifest["riders"] if r["rider_id"] == "R2")
    order = stop["order_ids"][0]
    assert order in {oid for s in original["stops"] for oid in s["order_ids"]}
    plan_outcome = {"batch_id": manifest["batch_id"], "snapshot_id": manifest["snapshot_id"],
                    "order_id": order, "rider_id": "R2", "status": "delivered", "expected_attempts": 0}
    token = next(t["token"] for t in client.get(API + "/customer/tokens").json()["tokens"] if t["order_id"] == order)
    created = client.post(INBOX, json={**report, "category": "customer_unavailable", "order_id": order,
                                      "new_start_ist": "16:00", "new_end_ist": "17:30"}).json()
    assert client.get(API + "/sim/state").json()["planning_manifest_read_only"]
    assert client.post(API + "/rider/outcomes", json=plan_outcome).status_code == 409
    recovery = client.post(INBOX + "/" + created["incident_id"] + "/propose-recovery", json={"confirmed": True})
    assert recovery.status_code == 200, recovery.text
    pid = recovery.json()["simulation"]["pending_proposal"]["proposal_id"]
    assert client.post(API + "/disruptions/proposal/" + pid + "/accept").status_code == 200
    portal = client.get(API + "/customer/track/" + token).json()
    assert portal["availability_confirmed"] is True
    assert portal["availability_source"] == "dispatcher_verified"
    assert "16:00" in portal["confirmed_window_ist"]
    assert client.post(API + "/rider/outcomes", json=plan_outcome).status_code == 409
    assert client.post(API + "/sim/control", json={"action": "reset"}).json()["planning_manifest_read_only"] is False
    assert client.post(API + "/rider/outcomes", json=plan_outcome).status_code == 200
