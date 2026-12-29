"""Address review is advisory and never merges distinct delivery entrances."""

from dataclasses import replace
import sqlite3

from fastapi.testclient import TestClient

from backend.main import create_app
from raahi.address_intelligence import normalized_entrance_label, review_address_pins
from raahi.fixtures import three_parcel_fixture_orders
from raahi.inputs import orders_to_csv_bytes, parse_orders_csv_text
from raahi.models import ScenarioSettings
from raahi.storage import RaahiStorage


def test_address_review_marks_nearby_distinct_entrances():
    first = three_parcel_fixture_orders()[0]
    second = replace(first, order_id="OTHER", entrance_id="DIFFERENT_GATE", lat=first.lat + 0.00002)
    report = review_address_pins([first, second])
    assert report["total_orders"] == 2
    assert report["needs_review"] == 2
    assert report["items"][0]["nearby_entrance_ids"] == ["DIFFERENT_GATE"]
    assert report["items"][0]["possible_alias_ids"] == []
    assert report["items"][1]["entrance_id"] == "DIFFERENT_GATE"
    assert report["items"][0]["lat"] == first.lat
    assert report["items"][1]["lat"] == second.lat


def test_address_review_flags_missing_detail_and_zero_pin():
    first = three_parcel_fixture_orders()[0]
    incomplete = replace(first, address_complete=0, lat=0.0, lon=0.0)
    report = review_address_pins([incomplete])
    assert report["needs_review"] == 1
    assert len(report["items"][0]["reasons"]) == 2


def test_same_entrance_with_conflicting_postal_codes_needs_review():
    first = replace(three_parcel_fixture_orders()[0], postal_code="560102")
    second = replace(first, order_id="OTHER", postal_code="560068")
    report = review_address_pins([first, second])
    assert report["needs_review"] == 2
    assert all("conflicting postal codes" in " ".join(item["reasons"]) for item in report["items"])
    assert report["items"][0]["entrance_id"] == report["items"][1]["entrance_id"]


def test_same_entrance_with_conflicting_building_refs_needs_review():
    first = replace(three_parcel_fixture_orders()[0], building_ref="BLDG_A", floor_ref="F1")
    second = replace(first, order_id="OTHER", building_ref="BLDG_B", floor_ref="F2")
    report = review_address_pins([first, second])
    assert report["needs_review"] == 2
    assert all("conflicting building references" in " ".join(item["reasons"]) for item in report["items"])
    assert report["items"][0]["floor_ref"] == "F1"


def test_normalized_entrance_aliases_are_review_only():
    assert normalized_entrance_label("  BLDG 007, HSR Lyt ") == "building 7 hsr layout"
    first = replace(three_parcel_fixture_orders()[0], entrance_id="ENT_BLR_017")
    alias = replace(first, order_id="OTHER", entrance_id="ent-blr-17", lat=first.lat + 0.01)
    different = replace(first, order_id="DIFFERENT", entrance_id="ent-blr-18", lat=first.lat + 0.02)
    report = review_address_pins([first, alias, different])
    assert report["items"][0]["possible_alias_ids"] == ["ent-blr-17"]
    assert report["items"][1]["possible_alias_ids"] == ["ENT_BLR_017"]
    assert report["items"][0]["nearby_entrance_ids"] == []
    assert report["items"][2]["possible_alias_ids"] == []
    assert {item["entrance_id"] for item in report["items"]} == {"ENT_BLR_017", "ent-blr-17", "ent-blr-18"}


def test_one_letter_label_typo_is_suggested_without_merging_numbered_entrances():
    first = replace(three_parcel_fixture_orders()[0], entrance_id="BUILDING_7")
    typo = replace(first, order_id="TYPO", entrance_id="BULDING_7", lat=first.lat + 0.01)
    separate_gate = replace(first, order_id="SEPARATE", entrance_id="BUILDING_8", lat=first.lat + 0.02)
    report = review_address_pins([first, typo, separate_gate])
    assert report["items"][0]["possible_typo_ids"] == ["BULDING_7"]
    assert report["items"][1]["possible_typo_ids"] == ["BUILDING_7"]
    assert report["items"][2]["possible_typo_ids"] == []
    assert all(item["nearby_entrance_ids"] == [] for item in report["items"])
    assert {item["entrance_id"] for item in report["items"]} == {"BUILDING_7", "BULDING_7", "BUILDING_8"}


