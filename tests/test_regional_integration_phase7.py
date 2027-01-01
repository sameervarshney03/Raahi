from raahi.live.disruptions import apply_matrix_perturbations
from raahi.models import TravelMatrix


def test_regional_traffic_exact_node_not_substring():
    nodes = ["HUB_US", "E1", "E10", "E2"]
    matrix = TravelMatrix(nodes, {n: (30.4, -97.7) for n in nodes},
                          [[0 if i == j else 100 for j in range(4)] for i in range(4)],
                          [[0 if i == j else 10 for j in range(4)] for i in range(4)],
                          "offline", "car", "m/s", "2026-12-31")
    actual = apply_matrix_perturbations(matrix, [], [
        {"area": "E1", "multiplier": 2, "exact_location": True}])
    assert actual.duration_s[0][1] == 20
    assert actual.duration_s[0][2] == 10
    assert actual.duration_s[2][3] == 10
    assert matrix.duration_s[0][1] == 10


def test_regional_guided_reset_and_foreign_urgent_rejected(monkeypatch, tmp_path):
    from fastapi.testclient import TestClient
    from backend.main import create_app
    from test_regional_scenarios import _test_fixture

    monkeypatch.setenv("RAAHI_PUBLIC_DEMO", "0")
    monkeypatch.setenv("RAAHI_REGIONAL_DATA_DIR", str(tmp_path))
    _test_fixture(tmp_path)
    with TestClient(create_app(tmp_path / "integration.sqlite")) as client:
        assert client.post("/api/v1/regions/austin/load").status_code == 200
        health = client.get("/api/v1/health").json()
        assert client.post("/api/v1/demo-mode/reset").status_code == 400
        assert client.get("/api/v1/health").json()["active_batch_id"] == health["active_batch_id"]
        resp = client.post("/api/v1/disruptions/trigger", json={"event_type":"urgent_order","params":{
            "order_id":"URG_TEST", "entrance_id":"E_URG_TEST", "lat":12.9, "lon":77.6,
            "window_start_ist":"16:00", "window_end_ist":"19:00"}})
        assert resp.status_code == 400, resp.text
        assert "regional service area" in resp.json()["detail"]
