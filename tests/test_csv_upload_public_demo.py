"""Comprehensive regression tests for controlled CSV uploads in public demo mode."""

from __future__ import annotations

import csv
import hashlib
import io
import logging
import threading
import time
from pathlib import Path

from fastapi.testclient import TestClient

from backend.main import create_app
from raahi.inputs import REQUIRED_COLUMNS

ROOT = Path(__file__).resolve().parent.parent
SAMPLE_20_PATH = ROOT / "data" / "demo" / "sample_20_orders.csv"


def _sid(label: str) -> str:
    return hashlib.md5(label.encode("utf-8")).hexdigest()


def _make_csv_bytes(rows: list[dict[str, object]], columns: list[str] | None = None) -> bytes:
    cols = columns or list(REQUIRED_COLUMNS)
    buf = io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=cols)
    writer.writeheader()
    for r in rows:
        writer.writerow(r)
    return buf.getvalue().encode("utf-8")


def _sample_row(order_id: str, **overrides: object) -> dict[str, object]:
    base: dict[str, object] = {
        "order_id": order_id,
        "date": "2026-03-10",
        "entrance_id": "E17",
        "lat": 12.9165,
        "lon": 77.6435,
        "weight_g": 750,
        "window_start": "09:00",
        "window_end": "12:00",
        "payment": "COD",
        "address_type": "home",
        "address_complete": 1,
        "prior_attempts": 1,
        "prior_failures": 0,
        "preferred_slot": "morning",
    }
    base.update(overrides)
    return base


def test_csv_upload_feature_flag_combinations(tmp_path, monkeypatch):
    # 1. Public demo ON + uploads unset -> disabled (403)
    monkeypatch.setenv("RAAHI_PUBLIC_DEMO", "1")
    monkeypatch.delenv("RAAHI_ALLOW_CSV_UPLOADS", raising=False)
    with TestClient(create_app(db_path=tmp_path / "d1.sqlite3")) as client:
        h = client.get("/api/v1/health").json()
        assert h["public_demo"] is True
        assert h["csv_uploads_allowed"] is False
        assert h["dataset_kind"] == "synthetic"
        resp = client.post(
            "/api/v1/orders/upload",
            files={"file": ("orders.csv", b"order_id\n", "text/csv")},
        )
        assert resp.status_code == 403

    # 2. Public demo ON + uploads explicitly 0 -> disabled (403)
    monkeypatch.setenv("RAAHI_ALLOW_CSV_UPLOADS", "0")
    with TestClient(create_app(db_path=tmp_path / "d2.sqlite3")) as client:
        h = client.get("/api/v1/health").json()
        assert h["csv_uploads_allowed"] is False
        resp = client.post(
            "/api/v1/orders/upload",
            files={"file": ("orders.csv", b"order_id\n", "text/csv")},
        )
        assert resp.status_code == 403

    # 3. Public demo ON + uploads 1 -> enabled
    monkeypatch.setenv("RAAHI_ALLOW_CSV_UPLOADS", "1")
    with TestClient(create_app(db_path=tmp_path / "d3.sqlite3")) as client:
        h = client.get("/api/v1/health").json()
        assert h["public_demo"] is True
        assert h["csv_uploads_allowed"] is True

    # 4. Public demo OFF + uploads 0 -> explicitly disabled
    monkeypatch.setenv("RAAHI_PUBLIC_DEMO", "0")
    monkeypatch.setenv("RAAHI_ALLOW_CSV_UPLOADS", "0")
    with TestClient(create_app(db_path=tmp_path / "d4.sqlite3")) as client:
        h = client.get("/api/v1/health").json()
        assert h["public_demo"] is False
        assert h["csv_uploads_allowed"] is False
        resp = client.post(
            "/api/v1/orders/upload",
            files={"file": ("orders.csv", b"order_id\n", "text/csv")},
        )
        assert resp.status_code == 403

    # 5. Public demo OFF + uploads unset -> enabled local mode
    monkeypatch.delenv("RAAHI_ALLOW_CSV_UPLOADS", raising=False)
    with TestClient(create_app(db_path=tmp_path / "d5.sqlite3")) as client:
        h = client.get("/api/v1/health").json()
        assert h["public_demo"] is False
        assert h["csv_uploads_allowed"] is True


