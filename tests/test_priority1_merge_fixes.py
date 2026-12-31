"""Regression tests for the four Priority 1 pre-merge review findings."""
import json
import sqlite3
from dataclasses import replace

import pytest
from fastapi.testclient import TestClient

from backend.config import is_public_demo
from backend.main import create_app
from raahi.amazon_evidence import amazon_evidence
from raahi.amazon_routing_evidence import amazon_routing_evidence
from raahi.fixtures import three_parcel_fixture_orders
from raahi.live.disruptions import apply_matrix_perturbations
from raahi.live.replanning import _extend_matrix_with_virtual_nodes
from raahi.models import ScenarioSettings, TravelMatrix
from raahi.regions import available_scenarios, load_regional_fixture
from raahi.travel import validate_public_routing_settings
from test_amazon_risk import _write_artifacts
from test_regional_scenarios import _test_fixture


def test_virtual_traffic_edges_respect_exact_location():
    ids = ["E1", "E10", "E2"]
    coords = {"E1": (30.40, -97.70), "E10": (30.41, -97.71), "E2": (30.42, -97.72)}
    base = TravelMatrix(ids, coords, [[0 if i == j else 100 for j in range(3)] for i in range(3)],
                        [[0 if i == j else 10 for j in range(3)] for i in range(3)],
                        "offline", "car", "m/s", "2026-12-31")
    zone = [{"area": "E1", "multiplier": 2, "exact_location": True}]
    settings = ScenarioSettings(region_id="austin", city="Austin", timezone="America/Chicago")
    virtual = [("CUR_R1", 30.43, -97.73), ("CUR_R2", *coords["E1"])]
    clean = _extend_matrix_with_virtual_nodes(base, virtual, settings)
    effective = apply_matrix_perturbations(base, [], zone)
    result = _extend_matrix_with_virtual_nodes(effective, virtual, settings, traffic_multipliers=zone)
    assert result.duration_s[3][1] == clean.duration_s[3][1]  # E10 unaffected
    assert result.duration_s[1][3] == clean.duration_s[1][3]
    assert result.duration_s[3][0] == 2 * clean.duration_s[3][0]  # E1 affected
    assert result.duration_s[4][3] == 2 * clean.duration_s[4][3]  # alias of E1
    assert result.duration_s[0][1] == effective.duration_s[0][1]  # no double scaling


