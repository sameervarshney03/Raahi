"""Public demo deployment boundaries and fresh startup."""

from __future__ import annotations

from dataclasses import replace

import pytest
from fastapi.testclient import TestClient

from backend.main import create_app
from raahi.models import ScenarioSettings
from raahi.travel import validate_public_routing_settings


def test_public_demo_startup_cors_and_upload_guard(tmp_path, monkeypatch):
    monkeypatch.setenv("RAAHI_PUBLIC_DEMO", "1")
    monkeypatch.setenv("RAAHI_CORS_ORIGINS", "https://raahi.example.com")
    with TestClient(create_app(db_path=tmp_path / "fresh.sqlite3")) as client:
        health = client.get("/api/v1/health")
        assert health.status_code == 200
        assert health.json()["order_count"] == 60
        assert health.json()["risk_model_available"] is True
        token = client.get("/api/v1/customer/tokens").json()["tokens"][0]["token"]
        tracking = client.get(f"/api/v1/customer/track/{token}").json()
        assert tracking["dataset_kind"] == "synthetic"
        assert "Notifications are simulated" in tracking["simulated_notice"]

        preflight = client.options(
            "/api/v1/optimise",
            headers={
                "Origin": "https://raahi.example.com",
                "Access-Control-Request-Method": "POST",
                "Access-Control-Request-Headers": "x-raahi-session",
            },
        )
        assert preflight.headers["access-control-allow-origin"] == "https://raahi.example.com"
        assert "x-raahi-session" in preflight.headers["access-control-allow-headers"]
        unknown_origin = client.options(
            "/api/v1/optimise",
            headers={
                "Origin": "https://unlisted.example.com",
                "Access-Control-Request-Method": "POST",
            },
        )
        assert "access-control-allow-origin" not in unknown_origin.headers
        upload = client.post(
            "/api/v1/orders/upload",
            files={"file": ("orders.csv", b"x", "text/csv")},
            headers={"Origin": "https://raahi.example.com"},
        )
        assert upload.status_code == 403
        assert upload.headers["access-control-allow-origin"] == "https://raahi.example.com"
        assert client.post("/api/v1/optimise", json={"sync": True}).status_code == 400


def test_public_osrm_destination_is_exactly_allowlisted(monkeypatch):
    monkeypatch.setenv("RAAHI_PUBLIC_DEMO", "1")
    safe = replace(ScenarioSettings(), routing_provider="osrm")
    validate_public_routing_settings(safe)
    for destination in ("http://127.0.0.1:5000", "https://router.project-osrm.org.attacker.test", "https://router.project-osrm.org@attacker.test"):
        with pytest.raises(ValueError):
            validate_public_routing_settings(replace(safe, osrm_base_url=destination))