def test_sample_csv_download_upload_optimisation_and_reset(tmp_path, monkeypatch, caplog):
    monkeypatch.setenv("RAAHI_PUBLIC_DEMO", "1")
    monkeypatch.setenv("RAAHI_ALLOW_CSV_UPLOADS", "1")

    sample_bytes = SAMPLE_20_PATH.read_bytes()
    assert len(sample_bytes) > 500

    with TestClient(create_app(db_path=tmp_path / "public.sqlite3")) as client:
        sess_headers = {"X-Raahi-Session": _sid("sess-sample-flow")}

        # Sample CSV download endpoint works
        dl = client.get("/api/v1/orders/sample", headers=sess_headers)
        assert dl.status_code == 200
        assert "sample_20_orders.csv" in dl.headers.get("content-disposition", "")
        assert dl.content == sample_bytes

        # Upload sample 20-order CSV
        with caplog.at_level(logging.INFO):
            up = client.post(
                "/api/v1/orders/upload",
                files={"file": ("sample_20_orders.csv", sample_bytes, "text/csv")},
                headers=sess_headers,
            )
        assert up.status_code == 200, up.text
        payload = up.json()
        assert payload["order_count"] == 20
        assert payload["data_quality_report"]["row_count"] == 20
        assert payload["validation_summary"] == {
            "total_records": 20,
            "valid_records": 20,
            "invalid_records": 0,
            "duplicate_records": 0,
            "manual_correction_records": 0,
        }
        # Ensure raw uploaded CSV contents are not logged
        for rec in caplog.records:
            assert "SMP201" not in rec.getMessage()

        # Verify all dashboard endpoints reflect 20 orders & custom dataset metadata
        health = client.get("/api/v1/health", headers=sess_headers).json()
        assert health["order_count"] == 20
        assert health["dataset_kind"] == "custom"
        assert health["dataset_name"] == "sample_20_orders.csv"

        orders = client.get("/api/v1/orders?page_size=50", headers=sess_headers).json()
        assert orders["total"] == 20
        assert orders["items"][0]["order_id"].startswith("SMP")

        compare = client.get("/api/v1/plans/compare", headers=sess_headers).json()
        assert len(compare["plans"]) >= 4
        plan_d = next(p for p in compare["plans"] if p["plan_key"] == "D")
        assert plan_d["assigned_count"] == 20
        assert plan_d["original_count"] == 20

        assignments = client.get("/api/v1/riders/assignments?plan=D", headers=sess_headers).json()
        assert sum(len(s["order_ids"]) for r in assignments["riders"] for s in r["stops"]) == 20

        risk = client.get("/api/v1/risk/predictions", headers=sess_headers).json()
        assert len(risk["parcel_scores"]) == 20

        cons = client.get("/api/v1/consolidation", headers=sess_headers).json()
        assert cons["original_parcel_count"] == 20
        assert cons["resulting_visits"] < 20

        roi = client.get("/api/v1/business/roi", headers=sess_headers).json()
        assert roi["is_synthetic_projection"] is False
        assert "temporary session CSV upload" in roi["disclaimer"]
        assert "n=20" in roi["assumptions"][0]["value"]

        sim = client.get("/api/v1/sim/state", headers=sess_headers).json()
        assert sum(len(st["order_ids"]) for st in sim["stop_markers"]) == 20
        token = client.get("/api/v1/customer/tokens", headers=sess_headers).json()["tokens"][0]["token"]
        tracking = client.get(f"/api/v1/customer/track/{token}", headers=sess_headers).json()
        assert tracking["dataset_kind"] == "custom"
        assert "Notifications are simulated" in tracking["simulated_notice"]

        # Export orders with formula protection check stays healthy
        exported = client.get("/api/v1/exports/orders?plan=D", headers=sess_headers)
        assert exported.status_code == 200
        assert "SMP201" in exported.text

        # Reset restores the 60-order synthetic demo cleanly
        rst = client.post("/api/v1/demo/reset", headers=sess_headers)
        assert rst.status_code == 200
        assert rst.json()["order_count"] == 60

        health_after = client.get("/api/v1/health", headers=sess_headers).json()
        assert health_after["order_count"] == 60
        assert health_after["dataset_kind"] == "synthetic"
        orders_after = client.get("/api/v1/orders", headers=sess_headers).json()
        assert orders_after["total"] == 60


