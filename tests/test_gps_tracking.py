"""Real GPS stays separate from simulated routes and requires role-bound credentials."""

from __future__ import annotations

import hashlib
from datetime import datetime, timezone
from pathlib import Path

import pytest
from fastapi import HTTPException, Request
from fastapi.testclient import TestClient

from backend.gps import GpsTracker, require_gps_role
from backend.main import create_app
from raahi.storage import IST


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def _configure(monkeypatch) -> tuple[dict[str, str], dict[str, str]]:
    import json
    monkeypatch.setenv("RAAHI_PUBLIC_DEMO", "0")
    monkeypatch.setenv("RAAHI_GPS_ENABLED", "1")
    monkeypatch.delenv("RAAHI_GPS_ALLOW_HTTP_LOOPBACK", raising=False)
    monkeypatch.setenv("RAAHI_ALLOW_CSV_UPLOADS", "1")
    riders = {f"R{i}": f"rider-{i}-" + "x" * 40 for i in range(1, 5)}
    dispatcher = "dispatcher-" + "y" * 40
    monkeypatch.setenv("RAAHI_GPS_RIDER_TOKEN_HASHES", json.dumps({rid: _hash(token) for rid, token in riders.items()}))
    monkeypatch.setenv("RAAHI_GPS_DISPATCHER_TOKEN_HASH", _hash(dispatcher))
    return riders, {"Authorization": f"Bearer {dispatcher}"}


def test_gps_disabled_on_public_demo_and_http(tmp_path, monkeypatch) -> None:
    riders, admin = _configure(monkeypatch)
    monkeypatch.setenv("RAAHI_PUBLIC_DEMO", "1")
    with TestClient(create_app(db_path=tmp_path / "public.sqlite3"), base_url="https://testserver") as client:
        assert client.get("/api/v1/gps/dispatcher/locations", headers=admin).status_code == 404
    monkeypatch.setenv("RAAHI_PUBLIC_DEMO", "0")
    with TestClient(create_app(db_path=tmp_path / "http.sqlite3")) as client:
        assert client.get("/api/v1/gps/rider/me", headers={"Authorization": f"Bearer {riders['R1']}"}).status_code == 403
    monkeypatch.setenv("RAAHI_GPS_DISPATCHER_TOKEN_HASH", _hash(riders["R1"]))
    with TestClient(create_app(db_path=tmp_path / "shared-credential.sqlite3"), base_url="https://testserver") as client:
        assert client.get("/api/v1/gps/rider/me", headers={"Authorization": f"Bearer {riders['R1']}"}).status_code == 404


def test_http_loopback_requires_explicit_opt_in(monkeypatch) -> None:
    riders, _ = _configure(monkeypatch)
    request = Request({
        "type": "http", "scheme": "http", "path": "/api/v1/gps/rider/me",
        "server": ("127.0.0.1", 8000),
        "client": ("127.0.0.1", 12345),
        "headers": [(b"authorization", f"Bearer {riders['R1']}".encode())],
    })
    monkeypatch.delenv("RAAHI_GPS_ALLOW_HTTP_LOOPBACK", raising=False)
    with pytest.raises(HTTPException) as denied:
        require_gps_role(request, "rider")
    assert denied.value.status_code == 403

    monkeypatch.setenv("RAAHI_GPS_ALLOW_HTTP_LOOPBACK", "1")
    assert require_gps_role(request, "rider") == "R1"
    remote_request = Request({
        "type": "http", "scheme": "http", "path": "/api/v1/gps/rider/me",
        "server": ("127.0.0.1", 8000),
        "client": ("198.51.100.2", 12345),
        "headers": [(b"authorization", f"Bearer {riders['R1']}".encode())],
    })
    with pytest.raises(HTTPException) as denied_remote:
        require_gps_role(remote_request, "rider")
    assert denied_remote.value.status_code == 403


