"""Tests for CSV validation, formula escaping, and deterministic seed-42 fixtures."""

from __future__ import annotations

from pathlib import Path

from raahi.fixtures import (
    DEMO_PLANNING_DATE,
    generate_demo_orders,
    generate_historical_attempts,
    generate_stress_orders,
    malformed_csv_examples,
    three_parcel_fixture_orders,
)
from raahi.inputs import (
    escape_csv_cell,
    orders_to_csv_bytes,
    parse_orders_csv_text,
    summarize_orders_csv_validation,
    template_csv_bytes,
)


def test_demo_fixture_seed42_deterministic_and_valid() -> None:
    o1 = generate_demo_orders(seed=42)
    o2 = generate_demo_orders(seed=42)
    assert len(o1) == 60
    assert o1 == o2
    assert {o.payment for o in o1} == {"COD", "prepaid"}
    assert {o.address_type for o in o1} == {"home", "office"}
    # Includes E17 regression parcels
    assert {"A101", "A102", "A103"}.issubset({o.order_id for o in o1})
    # Round-trip CSV export -> parse succeeds with zero errors
    csv_text = orders_to_csv_bytes(o1).decode("utf-8")
    parsed, errs = parse_orders_csv_text(csv_text)
    assert errs == []
    assert len(parsed) == 60


def test_template_and_three_parcel_fixture() -> None:
    tpl_text = template_csv_bytes().decode("utf-8")
    parsed, errs = parse_orders_csv_text(tpl_text)
    assert errs == []
    assert len(parsed) == 3
    assert parsed == three_parcel_fixture_orders()


def test_historical_attempts_chronological_and_unfiltered_exclusions() -> None:
    hist = generate_historical_attempts(seed=42)
    assert len(hist) == 9000
    assert hist["date"].max() < DEMO_PLANNING_DATE
    assert hist["date"].nunique() == 90
    statuses = set(hist["outcome_status"].unique())
    assert "cancelled_before_dispatch" in statuses
    assert "unknown" in statuses
    assert "completed" in statuses
    # Prior failures never exceed prior attempts
    assert (hist["prior_failures"] <= hist["prior_attempts"]).all()
    assert (hist["prior_attempts"] >= 0).all()


def test_validation_rejects_empty_and_zero_orders() -> None:
    orders, errs = parse_orders_csv_text("")
    assert orders == []
    assert any("empty" in e.cause.lower() for e in errs)

    header_only = (
        "order_id,date,entrance_id,lat,lon,weight_g,window_start,window_end,"
        "payment,address_type,address_complete,prior_attempts,prior_failures,preferred_slot\n"
    )
    orders, errs = parse_orders_csv_text(header_only)
    assert orders == []
    assert any("zero" in e.cause.lower() for e in errs)


def test_validation_rejects_malformed_examples_and_edge_cases() -> None:
    for name, bad_csv in malformed_csv_examples().items():
        orders, errs = parse_orders_csv_text(bad_csv)
        assert orders == [], f"Expected {name} to fail validation"
        assert len(errs) >= 1
        assert all(e.cause and e.remedy for e in errs)

    # Mixed dates & invalid coordinates & negative counts & missing fields
    header = (
        "order_id,date,entrance_id,lat,lon,weight_g,window_start,window_end,"
        "payment,address_type,address_complete,prior_attempts,prior_failures,preferred_slot\n"
    )
    mixed = (
        header
        + "X1,2026-12-15,E1,12.91,77.64,500,09:00,12:00,COD,home,1,1,0,\n"
        + "X2,2026-12-16,E2,95.0,190.0,0,10:00,10:00,COD,home,1,-1,0,morning\n"
    )
    orders, errs = parse_orders_csv_text(mixed)
    assert orders == []
    causes = " ".join(e.cause for e in errs)
    assert "Mixed planning dates" in causes
    assert "Latitude" in causes
    assert "Longitude" in causes
    assert "Non-positive weight_g" in causes
    assert "Negative prior_attempts" in causes
    assert "Invalid window" in causes


def test_validation_rejects_ambiguous_csv_structure_and_compact_date() -> None:
    header, first_row, *_ = template_csv_bytes().decode("utf-8").splitlines()
    examples = {
        "extra cell": (header + "\n" + first_row + ",unexpected\n", "extra cell"),
        "missing cell": (header + "\n" + ",".join(first_row.split(",")[:-1]) + "\n", "missing cell"),
        "duplicate header": (header + ",order_id\n" + first_row + ",OVERRIDE\n", "Duplicate CSV header"),
        "unsupported header": (header + ",volume_cm3\n" + first_row + ",1500\n", "Unsupported column"),
        "compact date": (header + "\n" + first_row.replace("2026-12-15", "20261215") + "\n", "Invalid date"),
    }
    for name, (csv_text, expected_cause) in examples.items():
        orders, errors = parse_orders_csv_text(csv_text)
        assert orders == [], name
        assert any(expected_cause in error.cause for error in errors), name
        assert all(error.remedy for error in errors), name