def test_csv_validation_rejections_preserve_active_batch(tmp_path, monkeypatch):
    monkeypatch.setenv("RAAHI_PUBLIC_DEMO", "1")
    monkeypatch.setenv("RAAHI_ALLOW_CSV_UPLOADS", "1")

    with TestClient(create_app(db_path=tmp_path / "val.sqlite3")) as client:
        # Use distinct sessions per upload burst so 5/min session limit isn't tripped
        # Check invalid cases and preserve existing dataset
        # 1. Invalid file format
        r_ext = client.post(
            "/api/v1/orders/upload",
            files={"file": ("orders.txt", b"hello", "text/plain")},
            headers={"X-Raahi-Session": _sid("s-val-1")},
        )
        assert r_ext.status_code == 415

        # 2. Exceeding 2 MB
        too_big = b"a," * (1024 * 1024 + 512)
        r_big = client.post(
            "/api/v1/orders/upload",
            files={"file": ("huge.csv", too_big, "text/csv")},
            headers={"X-Raahi-Session": _sid("s-val-2")},
        )
        assert r_big.status_code == 413

        # 3. Empty CSV
        r_empty = client.post(
            "/api/v1/orders/upload",
            files={"file": ("empty.csv", b"", "text/csv")},
            headers={"X-Raahi-Session": _sid("s-val-3")},
        )
        assert r_empty.status_code == 422

        # 4. Missing required columns
        r_cols = client.post(
            "/api/v1/orders/upload",
            files={"file": ("missing.csv", b"order_id,lat,lon\nX1,12.9,77.6\n", "text/csv")},
            headers={"X-Raahi-Session": _sid("s-val-4")},
        )
        assert r_cols.status_code == 422
        assert r_cols.json()["detail"]["errors"]

        # 5. Duplicate order IDs
        dup_csv = _make_csv_bytes([_sample_row("DUP1"), _sample_row("DUP1")])
        r_dup = client.post(
            "/api/v1/orders/upload",
            files={"file": ("dup.csv", dup_csv, "text/csv")},
            headers={"X-Raahi-Session": _sid("s-val-5")},
        )
        assert r_dup.status_code == 422
        assert r_dup.json()["detail"]["validation_summary"] == {
            "total_records": 2,
            "valid_records": 1,
            "invalid_records": 1,
            "duplicate_records": 1,
            "manual_correction_records": 1,
        }

        # 6. Invalid coordinates
        bad_coord = _make_csv_bytes([_sample_row("BADCOORD", lat=95.0)])
        r_coord = client.post(
            "/api/v1/orders/upload",
            files={"file": ("bad_coord.csv", bad_coord, "text/csv")},
            headers={"X-Raahi-Session": _sid("s-val-6")},
        )
        assert r_coord.status_code == 422

        # 7. Invalid time window
        bad_win = _make_csv_bytes([_sample_row("BADWIN", window_start="14:00", window_end="13:00")])
        r_win = client.post(
            "/api/v1/orders/upload",
            files={"file": ("bad_win.csv", bad_win, "text/csv")},
            headers={"X-Raahi-Session": _sid("s-val-7")},
        )
        assert r_win.status_code == 422

        # 8. More than 200 orders (201 rows)
        many_rows = [_sample_row(f"MANY{i:03d}") for i in range(201)]
        r_many = client.post(
            "/api/v1/orders/upload",
            files={"file": ("many.csv", _make_csv_bytes(many_rows), "text/csv")},
            headers={"X-Raahi-Session": _sid("s-val-8")},
        )
        assert r_many.status_code == 422

        # 9. A row longer than the header must not silently drop its extra cell.
        malformed_row = _make_csv_bytes([_sample_row("SHAPE1")]).decode("utf-8")
        malformed_row = malformed_row.rstrip("\r\n") + ",unexpected\n"
        r_shape = client.post(
            "/api/v1/orders/upload",
            files={"file": ("shape.csv", malformed_row.encode("utf-8"), "text/csv")},
            headers={"X-Raahi-Session": _sid("s-val-9")},
        )
        assert r_shape.status_code == 422
        assert any("extra cell" in e["cause"] for e in r_shape.json()["detail"]["errors"])
        assert client.get("/api/v1/health", headers={"X-Raahi-Session": _sid("s-val-9")}).json()["order_count"] == 60

        # 10. Unsupported fields must not be silently dropped on import.
        unsupported = _make_csv_bytes([_sample_row("UNKNOWN1")]).decode("utf-8").splitlines()
        extra_header_csv = (unsupported[0] + ",volume_cm3\n" + unsupported[1] + ",1500\n").encode("utf-8")
        r_unsupported = client.post(
            "/api/v1/orders/upload",
            files={"file": ("unsupported.csv", extra_header_csv, "text/csv")},
            headers={"X-Raahi-Session": _sid("s-val-10")},
        )
        assert r_unsupported.status_code == 422
        assert any("Unsupported column" in e["cause"] for e in r_unsupported.json()["detail"]["errors"])
        assert client.get("/api/v1/health", headers={"X-Raahi-Session": _sid("s-val-10")}).json()["order_count"] == 60

        # 11. Broken CSV quoting is a structured 422, with no misleading row count.
        broken_quotes = _make_csv_bytes([_sample_row("QUOTE1")]).decode("utf-8") + '"unfinished\n'
        r_quotes = client.post(
            "/api/v1/orders/upload",
            files={"file": ("quotes.csv", broken_quotes.encode("utf-8"), "text/csv")},
            headers={"X-Raahi-Session": _sid("s-val-11")},
        )
        assert r_quotes.status_code == 422
        assert any("Malformed CSV quoting" in e["cause"] for e in r_quotes.json()["detail"]["errors"])
        assert "validation_summary" not in r_quotes.json()["detail"]
        assert client.get("/api/v1/health", headers={"X-Raahi-Session": _sid("s-val-11")}).json()["order_count"] == 60

        # 12. An already completed order must not enter a new dispatch plan.
        completed = _make_csv_bytes([_sample_row("COMPLETED1")]).decode("utf-8").splitlines()
        completed_csv = (completed[0] + ",delivery_status\n" + completed[1] + ",completed\n").encode("utf-8")
        r_completed = client.post(
            "/api/v1/orders/upload",
            files={"file": ("completed.csv", completed_csv, "text/csv")},
            headers={"X-Raahi-Session": _sid("s-val-12")},
        )
        assert r_completed.status_code == 422
        assert any(e["column"] == "delivery_status" for e in r_completed.json()["detail"]["errors"])
        assert r_completed.json()["detail"]["validation_summary"]["invalid_records"] == 1
        assert client.get("/api/v1/health", headers={"X-Raahi-Session": _sid("s-val-12")}).json()["order_count"] == 60

        # Failed upload on a session preserves prior active data (here tested on s-val-6)
        assert client.get("/api/v1/health", headers={"X-Raahi-Session": _sid("s-val-6")}).json()["order_count"] == 60
        assert client.get("/api/v1/health", headers={"X-Raahi-Session": _sid("s-val-6")}).json()["dataset_kind"] == "synthetic"


