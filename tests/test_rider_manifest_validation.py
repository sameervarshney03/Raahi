"""Rider CSV preflight is read-only and reports actionable structural errors."""

from __future__ import annotations

from fastapi.testclient import TestClient

from backend.main import create_app
from raahi.rider_inputs import validate_riders_csv_text

HEADER = (
    "rider_id,shift_start_ist,shift_end_ist,capacity_g,vehicle_category,"
    "payment_model,active_rate_per_min_rs,fixed_shift_pay_rs,depot_id\n"
)
ROW = "R1,09:00,18:00,15000,two_wheeler_ice,active_route,2.0,1080.0,HUB_HSR\n"


def test_valid_manifest_and_row_errors() -> None:
    summary, errors = validate_riders_csv_text(HEADER + ROW)
    assert errors == []
    assert summary == {
        "total_records": 1, "valid_records": 1, "invalid_records": 0,
        "duplicate_records": 0, "manual_correction_records": 0,
    }

    bad = (
        HEADER + ROW
        + "R1,18:00,09:00,-2,two_wheeler_ice,active_route,NaN,1080.0,HUB_HSR\n"
        + "R3,09:00,18:00,15000,two_wheeler_ev,fixed_shift,0,1080,HUB_HSR,extra\n"
    )
    summary, errors = validate_riders_csv_text(bad)
    assert summary == {
        "total_records": 3, "valid_records": 1, "invalid_records": 2,
        "duplicate_records": 1, "manual_correction_records": 2,
    }
    assert {e.column for e in errors} >= {"rider_id", "shift_end_ist", "capacity_g", "active_rate_per_min_rs", "*"}


def test_manifest_structure_and_contact_details() -> None:
    summary, errors = validate_riders_csv_text(HEADER + ROW.replace("R1", "someone@example.com", 1))
    assert summary is not None and summary["invalid_records"] == 1
    assert "someone@example.com" not in repr(errors)
    assert any(e.column == "rider_id" for e in errors)

    for rider_id in ("Amit Sharma", "R01", "driver-1"):
        summary, errors = validate_riders_csv_text(HEADER + ROW.replace("R1,", f"{rider_id},", 1))
        assert summary is not None and summary["invalid_records"] == 1
        assert any(e.column == "rider_id" for e in errors)
        assert rider_id not in repr(errors)

    summary, errors = validate_riders_csv_text(HEADER + '"unfinished\n')
    assert summary is None and any("Malformed CSV" in e.cause for e in errors)
    summary, errors = validate_riders_csv_text(HEADER.replace("depot_id", "unknown_field") + ROW)
    assert summary is not None and summary["invalid_records"] == 1
    assert any(e.row_number == 1 for e in errors)


def test_rider_preflight_api_never_changes_active_batch(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("RAAHI_PUBLIC_DEMO", "1")
    monkeypatch.setenv("RAAHI_ALLOW_CSV_UPLOADS", "1")
    with TestClient(create_app(db_path=tmp_path / "rider-preflight.sqlite3")) as client:
        headers = {"X-Raahi-Session": "ab" * 16}
        before = client.get("/api/v1/health", headers=headers).json()
        good = client.post("/api/v1/riders/validate", files={"file": ("riders.csv", (HEADER + ROW).encode(), "text/csv")}, headers=headers)
        assert good.status_code == 200
        assert good.json()["validation_summary"]["valid_records"] == 1
        assert "No roster was imported" in good.json()["detail"]

        bad = client.post("/api/v1/riders/validate", files={"file": ("riders.csv", (HEADER + ROW.replace("15000", "-1")).encode(), "text/csv")}, headers=headers)
        assert bad.status_code == 422
        assert bad.json()["detail"]["validation_summary"]["invalid_records"] == 1
        after = client.get("/api/v1/health", headers=headers).json()
        assert (before["active_batch_id"], before["order_count"]) == (after["active_batch_id"], after["order_count"])

    monkeypatch.setenv("RAAHI_ALLOW_CSV_UPLOADS", "0")
    with TestClient(create_app(db_path=tmp_path / "rider-disabled.sqlite3")) as client:
        response = client.post("/api/v1/riders/validate", files={"file": ("riders.csv", (HEADER + ROW).encode(), "text/csv")})
        assert response.status_code == 403