def test_address_review_preflight_is_read_only_and_flag_gated(tmp_path, monkeypatch):
    csv = orders_to_csv_bytes(three_parcel_fixture_orders())
    monkeypatch.setenv("RAAHI_PUBLIC_DEMO", "0")
    monkeypatch.setenv("RAAHI_ALLOW_CSV_UPLOADS", "1")
    with TestClient(create_app(db_path=tmp_path / "address.sqlite3")) as client:
        before = client.get("/api/v1/health").json()["active_batch_id"]
        res = client.post("/api/v1/orders/address-review", files={"file": ("orders.csv", csv, "text/csv")})
        assert res.status_code == 200
        assert res.json()["total_orders"] == 3
        assert client.get("/api/v1/health").json()["active_batch_id"] == before
        active = client.get("/api/v1/orders/address-review")
        assert active.status_code == 200
        assert active.json()["batch_id"] == before
        assert active.json()["total_orders"] > 0
        invalid = client.post("/api/v1/orders/address-review", files={"file": ("orders.csv", b"bad\nvalue", "text/csv")})
        assert invalid.status_code == 422
        assert client.get("/api/v1/health").json()["active_batch_id"] == before

    monkeypatch.setenv("RAAHI_ALLOW_CSV_UPLOADS", "0")
    with TestClient(create_app(db_path=tmp_path / "disabled.sqlite3")) as client:
        res = client.post("/api/v1/orders/address-review", files={"file": ("orders.csv", csv, "text/csv")})
        assert res.status_code == 403


def test_public_review_quota_is_separate_from_upload_and_calculation(tmp_path, monkeypatch):
    monkeypatch.setenv("RAAHI_PUBLIC_DEMO", "1")
    monkeypatch.setenv("RAAHI_ALLOW_CSV_UPLOADS", "1")
    csv = orders_to_csv_bytes(three_parcel_fixture_orders())
    with TestClient(create_app(db_path=tmp_path / "review-rate.sqlite3")) as client:
        for _ in range(10):
            response = client.post("/api/v1/orders/address-review", files={"file": ("orders.csv", csv, "text/csv")})
            assert response.status_code == 200
        assert client.post("/api/v1/orders/address-review", files={"file": ("orders.csv", csv, "text/csv")}).status_code == 429
        # A review does not consume the separate upload or expensive calculation quota.
        assert client.post("/api/v1/riders/validate", files={"file": ("riders.csv", b"invalid\nrow", "text/csv")}).status_code == 422
        assert client.post("/api/v1/demo/reset").status_code == 200


