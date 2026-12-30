"""FastAPI REST API integration tests (/api/v1)."""

from __future__ import annotations

import time
from pathlib import Path

from fastapi.testclient import TestClient

from backend.main import create_app


def _make_client(tmp_path: Path) -> TestClient:
    app = create_app(db_path=tmp_path / "api_test.sqlite3")
    return TestClient(app)


def test_api_health_orders_scenarios_and_exports(tmp_path: Path) -> None:
    with _make_client(tmp_path) as client:
        h = client.get("/api/v1/health")
        assert h.status_code == 200
        h_json = h.json()
        assert h_json["status"] == "ok"
        assert h_json["order_count"] == 60
        assert h_json["risk_model_available"] is True
        assert h_json["stale_plans"] is False

        # Orders list with pagination & filtering
        ords = client.get("/api/v1/orders?page=1&page_size=20")
        assert ords.status_code == 200
        assert ords.json()["total"] == 60
        assert len(ords.json()["items"]) == 20

        ords_e17 = client.get("/api/v1/orders?search=E17")
        assert ords_e17.status_code == 200
        assert ords_e17.json()["total"] == 3

        # CSV template & exports
        tpl = client.get("/api/v1/orders/template")
        assert tpl.status_code == 200
        assert "A101,2026-12-15,E17" in tpl.text

        for kind in ("manifest", "ledger", "exceptions", "orders"):
            exp = client.get(f"/api/v1/exports/{kind}?plan=D")
            assert exp.status_code == 200


def test_api_csv_upload_validation_preserves_last_valid_batch(tmp_path: Path) -> None:
    with _make_client(tmp_path) as client:
        bad_csv = (
            "order_id,date,entrance_id,lat,lon,weight_g,window_start,window_end,"
            "payment,address_type,address_complete,prior_attempts,prior_failures,preferred_slot\n"
            "M1,2026-12-15,E17,12.91,77.64,-100,22:00,02:00,cash,home,1,1,2,evening\n"
        )
        res = client.post(
            "/api/v1/orders/upload",
            files={"file": ("bad.csv", bad_csv.encode("utf-8"), "text/csv")},
        )
        assert res.status_code == 422
        detail = res.json()["detail"]
        assert len(detail["errors"]) >= 3

        # Active 60-parcel demo batch preserved
        h = client.get("/api/v1/health").json()
        assert h["order_count"] == 60

        # Valid template upload succeeds
        tpl = client.get("/api/v1/orders/template").content
        ok_res = client.post(
            "/api/v1/orders/upload",
            files={"file": ("three.csv", tpl, "text/csv")},
        )
        assert ok_res.status_code == 200
        assert ok_res.json()["order_count"] == 3


def test_api_settings_stale_job_dedup_confirmation_and_snapshot_restore(tmp_path: Path) -> None:
    with _make_client(tmp_path) as client:
        scn = client.get("/api/v1/scenarios").json()
        bid = scn["active_batch_id"]
        v1_snap_id = scn["snapshot_id"]

        # Patch settings to fixed_shift -> plans become stale
        patch_res = client.patch(
            f"/api/v1/scenarios/{bid}/settings",
            json={"payment_model": "fixed_shift", "travel_rate_per_km": 6.0},
        )
        assert patch_res.status_code == 200
        assert patch_res.json()["stale_plans"] is True

        # Start async optimisation job & verify duplicate job prevention
        j1 = client.post("/api/v1/optimise", json={"sync": False, "allow_parcel_split": True})
        assert j1.status_code == 200
        job_id = j1.json()["job_id"]

        j2 = client.post("/api/v1/optimise", json={"sync": False, "allow_parcel_split": True})
        assert j2.status_code == 200
        if j2.json()["status"] in ("queued", "running"):
            assert j2.json()["job_id"] == job_id
            assert j2.json()["deduplicated"] is True

        # Poll until complete
        for _ in range(40):
            js = client.get(f"/api/v1/jobs/{job_id}").json()
            if js["status"] in ("completed", "failed"):
                break
            time.sleep(0.25)
        assert js["status"] == "completed"
        assert js["progress_pct"] == 100

        # Verify fixed_shift applied cleanly in plans/compare & costs/breakdown
        cmp = client.get("/api/v1/plans/compare?baseline=S1").json()
        assert cmp["stale_plans"] is False
        assert cmp["payment_model"] == "fixed_shift"
        assert len(cmp["plans"]) == 7

        # Confirm availability on an order & verify snapshot created
        pred = client.get("/api/v1/risk/predictions").json()
        assert len(pred["parcel_scores"]) == 60
        conf = client.post(
            "/api/v1/confirmations",
            json={"order_id": "A101", "confirmed_start_ist": "16:00", "confirmed_end_ist": "17:00"},
        )
        assert conf.status_code == 200
        assert conf.json()["contact_count"] == 1

        # Verify cost breakdown reconciles
        cbd = client.get("/api/v1/costs/breakdown?plan=D").json()
        assert abs(cbd["reconciliation"]["sum_total_rs"] - cbd["breakdown"]["expected_total_rs"]) < 0.05

        # Restore v1 snapshot (undo)
        rest = client.post(f"/api/v1/snapshots/{v1_snap_id}/restore")
        assert rest.status_code == 200
        scn_after = client.get("/api/v1/scenarios").json()
        assert scn_after["contact_count"] == 0