def test_validation_summary_counts_records_once_per_row() -> None:
    header, first_row, *_ = template_csv_bytes().decode("utf-8").splitlines()
    duplicate = first_row
    bad_coordinate = first_row.replace("A101", "BAD1").replace("12.9121", "95.0")
    csv_text = "\n".join((header, first_row, duplicate, bad_coordinate, ""))
    orders, errors = parse_orders_csv_text(csv_text)
    assert orders == []
    assert summarize_orders_csv_validation(csv_text, errors) == {
        "total_records": 3,
        "valid_records": 1,
        "invalid_records": 2,
        "duplicate_records": 1,
        "manual_correction_records": 2,
    }
    valid, no_errors = parse_orders_csv_text(template_csv_bytes().decode("utf-8"))
    assert len(valid) == 3
    assert summarize_orders_csv_validation(template_csv_bytes().decode("utf-8"), no_errors)["valid_records"] == 3


def test_validation_reports_malformed_csv_quotes() -> None:
    header, first_row, *_ = template_csv_bytes().decode("utf-8").splitlines()
    for csv_text in ('"' + header + "\n", header + "\n" + first_row + "\n\"unfinished\n"):
        orders, errors = parse_orders_csv_text(csv_text)
        assert orders == []
        assert any("Malformed CSV quoting" in error.cause for error in errors)
        assert all(error.remedy for error in errors)


def test_status_column_accepts_only_pending_and_legacy_files() -> None:
    header, first_row, *_ = template_csv_bytes().decode("utf-8").splitlines()
    pending, pending_errors = parse_orders_csv_text(header + "\n" + first_row + "\n")
    assert len(pending) == 1 and pending_errors == []

    legacy, legacy_errors = parse_orders_csv_text(
        ",".join(header.split(",")[:-1]) + "\n" + ",".join(first_row.split(",")[:-1]) + "\n"
    )
    assert len(legacy) == 1 and legacy_errors == []

    for status in ("completed", "failed", "cancelled", ""):
        text = header + "\n" + first_row.removesuffix("pending") + status + "\n"
        orders, errors = parse_orders_csv_text(text)
        assert orders == []
        assert any(error.column == "delivery_status" and error.row_number == 2 for error in errors)


def test_contact_details_in_identifiers_are_rejected_without_echoing_values() -> None:
    header, first_row, *_ = template_csv_bytes().decode("utf-8").splitlines()
    for column, original, contact in (
        ("order_id", "A101", "someone@example.com"),
        ("entrance_id", "E17", "ENT_9999999999"),
    ):
        csv_text = header + "\n" + first_row.replace(original, contact, 1) + "\n"
        orders, errors = parse_orders_csv_text(csv_text)
        assert orders == []
        assert any(error.column == column and "pseudonymous" in error.remedy for error in errors)
        assert contact not in repr(errors)


def test_invalid_csv_values_do_not_echo_accidental_contact_details() -> None:
    header, first_row, *_ = template_csv_bytes().decode("utf-8").splitlines()
    for original in ("2026-12-15", "12.9121", "800", "14:00", "COD", "pending"):
        secret = "person@example.com"
        csv_text = header + "\n" + first_row.replace(original, secret, 1) + "\n"
        orders, errors = parse_orders_csv_text(csv_text)
        assert orders == []
        assert errors
        assert secret not in repr(errors)


def test_optional_indian_postal_code_round_trip_and_validation() -> None:
    header, first_row, *_ = template_csv_bytes().decode("utf-8").splitlines()
    with_postal = header + ",postal_code\n" + first_row + ",560102\n"
    orders, errors = parse_orders_csv_text(with_postal)
    assert errors == [] and orders[0].postal_code == "560102"
    exported, export_errors = parse_orders_csv_text(orders_to_csv_bytes(orders).decode("utf-8"))
    assert export_errors == [] and exported == orders
    for invalid in ("056010", "56010", "56010x", "person@example.com"):
        parsed, issues = parse_orders_csv_text(header + ",postal_code\n" + first_row + f",{invalid}\n")
        assert parsed == []
        assert any(issue.column == "postal_code" for issue in issues)
        assert invalid not in repr(issues)


def test_optional_anonymized_address_references_round_trip() -> None:
    header, first_row, *_ = template_csv_bytes().decode("utf-8").splitlines()
    names = ",building_ref,floor_ref,landmark_ref"
    values = ",BLDG_7,F3,LANDMARK_2"
    orders, errors = parse_orders_csv_text(header + names + "\n" + first_row + values + "\n")
    assert errors == []
    assert (orders[0].building_ref, orders[0].floor_ref, orders[0].landmark_ref) == (
        "BLDG_7", "F3", "LANDMARK_2"
    )
    exported, issues = parse_orders_csv_text(orders_to_csv_bytes(orders).decode("utf-8"))
    assert issues == [] and exported == orders
    for invalid in ("person@example.com", "1234567890", "Flat 3, John"):
        _, issues = parse_orders_csv_text(header + names + "\n" + first_row + f",{invalid},F3,LANDMARK_2\n")
        assert any(issue.column == "building_ref" for issue in issues)
        assert invalid not in repr(issues)


def test_csv_formula_injection_escaping() -> None:
    assert escape_csv_cell("=CMD()") == "'=CMD()"
    assert escape_csv_cell("+1+1") == "'+1+1"
    assert escape_csv_cell("-2+3") == "'-2+3"
    assert escape_csv_cell("@SUM(A1)") == "'@SUM(A1)"
    assert escape_csv_cell("A101") == "A101"
    assert escape_csv_cell(-5.6) == -5.6
    # Verify stress orders fixture parses cleanly
    stress = generate_stress_orders()
    assert len(stress) == 85

