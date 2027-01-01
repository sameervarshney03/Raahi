"""CSV input parsing, strict validation, and formula-safe CSV export."""

from __future__ import annotations

import csv
import datetime as dt
import io
import math
import re
from typing import Any, Iterable

import pandas as pd

from raahi.models import Order, ValidationErrorItem, ist_to_seconds, seconds_to_ist

REQUIRED_COLUMNS: tuple[str, ...] = (
    "order_id",
    "date",
    "entrance_id",
    "lat",
    "lon",
    "weight_g",
    "window_start",
    "window_end",
    "payment",
    "address_type",
    "address_complete",
    "prior_attempts",
    "prior_failures",
    "preferred_slot",
)
ADDRESS_REF_COLUMNS: tuple[str, ...] = ("building_ref", "floor_ref", "landmark_ref")
OPTIONAL_COLUMNS: tuple[str, ...] = ("delivery_status", "postal_code", *ADDRESS_REF_COLUMNS)

VALID_PAYMENTS = {"COD", "prepaid"}
VALID_ADDRESS_TYPES = {"home", "office"}
VALID_SLOTS = {"morning", "afternoon", "evening", "unknown"}
FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")
EMAIL_IN_ID = re.compile(r"[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}", re.IGNORECASE)
PHONE_IN_ID = re.compile(r"(?<!\d)(?:\+?91[-\s]?)?[6-9]\d{9}(?!\d)")


def _looks_like_contact_detail(value: str) -> bool:
    """Catch obvious contact details in IDs; this is not an anonymization guarantee."""
    return bool(EMAIL_IN_ID.search(value) or PHONE_IN_ID.search(value))


def escape_csv_cell(value: Any) -> Any:
    """Prefix formula-like string cells with an apostrophe for spreadsheet safety."""
    if value is None:
        return ""
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return value
    text = str(value)
    if text and text[0] in FORMULA_PREFIXES:
        return "'" + text
    return text


def dataframe_to_safe_csv_bytes(df: pd.DataFrame) -> bytes:
    """Serialize a DataFrame to UTF-8 CSV bytes with formula-like string cells escaped."""
    safe_df = df.copy()
    for col in safe_df.columns:
        if pd.api.types.is_numeric_dtype(safe_df[col]) or pd.api.types.is_bool_dtype(safe_df[col]):
            continue
        safe_df[col] = safe_df[col].map(escape_csv_cell)
    return safe_df.to_csv(index=False).encode("utf-8")


def template_csv_bytes() -> bytes:
    """Return a clean downloadable CSV template with the 3-parcel sample rows."""
    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\n")
    # Keep the existing downloadable template shape; postal_code is opt-in.
    writer.writerow((*REQUIRED_COLUMNS, "delivery_status"))
    writer.writerow(["A101", "2026-12-15", "E17", "12.9121", "77.6446", "800", "14:00", "18:00", "COD", "home", "1", "4", "2", "evening", "pending"])
    writer.writerow(["A102", "2026-12-15", "E17", "12.9121", "77.6446", "600", "15:00", "18:00", "prepaid", "home", "1", "2", "0", "afternoon", "pending"])
    writer.writerow(["A103", "2026-12-15", "E17", "12.9121", "77.6446", "900", "16:00", "17:00", "prepaid", "home", "1", "0", "0", "evening", "pending"])
    return buf.getvalue().encode("utf-8")


