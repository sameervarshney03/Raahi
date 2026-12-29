"""Private mode access is enforced at API boundary, not just navigation."""
import hashlib
import json
import secrets

import pytest
from fastapi.testclient import TestClient

from backend.access import COOKIE
from backend.main import create_app


def _configure(monkeypatch):
    dispatcher, rider = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
    monkeypatch.setenv("RAAHI_PUBLIC_DEMO", "0")
    monkeypatch.setenv("RAAHI_PRIVATE_ACCESS", "1")
    monkeypatch.setenv("RAAHI_PRIVATE_ALLOW_HTTP_LOOPBACK", "0")
    monkeypatch.setenv("RAAHI_PRIVATE_DISPATCHER_TOKEN_HASH", hashlib.sha256(dispatcher.encode()).hexdigest())
    monkeypatch.setenv("RAAHI_PRIVATE_RIDER_TOKEN_HASHES", json.dumps({"R1": hashlib.sha256(rider.encode()).hexdigest()}))
    return dispatcher, rider


def test_private_role_gate_and_own_order_outcomes(tmp_path, monkeypatch):
    dispatcher, rider = _configure(monkeypatch)
    app = create_app(db_path=tmp_path / "private.sqlite3")
    with TestClient(app, base_url="https://testserver") as client:
        assert client.get("/api/v1/auth/session").json() == {"enabled": True, "role": None, "rider_id": None}
        for path in ("health", "orders", "riders/assignments", "exports/manifest", "customer/tokens"):
            assert client.get("/api/v1/" + path).status_code == 401
        assert client.post("/api/v1/optimise", json={}).status_code == 401
        assert client.post("/api/v1/auth/login", json={"token": "wrong"}).status_code == 401
        response = client.post("/api/v1/auth/login", json={"token": dispatcher}, headers={"Origin": "https://evil.invalid"})
        assert response.status_code == 403
        response = client.post("/api/v1/auth/login", json={"token": dispatcher})
        assert response.json()["role"] == "dispatcher"
        cookie = response.headers["set-cookie"]
        assert "HttpOnly" in cookie and "Secure" in cookie and "SameSite=strict" in cookie
        assert client.get("/api/v1/orders").status_code == 200
        all_riders = client.get("/api/v1/riders/assignments").json()["riders"]
        other = next(oid for r in all_riders if r["rider_id"] != "R1" for s in r["stops"] for oid in s["order_ids"])
        assert client.get("/api/v1/auth/rider/manifest").status_code == 403
        old_cookie = client.cookies.get(COOKIE)
        assert client.post("/api/v1/auth/logout").status_code == 200
        assert client.get("/api/v1/orders", headers={"Cookie": f"{COOKIE}={old_cookie}"}).status_code == 401

        assert client.post("/api/v1/auth/login", json={"token": rider}).json()["rider_id"] == "R1"
        for path in ("orders", "riders/assignments?rider_id=R1", "rider/outcomes", "exports/manifest", "sim/state"):
            assert client.get("/api/v1/" + path).status_code == 403
        assert client.post("/api/v1/optimise", json={}).status_code == 403
        view = client.get("/api/v1/auth/rider/manifest?rider_id=R2").json()
        assert {r["rider_id"] for r in view["riders"]} == {"R1"}
        assert "unassigned" not in view
        own = view["riders"][0]["stops"][0]["order_ids"][0]
        payload = {"batch_id": view["batch_id"], "snapshot_id": view["snapshot_id"], "status": "delivered"}
        assert client.post("/api/v1/auth/rider/outcome", json={**payload, "order_id": other}).status_code == 403
        assert client.post("/api/v1/auth/rider/outcome", json={**payload, "snapshot_id": "old", "order_id": own}).status_code == 409
        assert client.post("/api/v1/auth/rider/outcome", json={**payload, "order_id": own}).status_code == 200
        refreshed = client.get("/api/v1/auth/rider/manifest").json()
        assert next(p for s in refreshed["riders"][0]["stops"] for p in s["parcels"] if p["order_id"] == own)["delivery_status"] == "delivered"
        access = app.state.private_access
        with access.lock:
            for k, (principal, _) in access.sessions.items():
                access.sessions[k] = (principal, 0)
        assert client.get("/api/v1/auth/rider/manifest").status_code == 401


def test_private_configuration_fails_closed(tmp_path, monkeypatch):
    _configure(monkeypatch)
    monkeypatch.setenv("RAAHI_PUBLIC_DEMO", "1")
    with pytest.raises(ValueError, match="mutually exclusive"):
        create_app(db_path=tmp_path / "conflict.sqlite3")
    monkeypatch.setenv("RAAHI_PUBLIC_DEMO", "0")
    monkeypatch.setenv("RAAHI_PRIVATE_DISPATCHER_TOKEN_HASH", "invalid")
    with pytest.raises(ValueError, match="dispatcher token"):
        create_app(db_path=tmp_path / "invalid.sqlite3")


def test_http_denied_and_public_default_unchanged(tmp_path, monkeypatch):
    dispatcher, _ = _configure(monkeypatch)
    with TestClient(create_app(db_path=tmp_path / "http.sqlite3")) as client:
        assert client.post("/api/v1/auth/login", json={"token": dispatcher}).status_code == 403
        assert client.get("/api/v1/orders").status_code == 403
    monkeypatch.setenv("RAAHI_PRIVATE_ACCESS", "0")
    with TestClient(create_app(db_path=tmp_path / "local.sqlite3")) as client:
        assert client.get("/api/v1/auth/session").json()["enabled"] is False
        assert client.get("/api/v1/health").status_code == 200
        assert client.post("/api/v1/auth/login", json={"token": dispatcher}).status_code == 404