def test_contact_details_in_csv_ids_do_not_enter_or_echo_from_upload(tmp_path, monkeypatch):
    monkeypatch.setenv("RAAHI_PUBLIC_DEMO", "1")
    monkeypatch.setenv("RAAHI_ALLOW_CSV_UPLOADS", "1")
    with TestClient(create_app(db_path=tmp_path / "contact.sqlite3")) as client:
        session = {"X-Raahi-Session": _sid("contact-validation")}
        unsafe = _make_csv_bytes([_sample_row("someone@example.com")])
        response = client.post(
            "/api/v1/orders/upload",
            files={"file": ("contact.csv", unsafe, "text/csv")},
            headers=session,
        )
        assert response.status_code == 422
        assert "someone@example.com" not in response.text
        assert any(e["column"] == "order_id" for e in response.json()["detail"]["errors"])
        health = client.get("/api/v1/health", headers=session).json()
        assert health["order_count"] == 60
        assert health["dataset_kind"] == "synthetic"


def test_session_isolation_between_two_independent_clients(tmp_path, monkeypatch):
    monkeypatch.setenv("RAAHI_PUBLIC_DEMO", "1")
    monkeypatch.setenv("RAAHI_ALLOW_CSV_UPLOADS", "1")

    sample_bytes = SAMPLE_20_PATH.read_bytes()
    with TestClient(create_app(db_path=tmp_path / "iso.sqlite3")) as client:
        sess_a = {"X-Raahi-Session": _sid("browser-alpha")}
        sess_b = {"X-Raahi-Session": _sid("browser-beta")}

        up_a = client.post(
            "/api/v1/orders/upload",
            files={"file": ("alpha_20.csv", sample_bytes, "text/csv")},
            headers=sess_a,
        )
        assert up_a.status_code == 200

        # Browser A sees 20 custom orders
        ha = client.get("/api/v1/health", headers=sess_a).json()
        assert ha["order_count"] == 20
        assert ha["dataset_kind"] == "custom"
        assert ha["dataset_name"] == "alpha_20.csv"

        # Browser B remains completely isolated on the 60-order synthetic demo
        hb = client.get("/api/v1/health", headers=sess_b).json()
        assert hb["order_count"] == 60
        assert hb["dataset_kind"] == "synthetic"
        ob = client.get("/api/v1/orders", headers=sess_b).json()
        assert ob["total"] == 60
        assert not any(it["order_id"].startswith("SMP") for it in ob["items"])