def orders_to_csv_bytes(orders: Iterable[Order]) -> bytes:
    """Serialize validated Order records to formula-safe CSV bytes."""
    rows = []
    for o in orders:
        rows.append(
            {
                "order_id": o.order_id,
                "date": o.date,
                "entrance_id": o.entrance_id,
                "lat": o.lat,
                "lon": o.lon,
                "weight_g": o.weight_g,
                "window_start": seconds_to_ist(o.window_start_s),
                "window_end": seconds_to_ist(o.window_end_s),
                "payment": o.payment,
                "address_type": o.address_type,
                "address_complete": o.address_complete,
                "prior_attempts": o.prior_attempts,
                "prior_failures": o.prior_failures,
                "preferred_slot": "" if o.preferred_slot == "unknown" else o.preferred_slot,
                "postal_code": o.postal_code,
                "building_ref": o.building_ref,
                "floor_ref": o.floor_ref,
                "landmark_ref": o.landmark_ref,
            }
        )
    columns = list(REQUIRED_COLUMNS)
    for column in ("postal_code", *ADDRESS_REF_COLUMNS):
        if any(row[column] for row in rows):
            columns.append(column)
    df = pd.DataFrame(rows, columns=columns)
    return dataframe_to_safe_csv_bytes(df)


def _parse_strict_int(raw: str, field_name: str, row_num: int, errors: list[ValidationErrorItem]) -> int | None:
    text = raw.strip()
    if text == "":
        errors.append(
            ValidationErrorItem(
                row_number=row_num,
                column=field_name,
                cause=f"Missing required integer value in '{field_name}'.",
                remedy=f"Provide a valid integer for '{field_name}'.",
            )
        )
        return None
    try:
        val = int(text)
        return val
    except ValueError:
        errors.append(
            ValidationErrorItem(
                row_number=row_num,
                column=field_name,
                cause=f"Non-integer value in '{field_name}'.",
                remedy=f"Replace the value in '{field_name}' with a whole integer.",
            )
        )
        return None


def _parse_strict_float(raw: str, field_name: str, row_num: int, errors: list[ValidationErrorItem]) -> float | None:
    text = raw.strip()
    if text == "":
        errors.append(
            ValidationErrorItem(
                row_number=row_num,
                column=field_name,
                cause=f"Missing required coordinate in '{field_name}'.",
                remedy=f"Provide a valid decimal coordinate for '{field_name}'.",
            )
        )
        return None
    try:
        val = float(text)
    except ValueError:
        errors.append(
            ValidationErrorItem(
                row_number=row_num,
                column=field_name,
                cause=f"Invalid number in '{field_name}'.",
                remedy=f"Use decimal degrees (e.g. 12.9121) for '{field_name}'.",
            )
        )
        return None
    if not math.isfinite(val):
        errors.append(
            ValidationErrorItem(
                row_number=row_num,
                column=field_name,
                cause=f"Non-finite value in '{field_name}'.",
                remedy="Use a finite decimal latitude/longitude.",
            )
        )
        return None
    return val


