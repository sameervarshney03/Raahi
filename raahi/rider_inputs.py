"""Validation-only intake for rider manifests; does not alter planning settings."""

from __future__ import annotations

import csv
import io
import math
import re

from raahi.inputs import _looks_like_contact_detail
from raahi.models import ValidationErrorItem, ist_to_seconds

RIDER_COLUMNS = (
    "rider_id", "shift_start_ist", "shift_end_ist", "capacity_g",
    "vehicle_category", "payment_model", "active_rate_per_min_rs",
    "fixed_shift_pay_rs", "depot_id",
)
RIDER_ID = re.compile(r"R[1-9][0-9]*\Z")


def validate_riders_csv_text(text: str) -> tuple[dict[str, int] | None, list[ValidationErrorItem]]:
    """Validate a roster without persisting or assigning any rider."""
    issue = lambda row, column, cause, remedy: ValidationErrorItem(row, column, cause, remedy)
    if not text.lstrip("\ufeff").strip():
        return None, [issue(None, "*", "Rider CSV is empty.", "Use the rider manifest template.")]

    reader = csv.DictReader(io.StringIO(text.lstrip("\ufeff")), strict=True)
    try:
        headers = reader.fieldnames
        if headers is None:
            return None, [issue(1, "*", "Missing CSV header.", "Use the rider manifest template.")]
        names = [name.strip() for name in headers]
        reader.fieldnames = names
        rows = [
            (number, row) for number, row in enumerate(reader, start=2)
            if not all(value is None or str(value).strip() == "" for value in row.values())
        ]
    except csv.Error:
        return None, [issue(None, "*", "Malformed CSV quoting.", "Export a UTF-8 CSV with balanced quotes.")]

    total = len(rows)
    if len(names) != len(set(names)) or "" in names or set(names) != set(RIDER_COLUMNS):
        summary = _summary(total, total, 0)
        return summary, [issue(1, "*", "Rider CSV headers are missing, duplicate, blank, or unsupported.",
                               "Use each header from the rider manifest template exactly once.")]

    errors: list[ValidationErrorItem] = []
    invalid_rows: set[int] = set()
    duplicate_rows: set[int] = set()
    seen_ids: dict[str, int] = {}
    if not rows:
        errors.append(issue(None, "*", "Rider CSV has no data rows.", "Add at least one available rider."))
    if total > 60:
        errors.append(issue(None, "*", "Rider CSV exceeds 60 rows.", "Submit no more than 60 riders."))

    for number, raw in rows:
        # DictReader keeps extra cells under None, and missing cells as None values.
        if None in raw or any(raw.get(name) is None for name in names):
            errors.append(issue(number, "*", "Rider CSV row has extra or missing cells.",
                                "Provide exactly one cell per header, including blank optional values."))
            invalid_rows.add(number)
        row = {name: str(raw.get(name) or "").strip() for name in names}
        rider_id = row["rider_id"]
        if not RIDER_ID.fullmatch(rider_id) or _looks_like_contact_detail(rider_id):
            errors.append(issue(number, "rider_id", "Missing or invalid pseudonymous rider ID.",
                                "Use a rider ID such as R1, R2, or R3; do not include names or contact details."))
            invalid_rows.add(number)
        elif rider_id in seen_ids:
            errors.append(issue(number, "rider_id", f"Duplicate rider_id (first on row {seen_ids[rider_id]}).",
                                "Use a unique rider ID per row."))
            duplicate_rows.add(number)
            invalid_rows.add(number)
        else:
            seen_ids[rider_id] = number

        start = end = None
        for column in ("shift_start_ist", "shift_end_ist"):
            try:
                value = ist_to_seconds(row[column])
                if column == "shift_start_ist":
                    start = value
                else:
                    end = value
            except ValueError:
                errors.append(issue(number, column, "Invalid shift time.", "Use 24-hour IST HH:MM."))
                invalid_rows.add(number)
        if start is not None and end is not None and end <= start:
            errors.append(issue(number, "shift_end_ist", "Shift must end after it starts on the same day.",
                                "Set shift_end_ist later than shift_start_ist; overnight shifts are unsupported."))
            invalid_rows.add(number)

        capacity = row["capacity_g"]
        if (not capacity.isascii() or not capacity.isdecimal()
                or len(capacity) > 6 or not 1000 <= int(capacity) <= 100000):
            errors.append(issue(number, "capacity_g", "Invalid rider capacity.",
                                "Use an integer from 1000 to 100000 grams."))
            invalid_rows.add(number)
        for column in ("active_rate_per_min_rs", "fixed_shift_pay_rs"):
            try:
                value = float(row[column])
                if not math.isfinite(value) or value < 0:
                    raise ValueError
            except ValueError:
                errors.append(issue(number, column, "Invalid rider cost rate.",
                                    "Use a finite non-negative amount in INR."))
                invalid_rows.add(number)
        if row["payment_model"] not in {"active_route", "fixed_shift"}:
            errors.append(issue(number, "payment_model", "Invalid payment model.",
                                "Use active_route or fixed_shift."))
            invalid_rows.add(number)
        for column in ("vehicle_category", "depot_id"):
            if not row[column]:
                errors.append(issue(number, column, "Required rider field is blank.", "Provide a non-empty value."))
                invalid_rows.add(number)

    if any(error.row_number is None for error in errors):
        invalid_rows = {number for number, _ in rows}
    return _summary(total, len(invalid_rows), len(duplicate_rows)), errors


def _summary(total: int, invalid: int, duplicates: int) -> dict[str, int]:
    return {
        "total_records": total,
        "valid_records": total - invalid,
        "invalid_records": invalid,
        "duplicate_records": duplicates,
        "manual_correction_records": invalid,
    }