def test_real_gps_authorization_sharing_and_outcomes(tmp_path, monkeypatch) -> None:
    riders, admin = _configure(monkeypatch)
    with TestClient(create_app(db_path=tmp_path / "gps.sqlite3"), base_url="https://testserver") as client:
        assert client.get("/api/v1/gps/dispatcher/locations").status_code == 401
        assert client.get("/api/v1/gps/dispatcher/locations", headers={
            "Authorization": "Bearer " + "wrong" * 9
        }).status_code == 401
        assert client.get("/api/v1/gps/dispatcher/locations", headers=admin).status_code == 409

        source = (Path(__file__).resolve().parent.parent / "data/demo/sample_20_orders.csv").read_bytes()
        old_sample = source.replace(b"2026-12-15", b"2001-01-01")
        sample = source.replace(b"2026-12-15", datetime.now(IST).date().isoformat().encode())
        uploaded = client.post("/api/v1/orders/upload", files={"file": ("custom.csv", sample, "text/csv")})
        assert uploaded.status_code == 200
        assignment = None
        rider_id = ""
        for candidate, token in riders.items():
            response = client.get("/api/v1/gps/rider/me", headers={"Authorization": f"Bearer {token}"})
            if response.status_code == 200:
                assignment = response.json()
                rider_id = candidate
                break
        assert assignment is not None and assignment["stops"]
        assert assignment["next_destination"]["remaining_order_ids"]
        rider = {"Authorization": f"Bearer {riders[rider_id]}"}
        assert client.get("/api/v1/gps/dispatcher/locations", headers=rider).status_code == 401
        empty = client.get("/api/v1/gps/dispatcher/locations", headers=admin)
        assert empty.json()["positions"] == []
        assert rider_id in empty.json()["offline_riders"]
        assert empty.headers["cache-control"] == "no-store, private"

        payload = {
            "rider_id": rider_id, "batch_id": assignment["batch_id"],
            "snapshot_id": assignment["snapshot_id"], "lat": 12.9121,
            "lon": 77.6446, "accuracy_m": 8.0,
            "captured_at": datetime.now(timezone.utc).isoformat(),
        }
        assert client.post("/api/v1/gps/rider/location", headers=rider,
                           json={**payload, "rider_id": "R99"}).status_code == 403
        assert client.post("/api/v1/gps/rider/location", headers=rider,
                           json={**payload, "snapshot_id": "old"}).status_code == 409
        assert client.post("/api/v1/gps/rider/location", headers=rider,
                           json={**payload, "accuracy_m": 101}).status_code == 422
        assert client.post("/api/v1/gps/rider/location", headers=rider,
                           json={**payload, "captured_at": "2020-01-01T00:00:00Z"}).status_code == 422
        assert client.post("/api/v1/gps/rider/location", headers=rider,
                           json={**payload, "captured_at": "2026-12-26T12:00:00"}).status_code == 422
        first = client.post("/api/v1/gps/rider/location", headers=rider, json=payload)
        assert first.status_code == 200 and first.json()["source"] == "real_gps"
        assert first.json()["status"] == "live"
        assert client.post("/api/v1/gps/rider/location", headers=rider, json=payload).status_code == 429
        positions = client.get("/api/v1/gps/dispatcher/locations", headers=admin).json()["positions"]
        assert len(positions) == 1 and positions[0]["rider_id"] == rider_id

        order_id = assignment["stops"][0]["order_ids"][0]
        base = {"batch_id": assignment["batch_id"], "snapshot_id": assignment["snapshot_id"]}
        assert client.post("/api/v1/gps/rider/outcome", headers=rider,
                           json={**base, "order_id": "NOT_ASSIGNED", "status": "delivered"}).status_code == 403
        assert client.post("/api/v1/gps/rider/outcome", headers=rider,
                           json={**base, "order_id": order_id, "status": "delivered"}).status_code == 200
        refreshed = client.get("/api/v1/gps/rider/me", headers=rider).json()
        assert order_id not in {oid for stop in refreshed["stops"] for oid in stop["remaining_order_ids"]}
        assert client.post("/api/v1/rider/outcomes", json={"rider_id": rider_id,
                           "order_id": order_id, "status": "failed", "failure_reason": "Test"}).status_code == 403
        problem = client.post("/api/v1/gps/rider/problem", headers=rider,
                              json={**base, "category": "traffic"})
        assert problem.status_code == 200
        assert client.post("/api/v1/gps/rider/problem", headers=rider,
                           json={**base, "category": "traffic"}).status_code == 429
        assert client.get("/api/v1/gps/dispatcher/problems", headers=admin).json()["problems"][0]["category"] == "traffic"
        assert client.post("/api/v1/gps/rider/stop", headers=rider, json={}).status_code == 200
        assert client.get("/api/v1/gps/dispatcher/locations", headers=admin).json()["positions"][0]["status"] == "offline"

        historical = client.post("/api/v1/orders/upload", files={"file": ("old.csv", old_sample, "text/csv")})
        assert historical.status_code == 200
        assert client.get("/api/v1/gps/rider/me", headers=rider).status_code == 409
        assert client.get("/api/v1/gps/dispatcher/locations", headers=admin).status_code == 409


def test_gps_last_known_location_expires() -> None:
    tracker = GpsTracker()
    tracker.record("R1", "B1", "S1", 12.91, 77.64, 5, datetime.now(timezone.utc))
    tracker._points["R1"]["received_mono"] -= 70
    assert tracker.list_for_plan("B1", "S1", {"R1"})[0]["status"] == "stale"
    tracker._points["R1"]["received_mono"] -= 250
    assert tracker.list_for_plan("B1", "S1", {"R1"})[0]["status"] == "offline"
    tracker._points["R1"]["received_mono"] -= 600
    assert tracker.list_for_plan("B1", "S1", {"R1"}) == []


def test_synthetic_movement_and_plan_isolation(monkeypatch):
    from datetime import timedelta
    import backend.gps as gps
    clock = [1000.0]
    monkeypatch.setattr(gps.time, "monotonic", lambda: clock[0])
    tracker = GpsTracker()
    captured = datetime.now(timezone.utc) - timedelta(seconds=15)
    first = tracker.record("R1", "batch", "plan", 12.9, 77.6, 8, captured)
    assert first["status"] == "live" and first["age_seconds"] >= 15
    clock[0] += 6
    next_point = tracker.record("R1", "batch", "plan", 12.901, 77.602, 7, captured + timedelta(seconds=6))
    assert next_point["lat"] != first["lat"]
    clock[0] += 6
    with pytest.raises(HTTPException) as rejected:
        tracker.record("R1", "batch", "plan", 12.9, 77.6, 8, captured)
    assert rejected.value.status_code == 409
    assert tracker.list_for_plan("batch", "plan", {"R1"})[0]["lat"] == next_point["lat"]
    assert tracker.list_for_plan("batch", "other-plan", {"R1"}) == []
    assert tracker.list_for_plan("other-batch", "plan", {"R1"}) == []
    assert tracker.list_for_plan("batch", "plan", {"R2"}) == []
    tracker.stop("R1")
    assert tracker.list_for_plan("batch", "plan", {"R1"})[0]["status"] == "offline"
    clock[0] += 901
    tracker.purge_expired()
    assert tracker.list_for_plan("batch", "plan", {"R1"}) == []


def test_delayed_gps_sample_does_not_appear_fresh():
    from datetime import timedelta
    tracker = GpsTracker()
    result = tracker.record("R1", "B", "S", 12.91, 77.64, 5,
                            datetime.now(timezone.utc) - timedelta(seconds=95))
    assert result["age_seconds"] >= 95
    assert result["status"] == "stale"
