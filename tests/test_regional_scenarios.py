from dataclasses import replace
import json
from pathlib import Path

from fastapi.testclient import TestClient

from backend.main import create_app
from raahi.fixtures import three_parcel_fixture_orders
from raahi.inputs import orders_to_csv_bytes
from raahi.regions import available_scenarios, load_regional_fixture
from raahi.storage import _settings_from_dict


def _test_fixture(tmp_path):
    folder = tmp_path / "all_cities"
    folder.mkdir()
    # Independently fabricated coordinates for a unit test, not Amazon records.
    orders = [
        replace(o, lat=30.44, lon=-97.70)
        for o in three_parcel_fixture_orders()
    ]
    f = folder / "amazon_austin_scenario_orders.csv"
    f.write_bytes(orders_to_csv_bytes(orders))
    (folder / "manifest.json").write_text(json.dumps({"sample_routes": [{
        "city": "Austin", "timezone": "America/Chicago", "station_code": "TEST",
        "file": f.name, "depot_lat": 30.45, "depot_lon": -97.71, "n": 3,
        "local_date": orders[0].date,
    }]}), encoding="utf-8")
    return f


def test_default_and_missing_config(monkeypatch):
    monkeypatch.delenv("RAAHI_REGIONAL_DATA_DIR", raising=False)
    assert [x["id"] for x in available_scenarios() if x["available"]] == ["bengaluru"]
    assert _settings_from_dict({}).region_id == "bengaluru"
    assert _settings_from_dict({}).timezone == "Asia/Kolkata"


def test_regional_api_and_failed_switch_preserves_active(monkeypatch, tmp_path):
    monkeypatch.setenv("RAAHI_PUBLIC_DEMO", "0")
    monkeypatch.setenv("RAAHI_REGIONAL_DATA_DIR", str(tmp_path))
    f = _test_fixture(tmp_path)
    with TestClient(create_app(tmp_path / "regional.sqlite")) as client:
        old = client.get("/api/v1/health").json()
        assert old["region"]["id"] == "bengaluru"
        assert client.post("/api/v1/regions/not-a-city/load").status_code == 422
        assert client.get("/api/v1/health").json()["active_batch_id"] == old["active_batch_id"]
        response = client.post("/api/v1/regions/austin/load")
        assert response.status_code == 200, response.text
        active = client.get("/api/v1/health").json()
        assert active["dataset_kind"] == "amazon_augmented"
        assert active["region"]["timezone"] == "America/Chicago"
        assert active["order_count"] == 3
        snapshot = client.get("/api/v1/scenarios").json()
        assert snapshot["settings"]["depot_id"] == "HUB_TEST"
        geometry = client.get("/api/v1/routes/geometry").json()
        assert geometry["depot"]["lon"] == -97.71
        geo = client.get("/api/v1/analytics/geo").json()
        assert geo["data_origin"] == "Amazon augmented simulation"
        assert all("of hub" in n["sector"] for n in geo["nodes"])
        f.write_text("invalid", encoding="utf-8")
        assert client.post("/api/v1/regions/austin/load").status_code == 422
        assert client.get("/api/v1/health").json()["active_batch_id"] == active["active_batch_id"]
        assert client.post("/api/v1/regions/bengaluru/load").status_code == 200
        assert client.get("/api/v1/health").json()["order_count"] == 60


def test_public_mode_does_not_offer_regional_data(monkeypatch, tmp_path):
    _test_fixture(tmp_path)
    monkeypatch.setenv("RAAHI_PUBLIC_DEMO", "1")
    monkeypatch.setenv("RAAHI_REGIONAL_DATA_DIR", str(tmp_path))
    assert [x["id"] for x in available_scenarios() if x["available"]] == ["bengaluru"]