def test_upload_rate_limit_per_session(tmp_path, monkeypatch):
    monkeypatch.setenv("RAAHI_PUBLIC_DEMO", "1")
    monkeypatch.setenv("RAAHI_ALLOW_CSV_UPLOADS", "1")

    with TestClient(create_app(db_path=tmp_path / "rate.sqlite3")) as client:
        sess_rl = {"X-Raahi-Session": _sid("sess-rate-limit")}
        # First 5 upload attempts reach validation (422), 6th hits per-session 5/min limit (429)
        for idx in range(5):
            r = client.post(
                "/api/v1/orders/upload",
                files={"file": (f"bad_{idx}.csv", b"", "text/csv")},
                headers=sess_rl,
            )
            assert r.status_code == 422

        r6 = client.post(
            "/api/v1/orders/upload",
            files={"file": ("bad_5.csv", b"", "text/csv")},
            headers=sess_rl,
        )
        assert r6.status_code == 429
        assert "5 uploads per minute" in r6.json()["detail"]

        # An independent session can still attempt an upload cleanly
        r_other = client.post(
            "/api/v1/orders/upload",
            files={"file": ("other.csv", SAMPLE_20_PATH.read_bytes(), "text/csv")},
            headers={"X-Raahi-Session": _sid("sess-unblocked")},
        )
        assert r_other.status_code == 200


def test_backend_restart_and_session_ttl_expiry(tmp_path, monkeypatch):
    monkeypatch.setenv("RAAHI_PUBLIC_DEMO", "1")
    monkeypatch.setenv("RAAHI_ALLOW_CSV_UPLOADS", "1")
    monkeypatch.setenv("RAAHI_SESSION_TTL_SECONDS", "0.05")

    db_file = tmp_path / "ttl.sqlite3"
    sample_bytes = SAMPLE_20_PATH.read_bytes()

    victim_id = _sid("sess-ttl-victim")
    with TestClient(create_app(db_path=db_file)) as client:
        sess_a = {"X-Raahi-Session": victim_id}
        r = client.post(
            "/api/v1/orders/upload",
            files={"file": ("sample.csv", sample_bytes, "text/csv")},
            headers=sess_a,
        )
        assert r.status_code == 200

        session_db = tmp_path / "raahi_sessions" / f"{victim_id}.sqlite3"
        session_cache = tmp_path / "raahi_sessions" / f"{victim_id}_cache"
        assert session_db.exists()
        assert session_cache.exists()

        time.sleep(0.15)
        # Activity from another session triggers TTL pruning of sess-ttl-victim
        h_other = client.get("/api/v1/health", headers={"X-Raahi-Session": _sid("sess-trigger")})
        assert h_other.status_code == 200
        assert not session_db.exists()
        assert not session_cache.exists()

    # Simulated backend restart restores default synthetic state cleanly
    with TestClient(create_app(db_path=db_file)) as fresh_client:
        h = fresh_client.get("/api/v1/health", headers={"X-Raahi-Session": victim_id}).json()
        assert h["order_count"] == 60
        assert h["dataset_kind"] == "synthetic"


def test_upload_conflict_while_optimisation_job_running(tmp_path, monkeypatch):
    monkeypatch.setenv("RAAHI_PUBLIC_DEMO", "1")
    monkeypatch.setenv("RAAHI_ALLOW_CSV_UPLOADS", "1")

    with TestClient(create_app(db_path=tmp_path / "busy.sqlite3")) as client:
        # Touch session first so service instance exists in DemoSessions
        busy_id = _sid("sess-busy-job")
        sess_busy = {"X-Raahi-Session": busy_id}
        assert client.get("/api/v1/health", headers=sess_busy).status_code == 200

        svc = client.app.state.demo_sessions.get(busy_id)
        orig_compute = svc._compute_all_plans
        entered = threading.Event()
        release = threading.Event()

        def slow_compute(*args, **kwargs):
            entered.set()
            release.wait(timeout=5.0)
            return orig_compute(*args, **kwargs)

        monkeypatch.setattr(svc, "_compute_all_plans", slow_compute)

        opt = client.post("/api/v1/optimise", json={"sync": False}, headers=sess_busy)
        assert opt.status_code == 200
        assert entered.wait(timeout=3.0)

        try:
            conflict = client.post(
                "/api/v1/orders/upload",
                files={"file": ("sample.csv", SAMPLE_20_PATH.read_bytes(), "text/csv")},
                headers=sess_busy,
            )
            assert conflict.status_code == 409
            # Session remains on original 60-order batch
            assert client.get("/api/v1/health", headers=sess_busy).json()["order_count"] == 60
        finally:
            release.set()