@pytest.mark.parametrize("flag", ["1", " 1 ", "1\n"])
def test_public_guard_consistent_across_boundaries(monkeypatch, tmp_path, flag):
    _test_fixture(tmp_path)
    _write_artifacts(tmp_path, three_parcel_fixture_orders())
    monkeypatch.setenv("RAAHI_REGIONAL_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("RAAHI_AMAZON_RISK_DIR", str(tmp_path))
    monkeypatch.setenv("RAAHI_AMAZON_ROUTING_DIR", str(tmp_path))
    monkeypatch.setenv("RAAHI_PUBLIC_DEMO", flag)
    monkeypatch.setenv("RAAHI_OFFLINE_DEMO", "0")
    assert is_public_demo()
    assert [r["id"] for r in available_scenarios() if r["available"]] == ["bengaluru"]
    with pytest.raises(ValueError):
        load_regional_fixture("austin")
    assert not amazon_evidence(ScenarioSettings(), [], "test")["available"]
    # Routing evidence must be denied before trying to read any local report.
    assert "not configured" in amazon_routing_evidence()["reason"]
    with pytest.raises(ValueError, match="not approved"):
        validate_public_routing_settings(replace(ScenarioSettings(), routing_provider="osrm",
                                                 osrm_base_url="https://not-allowed.example"))


@pytest.mark.parametrize("bad", ["null_test", "missing_model", "string_metric", "nonfinite", "null_calibration", "bad_sensitivity"])
def test_malformed_risk_evidence_fails_closed(monkeypatch, tmp_path, bad):
    orders = three_parcel_fixture_orders()
    _write_artifacts(tmp_path, orders)
    monkeypatch.setenv("RAAHI_PUBLIC_DEMO", "0")
    monkeypatch.setenv("RAAHI_AMAZON_RISK_DIR", str(tmp_path))
    p = tmp_path / "amazon_risk_evaluation.json"
    report = json.loads(p.read_text())
    if bad == "null_test": report["test"] = None
    elif bad == "missing_model": del report["test"]["selected_model"]
    elif bad == "string_metric": report["test"]["selected_model"]["roc_auc"] = "0.7"
    elif bad == "nonfinite": report["extra"] = float("nan")
    elif bad == "null_calibration": report["calibration_bands"] = None
    else: report["sensitivity"] = None
    p.write_text(json.dumps(report))
    value = amazon_evidence(ScenarioSettings(), orders, "test")
    assert value["available"] is False and "evaluation" not in value


def test_region_snapshot_failure_rolls_back_batch_and_preserves_active(monkeypatch, tmp_path):
    monkeypatch.setenv("RAAHI_PUBLIC_DEMO", "0")
    monkeypatch.setenv("RAAHI_OFFLINE_DEMO", "1")
    monkeypatch.setenv("RAAHI_REGIONAL_DATA_DIR", str(tmp_path))
    _test_fixture(tmp_path)
    db = tmp_path / "atomic.sqlite3"
    with TestClient(create_app(db)) as client:
        assert client.post("/api/v1/regions/austin/load").status_code == 200
        before = client.get("/api/v1/health").json()
        service = client.app.state.raahi_service
        batches_before = service.storage.list_batches()
        with sqlite3.connect(db) as conn:
            conn.execute("CREATE TRIGGER reject_snapshot BEFORE INSERT ON plan_snapshots BEGIN SELECT RAISE(ABORT, 'test write failure'); END")
        for target in ("austin", "bengaluru"):
            failed = client.post(f"/api/v1/regions/{target}/load")
            assert failed.status_code == 503, failed.text
            assert client.get("/api/v1/health").json()["active_batch_id"] == before["active_batch_id"]
            assert service.storage.list_batches() == batches_before
        with sqlite3.connect(db) as conn:
            conn.execute("DROP TRIGGER reject_snapshot")
        assert client.post("/api/v1/regions/bengaluru/load").status_code == 200
        assert client.get("/api/v1/health").json()["region"]["id"] == "bengaluru"


def test_public_api_whitespace_flag_cannot_load_private_fixture(monkeypatch, tmp_path):
    _test_fixture(tmp_path)
    _write_artifacts(tmp_path, three_parcel_fixture_orders())
    monkeypatch.setenv("RAAHI_REGIONAL_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("RAAHI_AMAZON_RISK_DIR", str(tmp_path))
    monkeypatch.setenv("RAAHI_AMAZON_ROUTING_DIR", str(tmp_path))
    monkeypatch.setenv("RAAHI_PUBLIC_DEMO", " 1 ")
    monkeypatch.setenv("RAAHI_OFFLINE_DEMO", "0")
    with TestClient(create_app(tmp_path / "public.sqlite3")) as client:
        assert client.get("/api/v1/health").json()["public_demo"] is True
        assert [r["id"] for r in client.get("/api/v1/regions").json()["regions"] if r["available"]] == ["bengaluru"]
        assert client.post("/api/v1/regions/austin/load").status_code == 422
        for path in ("risk/amazon-evidence", "benchmarks/amazon-routing"):
            response = client.get("/api/v1/" + path)
            assert response.status_code == 200 and response.json()["available"] is False


def test_malformed_risk_api_returns_unavailable_instead_of_bad_payload(monkeypatch, tmp_path):
    _write_artifacts(tmp_path, three_parcel_fixture_orders())
    p = tmp_path / "amazon_risk_evaluation.json"
    report = json.loads(p.read_text())
    report["test"] = None
    p.write_text(json.dumps(report))
    monkeypatch.setenv("RAAHI_PUBLIC_DEMO", "0")
    monkeypatch.setenv("RAAHI_OFFLINE_DEMO", "1")
    monkeypatch.setenv("RAAHI_AMAZON_RISK_DIR", str(tmp_path))
    with TestClient(create_app(tmp_path / "malformed.sqlite3")) as client:
        response = client.get("/api/v1/risk/amazon-evidence")
        assert response.status_code == 200 and response.json()["available"] is False
        assert "evaluation" not in response.json()