def test_api_geometry_consolidation_rider_outcomes_and_benchmarks(tmp_path: Path) -> None:
    with _make_client(tmp_path) as client:
        geom = client.get("/api/v1/routes/geometry?plan=D").json()
        assert geom["routing_provider"] == "offline_haversine"
        assert len(geom["routes"]) == 4

        cons = client.get("/api/v1/consolidation?plan=C").json()
        assert cons["original_parcel_count"] == 60
        assert cons["resulting_visits"] < 60
        assert cons["total_entry_saved_min"] > 0

        assign = client.get("/api/v1/riders/assignments?plan=D").json()
        first_rider = assign["riders"][0]
        first_oid = first_rider["stops"][0]["order_ids"][0]

        # Record failed handover then retry delivered
        r1 = client.post(
            "/api/v1/rider/outcomes",
            json={
                "order_id": first_oid,
                "rider_id": first_rider["rider_id"],
                "status": "failed",
                "failure_reason": "Customer not available",
            },
        )
        assert r1.status_code == 200
        assert r1.json()["actuals"]["failed_first_attempts"] == 1

        r2 = client.post(
            "/api/v1/rider/outcomes",
            json={
                "order_id": first_oid,
                "rider_id": first_rider["rider_id"],
                "status": "delivered",
                "failure_reason": "",
            },
        )
        assert r2.status_code == 200
        assert r2.json()["actuals"]["completed_orders"] == 1

        # Third attempt rejected
        r3 = client.post(
            "/api/v1/rider/outcomes",
            json={
                "order_id": first_oid,
                "rider_id": first_rider["rider_id"],
                "status": "delivered",
                "failure_reason": "",
            },
        )
        assert r3.status_code == 400

        bm = client.get("/api/v1/benchmarks").json()
        assert len(bm["bench_30_seed"]) == 7
        assert len(bm["scalability"]) == 4
        assert len(bm["prevalence_scenarios"]) == 5


def test_versioned_rider_outcomes_reject_wrong_rider_stale_and_duplicate(tmp_path):
    with _make_client(tmp_path) as client:
        manifest = client.get("/api/v1/riders/assignments?plan=D").json()
        rider = next(r for r in manifest["riders"] if r["stops"])
        order = rider["stops"][0]["order_ids"][0]
        body = {"batch_id":manifest["batch_id"], "snapshot_id":manifest["snapshot_id"],
                "rider_id":rider["rider_id"], "order_id":order, "status":"failed",
                "failure_reason":"Customer not available", "expected_attempts":0}
        path = "/api/v1/rider/outcomes"
        assert client.post(path, json={**body, "rider_id":"R999"}).status_code == 403
        assert client.post(path, json={**body, "batch_id":"another-batch"}).status_code == 409
        assert client.post(path, json={**body, "snapshot_id":"old-snapshot"}).status_code == 409
        assert client.post(path, json=body).status_code == 200
        repeat = client.post(path, json=body)
        assert repeat.status_code == 409
        assert len(client.get(path).json()["attempts"]) == 1
        retry = client.post(path, json={**body, "expected_attempts":1, "status":"delivered", "failure_reason":""})
        assert retry.status_code == 200
        assert len(retry.json()["attempts"]) == 2
        assert retry.json()["actuals"]["completed_orders"] == 1