def parse_orders_csv_text(csv_text: str) -> tuple[list[Order], list[ValidationErrorItem]]:
    """Parse and validate CSV text into Order objects or structured validation errors."""
    stripped = csv_text.lstrip("\ufeff")
    if not stripped.strip():
        return [], [
            ValidationErrorItem(
                row_number=None,
                column="*",
                cause="CSV input is empty.",
                remedy="Upload a non-empty CSV file or load the seeded Bengaluru demo.",
            )
        ]

    reader = csv.DictReader(io.StringIO(stripped), strict=True)
    try:
        fieldnames = reader.fieldnames
    except csv.Error:
        return [], [ValidationErrorItem(
            row_number=1, column="*", cause="Malformed CSV quoting in the header.",
            remedy="Export a valid UTF-8 CSV with balanced double quotes and retry.",
        )]
    if fieldnames is None:
        return [], [
            ValidationErrorItem(
                row_number=1,
                column="*",
                cause="CSV header row is missing.",
                remedy=f"Include the required header columns: {', '.join(REQUIRED_COLUMNS)}.",
            )
        ]

    clean_fieldnames = [f.strip() if f is not None else "" for f in fieldnames]
    reader.fieldnames = clean_fieldnames
    duplicate_headers = sorted({f for f in clean_fieldnames if f and clean_fieldnames.count(f) > 1})
    if duplicate_headers or "" in clean_fieldnames:
        problem = f"Duplicate CSV header(s): {', '.join(duplicate_headers)}." if duplicate_headers else "CSV contains an unnamed header column."
        return [], [
            ValidationErrorItem(
                row_number=1,
                column="*",
                cause=problem,
                remedy="Give each header one unique non-empty name; download the CSV template for the required columns.",
            )
        ]
    missing_cols = [c for c in REQUIRED_COLUMNS if c not in clean_fieldnames]
    if missing_cols:
        return [], [
            ValidationErrorItem(
                row_number=1,
                column=", ".join(missing_cols),
                cause=f"Missing required column(s): {', '.join(missing_cols)}.",
                remedy="Download the CSV template and ensure all required columns are present.",
            )
        ]
    unsupported_cols = [c for c in clean_fieldnames if c not in (*REQUIRED_COLUMNS, *OPTIONAL_COLUMNS)]
    if unsupported_cols:
        return [], [
            ValidationErrorItem(
                row_number=1,
                column=", ".join(unsupported_cols),
                cause=f"Unsupported column(s) would be ignored: {', '.join(unsupported_cols)}.",
                remedy="Use the orders CSV template. Keep unsupported fields in your source system until Raahi explicitly supports them.",
            )
        ]

    errors: list[ValidationErrorItem] = []
    orders: list[Order] = []
    seen_ids: dict[str, int] = {}
    entrance_coords: dict[str, tuple[float, float, int]] = {}
    seen_dates: set[str] = set()

    def rows():
        try:
            yield from enumerate(reader, start=2)
        except csv.Error:
            errors.append(ValidationErrorItem(
                row_number=reader.line_num or None, column="*",
                cause="Malformed CSV quoting in a data row.",
                remedy="Export a valid UTF-8 CSV with balanced double quotes and retry.",
            ))

    row_count = 0
    for idx, raw_row in rows():
        # Skip completely empty trailing lines if all fields are None/empty
        if all((v is None or str(v).strip() == "") for v in raw_row.values()):
            continue
        row_count += 1
        row_errors_before = len(errors)
        extra_cells = raw_row.get(None)
        missing_cells = [name for name in clean_fieldnames if raw_row.get(name) is None]
        if extra_cells is not None or missing_cells:
            errors.append(
                ValidationErrorItem(
                    row_number=idx,
                    column="*",
                    cause=(f"CSV row has {len(extra_cells)} extra cell(s) beyond the header."
                           if extra_cells is not None else
                           f"CSV row is missing cell(s) for: {', '.join(missing_cells)}."),
                    remedy="Ensure every row has exactly one cell per header, including empty optional values.",
                )
            )

        def get_str(col: str) -> str:
            v = raw_row.get(col)
            return "" if v is None else str(v).strip()

        if "delivery_status" in clean_fieldnames:
            status = get_str("delivery_status")
            if status != "pending":
                errors.append(ValidationErrorItem(
                    row_number=idx,
                    column="delivery_status",
                    cause="Unsupported delivery_status. Only pending orders can be planned.",
                    remedy="Remove completed, failed, or cancelled records from this dispatch batch; mark active orders as pending.",
                ))

        order_id = get_str("order_id")
        if not order_id:
            errors.append(
                ValidationErrorItem(
                    row_number=idx,
                    column="order_id",
                    cause="Missing required 'order_id'.",
                    remedy="Provide a unique non-empty order_id (e.g., A101).",
                )
            )
        elif _looks_like_contact_detail(order_id):
            errors.append(ValidationErrorItem(
                row_number=idx,
                column="order_id",
                cause="order_id appears to contain a phone number or email address.",
                remedy="Replace contact details with a pseudonymous order ID before uploading.",
            ))
        elif order_id in seen_ids:
            errors.append(
                ValidationErrorItem(
                    row_number=idx,
                    column="order_id",
                    cause=f"Duplicate order_id (first seen on row {seen_ids[order_id]}).",
                    remedy="Ensure every row has a unique order_id.",
                )
            )
        else:
            seen_ids[order_id] = idx

        date_str = get_str("date")
        if not date_str:
            errors.append(
                ValidationErrorItem(
                    row_number=idx,
                    column="date",
                    cause="Missing required 'date'.",
                    remedy="Provide a local date in YYYY-MM-DD format.",
                )
            )
        else:
            try:
                if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", date_str):
                    raise ValueError("Date must use YYYY-MM-DD format.")
                dt.date.fromisoformat(date_str)
                seen_dates.add(date_str)
            except ValueError:
                errors.append(
                    ValidationErrorItem(
                        row_number=idx,
                        column="date",
                        cause="Invalid date format or calendar date.",
                        remedy="Use ISO date format YYYY-MM-DD (e.g. 2026-12-15).",
                    )
                )

        entrance_id = get_str("entrance_id")
        if not entrance_id:
            errors.append(
                ValidationErrorItem(
                    row_number=idx,
                    column="entrance_id",
                    cause="Missing required 'entrance_id'.",
                    remedy="Provide a stable entrance identifier (e.g. E17).",
                )
            )
        elif _looks_like_contact_detail(entrance_id):
            errors.append(ValidationErrorItem(
                row_number=idx,
                column="entrance_id",
                cause="entrance_id appears to contain a phone number or email address.",
                remedy="Replace contact details with a pseudonymous entrance ID before uploading.",
            ))

        lat = _parse_strict_float(get_str("lat"), "lat", idx, errors)
        lon = _parse_strict_float(get_str("lon"), "lon", idx, errors)
        if lat is not None and not (-90.0 <= lat <= 90.0):
            errors.append(
                ValidationErrorItem(
                    row_number=idx,
                    column="lat",
                    cause=f"Latitude {lat} is outside [-90, 90].",
                    remedy="Provide a valid WGS84 latitude (e.g. ~12.91 for Bengaluru).",
                )
            )
            lat = None
        if lon is not None and not (-180.0 <= lon <= 180.0):
            errors.append(
                ValidationErrorItem(
                    row_number=idx,
                    column="lon",
                    cause=f"Longitude {lon} is outside [-180, 180].",
                    remedy="Provide a valid WGS84 longitude (e.g. ~77.64 for Bengaluru).",
                )
            )
            lon = None

        if entrance_id and lat is not None and lon is not None:
            if entrance_id in entrance_coords:
                prev_lat, prev_lon, first_row = entrance_coords[entrance_id]
                if abs(lat - prev_lat) > 1e-6 or abs(lon - prev_lon) > 1e-6:
                    errors.append(
                        ValidationErrorItem(
                            row_number=idx,
                            column="lat, lon",
                            cause=(
                                "Conflicting coordinates for entrance_id: "
                                f"({lat}, {lon}) differs from ({prev_lat}, {prev_lon}) on row {first_row}."
                            ),
                            remedy="Use identical coordinates for one entrance_id or assign distinct entrance IDs.",
                        )
                    )
            else:
                entrance_coords[entrance_id] = (lat, lon, idx)

        weight_g = _parse_strict_int(get_str("weight_g"), "weight_g", idx, errors)
        if weight_g is not None and weight_g <= 0:
            errors.append(
                ValidationErrorItem(
                    row_number=idx,
                    column="weight_g",
                    cause=f"Non-positive weight_g '{weight_g}'.",
                    remedy="Parcel weight in grams must be a positive integer (> 0).",
                )
            )

        w_start_str = get_str("window_start")
        w_end_str = get_str("window_end")
        w_start_s: int | None = None
        w_end_s: int | None = None
        if not w_start_str:
            errors.append(
                ValidationErrorItem(
                    row_number=idx,
                    column="window_start",
                    cause="Missing required 'window_start'.",
                    remedy="Provide 24-hour local time HH:MM (e.g. 14:00).",
                )
            )
        else:
            try:
                w_start_s = ist_to_seconds(w_start_str)
            except ValueError:
                errors.append(
                    ValidationErrorItem(
                        row_number=idx,
                        column="window_start",
                        cause="Invalid window_start time.",
                        remedy="Use 24-hour IST format HH:MM (e.g. 09:00).",
                    )
                )

        if not w_end_str:
            errors.append(
                ValidationErrorItem(
                    row_number=idx,
                    column="window_end",
                    cause="Missing required 'window_end'.",
                    remedy="Provide 24-hour local time HH:MM (e.g. 18:00).",
                )
            )
        else:
            try:
                w_end_s = ist_to_seconds(w_end_str)
            except ValueError:
                errors.append(
                    ValidationErrorItem(
                        row_number=idx,
                        column="window_end",
                        cause="Invalid window_end time.",
                        remedy="Use 24-hour IST format HH:MM (e.g. 18:00).",
                    )
                )

        if w_start_s is not None and w_end_s is not None and w_end_s <= w_start_s:
            errors.append(
                ValidationErrorItem(
                    row_number=idx,
                    column="window_start, window_end",
                    cause="Invalid window: window_end must be strictly after window_start (same-day IST).",
                    remedy="Ensure window_end > window_start within the same local day (overnight windows are not supported).",
                )
            )

        payment = get_str("payment")
        if payment not in VALID_PAYMENTS:
            errors.append(
                ValidationErrorItem(
                    row_number=idx,
                    column="payment",
                    cause="Invalid payment category.",
                    remedy="Use 'COD' or 'prepaid'.",
                )
            )

        address_type = get_str("address_type")
        if address_type not in VALID_ADDRESS_TYPES:
            errors.append(
                ValidationErrorItem(
                    row_number=idx,
                    column="address_type",
                    cause="Invalid address_type.",
                    remedy="Use 'home' or 'office'.",
                )
            )

        addr_complete = _parse_strict_int(get_str("address_complete"), "address_complete", idx, errors)
        if addr_complete is not None and addr_complete not in (0, 1):
            errors.append(
                ValidationErrorItem(
                    row_number=idx,
                    column="address_complete",
                    cause=f"Invalid address_complete '{addr_complete}'.",
                    remedy="Use 1 for complete address or 0 for incomplete address.",
                )
            )

        prior_attempts = _parse_strict_int(get_str("prior_attempts"), "prior_attempts", idx, errors)
        if prior_attempts is not None and prior_attempts < 0:
            errors.append(
                ValidationErrorItem(
                    row_number=idx,
                    column="prior_attempts",
                    cause=f"Negative prior_attempts '{prior_attempts}'.",
                    remedy="Use a non-negative integer (>= 0).",
                )
            )

        prior_failures = _parse_strict_int(get_str("prior_failures"), "prior_failures", idx, errors)
        if prior_failures is not None and prior_failures < 0:
            errors.append(
                ValidationErrorItem(
                    row_number=idx,
                    column="prior_failures",
                    cause=f"Negative prior_failures '{prior_failures}'.",
                    remedy="Use a non-negative integer (>= 0).",
                )
            )

        if (
            prior_attempts is not None
            and prior_failures is not None
            and prior_attempts >= 0
            and prior_failures > prior_attempts
        ):
            errors.append(
                ValidationErrorItem(
                    row_number=idx,
                    column="prior_failures",
                    cause=f"prior_failures ({prior_failures}) exceeds prior_attempts ({prior_attempts}).",
                    remedy="Ensure prior_failures <= prior_attempts.",
                )
            )

        pref_raw = get_str("preferred_slot")
        pref_slot = "unknown" if pref_raw == "" else pref_raw
        if pref_slot not in VALID_SLOTS:
            errors.append(
                ValidationErrorItem(
                    row_number=idx,
                    column="preferred_slot",
                    cause="Invalid preferred_slot.",
                    remedy="Leave blank for unknown, or use 'morning', 'afternoon', or 'evening'.",
                )
            )

        postal_code = get_str("postal_code")
        if postal_code and not re.fullmatch(r"[1-9][0-9]{5}", postal_code):
            errors.append(ValidationErrorItem(
                row_number=idx,
                column="postal_code",
                cause="Invalid Indian postal code format.",
                remedy="Use six digits starting with 1-9, or leave the optional postal code blank.",
            ))

        refs = {column: get_str(column) for column in ADDRESS_REF_COLUMNS}
        for column, value in refs.items():
            if value and (not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}", value)
                          or _looks_like_contact_detail(value)
                          or (value.isdecimal() and len(value) > 6)):
                errors.append(ValidationErrorItem(
                    row_number=idx,
                    column=column,
                    cause=f"Invalid pseudonymous {column}.",
                    remedy="Use up to 64 letters, digits, underscores, or hyphens; do not include names, phone numbers, or address text.",
                ))

        if len(errors) == row_errors_before:
            orders.append(
                Order(
                    order_id=order_id,
                    date=date_str,
                    entrance_id=entrance_id,
                    lat=float(lat),       # type: ignore[arg-type]
                    lon=float(lon),       # type: ignore[arg-type]
                    weight_g=int(weight_g),  # type: ignore[arg-type]
                    window_start_s=int(w_start_s),  # type: ignore[arg-type]
                    window_end_s=int(w_end_s),      # type: ignore[arg-type]
                    payment=payment,      # type: ignore[arg-type]
                    address_type=address_type,  # type: ignore[arg-type]
                    address_complete=int(addr_complete),  # type: ignore[arg-type]
                    prior_attempts=int(prior_attempts),   # type: ignore[arg-type]
                    prior_failures=int(prior_failures),   # type: ignore[arg-type]
                    preferred_slot=pref_slot,  # type: ignore[arg-type]
                    postal_code=postal_code,
                    **refs,
                )
            )

    if row_count == 0 and not any(e.cause.startswith("Malformed CSV") for e in errors):
        errors.append(
            ValidationErrorItem(
                row_number=None,
                column="*",
                cause="CSV contains a header row but zero parcel rows.",
                remedy="Add at least one parcel row or load the demo batch.",
            )
        )

    if len(seen_dates) > 1:
        sorted_dates = ", ".join(sorted(seen_dates))
        errors.append(
            ValidationErrorItem(
                row_number=None,
                column="date",
                cause=f"Mixed planning dates found in batch: {sorted_dates}.",
                remedy="All orders in one dispatch batch must share the same local date.",
            )
        )

    if errors:
        return [], errors
    return orders, []


def summarize_orders_csv_validation(
    csv_text: str, errors: list[ValidationErrorItem]
) -> dict[str, int]:
    """Count logical CSV records, including valid rows in a rejected batch.

    A batch-level error (header or mixed planning dates) requires correcting the
    batch as a whole, so every record is counted as needing correction. No rows
    from a rejected batch are imported, even if some rows validate individually.
    """
    reader = csv.DictReader(io.StringIO(csv_text.lstrip("\ufeff")))
    row_numbers = {
        idx for idx, row in enumerate(reader, start=2)
        if not all(v is None or str(v).strip() == "" for v in row.values())
    }
    total = len(row_numbers)
    invalid_rows = {e.row_number for e in errors if e.row_number in row_numbers}
    if any(e.row_number is None or e.row_number == 1 for e in errors):
        invalid_rows = row_numbers
    duplicates = {
        e.row_number for e in errors
        if e.row_number in row_numbers and e.column == "order_id"
        and e.cause.startswith("Duplicate order_id")
    }
    invalid = len(invalid_rows)
    return {
        "total_records": total,
        "valid_records": total - invalid,
        "invalid_records": invalid,
        "duplicate_records": len(duplicates),
        "manual_correction_records": invalid,
    }