def test_corrected_entrance_pin_is_used_by_imported_plan(tmp_path, monkeypatch):
    monkeypatch.setenv("RAAHI_PUBLIC_DEMO", "0")
    monkeypatch.setenv("RAAHI_ALLOW_CSV_UPLOADS", "1")
    corrected = [replace(order, lat=12.914, lon=77.646, postal_code="560102",
                         building_ref="BLDG_7", floor_ref="F3", landmark_ref="LANDMARK_2")
                 for order in three_parcel_fixture_orders()]
    csv = orders_to_csv_bytes(corrected)
    with TestClient(create_app(db_path=tmp_path / "corrected.sqlite3")) as client:
        review = client.post("/api/v1/orders/address-review", files={"file": ("corrected.csv", csv, "text/csv")})
        assert review.status_code == 200
        assert {(item["lat"], item["lon"]) for item in review.json()["items"]} == {(12.914, 77.646)}
        assert {item["postal_code"] for item in review.json()["items"]} == {"560102"}

        uploaded = client.post("/api/v1/orders/upload", files={"file": ("corrected.csv", csv, "text/csv")})
        assert uploaded.status_code == 200, uploaded.text
        assert uploaded.json()["address_review"]["total_orders"] == len(corrected)
        orders = client.get("/api/v1/orders").json()["items"]
        assert {(order["lat"], order["lon"]) for order in orders} == {(12.914, 77.646)}
        assert {order["postal_code"] for order in orders} == {"560102"}
        assert {order["building_ref"] for order in orders} == {"BLDG_7"}
        exported = client.get("/api/v1/exports/orders?plan=D")
        assert exported.status_code == 200
        assert "postal_code" in exported.text.splitlines()[0]
        exported_orders, export_errors = parse_orders_csv_text(exported.text)
        assert export_errors == []
        assert {order.postal_code for order in exported_orders} == {"560102"}
        assert {order.landmark_ref for order in exported_orders} == {"LANDMARK_2"}
        assignments = client.get("/api/v1/riders/assignments?plan=D").json()["riders"]
        stops = [stop for rider in assignments for stop in rider["stops"]]
        assert stops
        assert {(stop["lat"], stop["lon"]) for stop in stops} == {(12.914, 77.646)}


def test_existing_batch_survives_postal_code_schema_migration(tmp_path):
    path = tmp_path / "old-schema.sqlite3"
    orders = three_parcel_fixture_orders()
    storage = RaahiStorage(path)
    storage.save_batch("B_OLD", "Old batch", orders, ScenarioSettings())
    with sqlite3.connect(path) as conn:
        for column in ("postal_code", "building_ref", "floor_ref", "landmark_ref"):
            conn.execute(f"ALTER TABLE batch_orders DROP COLUMN {column}")

    migrated = RaahiStorage(path)
    loaded = migrated.load_batch("B_OLD")
    assert loaded is not None and len(loaded[1]) == len(orders)
    assert all(order.postal_code == order.building_ref == order.floor_ref == order.landmark_ref == "" for order in loaded[1])
    with_postal = [replace(order, postal_code="560102", building_ref="BLDG_7", floor_ref="F3",
                           landmark_ref="LANDMARK_2") for order in loaded[1]]
    migrated.save_batch("B_NEW", "Postal batch", with_postal, ScenarioSettings())
    reloaded = migrated.load_batch("B_NEW")
    assert reloaded is not None and {order.postal_code for order in reloaded[1]} == {"560102"}
    assert {order.building_ref for order in reloaded[1]} == {"BLDG_7"}


def test_scores_and_duplicate_evidence_do_not_change_routing_identity():
    first = replace(three_parcel_fixture_orders()[0], entrance_id="BLDG_01",
                    postal_code="560102", building_ref="B1", floor_ref="F1", address_complete=1)
    other = replace(first, entrance_id="Building_1", order_id="OTHER")
    rows = review_address_pins([first, other])["items"]
    assert rows[0]["possible_duplicate_ids"] == ["Building_1"]
    assert rows[0]["confidence_score"] == 80
    assert rows[0]["completeness_score"] == 100
    assert rows[0]["entrance_id"] == "BLDG_01"
    far = replace(other, lat=other.lat + 0.01)
    assert not review_address_pins([first, far])["items"][0]["possible_duplicate_ids"]
    sparse = replace(first, postal_code="", building_ref="", floor_ref="", landmark_ref="")
    row = review_address_pins([sparse])["items"][0]
    assert row["completeness_score"] == 25
    assert row["confidence_score"] == 100 and row["confidence"] == "unverified_pin"
    bad = replace(first, lat=0, lon=0, address_complete=0)
    conflict = replace(bad, order_id="OTHER", postal_code="560103")
    row = review_address_pins([bad, conflict])["items"][0]
    assert row["confidence_score"] == 0 and sum(row["deductions"].values()) == 110
