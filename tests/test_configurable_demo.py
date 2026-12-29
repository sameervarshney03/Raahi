"""Regression checks for configurable demo batches and customer tracking links."""
import pytest
from fastapi.testclient import TestClient

from backend.main import create_app
from raahi.fixtures import generate_demo_orders
from raahi.inputs import orders_to_csv_bytes, parse_orders_csv_text


@pytest.mark.parametrize("count", [20, 60, 80, 100])
def test_configurable_fixture_is_deterministic_and_valid(count):
    orders = generate_demo_orders(seed=123, order_count=count)
    assert orders == generate_demo_orders(seed=123, order_count=count)
    assert orders != generate_demo_orders(seed=124, order_count=count)
    assert len(orders) == len({o.order_id for o in orders}) == count
    parsed, errors = parse_orders_csv_text(orders_to_csv_bytes(orders).decode())
    assert not errors
    assert parsed == orders


def test_invalid_custom_demo_requests_leave_active_batch_unchanged(tmp_path, monkeypatch):
    # Separate app instance from the multi-step workflow: the public rate limiter
    # counts every expensive POST (including validation errors) across sessions.
    monkeypatch.setenv("RAAHI_PUBLIC_DEMO", "1")
    with TestClient(create_app(db_path=tmp_path / "invalid.sqlite3")) as client:
        headers = {"X-Raahi-Session": "a" * 32}
        before = client.get("/api/v1/health", headers=headers).json()
        for invalid in ({"seed": -1}, {"seed": 1000000}, {"order_count": 19},
                        {"order_count": 101}, {"order_count": 20.5},
                        {"fixture": "stress", "order_count": 60}):
            response = client.post("/api/v1/demo/load", json=invalid, headers=headers)
            assert response.status_code == 422, response.text
        after = client.get("/api/v1/health", headers=headers).json()
        assert after["active_batch_id"] == before["active_batch_id"]
        assert after["order_count"] == before["order_count"] == 60


def test_custom_demo_updates_plans_simulation_and_tracking(tmp_path, monkeypatch):
    monkeypatch.setenv("RAAHI_PUBLIC_DEMO", "1")
    with TestClient(create_app(db_path=tmp_path / "demo.sqlite3")) as client:
        headers = {"X-Raahi-Session": "a" * 32}
        other = {"X-Raahi-Session": "b" * 32}
        def get(path, h=headers):
            result = client.get("/api/v1/" + path, headers=h)
            assert result.status_code == 200, result.text
            return result.json()
        original = get("customer/tokens")
        assert len(original["tokens"]) == 60
        assert get("health")["order_count"] == 60
        for count, seed in [(100, 42), (20, 73)]:
            response = client.post("/api/v1/demo/load", json={"seed": seed, "order_count": count}, headers=headers)
            assert response.status_code == 200, response.text
            data = response.json()
            assert data["order_count"] == count
            assert str(seed) in data["batch_name"]
            assert get("health")["order_count"] == count
            assert get("health")["routing_provider"] == "offline_haversine"
            compare = get("plans/compare")
            assert compare["batch_id"] == data["batch_id"]
            plan = next(p for p in compare["plans"] if p["plan_key"] == "D")
            assert plan["original_count"] == count
            assert 0 <= plan["assigned_count"] <= count
            sim = get("sim/state")
            assert sim["batch_id"] == data["batch_id"]
            assert sim["status"] == "idle"
            tokens = get("customer/tokens")
            assert tokens["batch_id"] == data["batch_id"]
            assert len(tokens["tokens"]) == count
            last = tokens["tokens"][-1]
            assert get("customer/track/" + last["token"])["order_id"] == last["order_id"]
            old_url = "/api/v1/customer/track/" + original["tokens"][0]["token"]
            assert client.get(old_url, headers=headers).status_code == 404
            rejected = client.post(old_url + "/action", headers=headers,
                                   json={"action": "add_landmark", "landmark": "old batch"})
            assert rejected.status_code == 400
            assert "expired" in rejected.json()["detail"]
            active_url = "/api/v1/customer/track/" + last["token"]
            accepted = client.post(active_url + "/action", headers=headers,
                                   json={"action": "add_landmark", "landmark": "Gate B"})
            assert accepted.status_code == 200, accepted.text
        assert get("health", other)["order_count"] == 60
        assert client.post("/api/v1/demo/reset", headers=headers).status_code == 200
        assert get("health")["order_count"] == 60
        assert get("health")["routing_provider"] == "osrm"
