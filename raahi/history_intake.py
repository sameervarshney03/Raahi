"""Strict, local-only intake and evaluation of anonymised first-attempt history."""
from __future__ import annotations

import csv
import datetime as dt
import io
from collections import Counter
from dataclasses import asdict
from pathlib import Path

import pandas as pd

from raahi.risk import train_risk_model

HISTORY_COLUMNS = (
    "date", "proposed_slot", "weekday", "address_type", "payment",
    "preferred_slot", "prior_attempts", "prior_failures", "address_complete",
    "outcome_status", "failed_first_attempt",
)
MAX_BYTES = 8 * 1024 * 1024
MAX_ROWS = 50_000


class HistoryValidationError(ValueError):
    """A safe validation error that does not echo raw cells."""


def parse_history_csv(raw: bytes) -> pd.DataFrame:
    if not raw or len(raw) > MAX_BYTES:
        raise HistoryValidationError("History CSV must be non-empty and at most 8 MiB.")
    try:
        content = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise HistoryValidationError("History CSV must use UTF-8 encoding.") from None
    reader = csv.reader(io.StringIO(content, newline=""), strict=True)
    rows: list[dict] = []
    try:
        header = next(reader, [])
        if len(header) != len(HISTORY_COLUMNS) or set(header) != set(HISTORY_COLUMNS):
            raise HistoryValidationError("Use exactly the historical attempts template columns; no identifiers or extra fields.")
        for cells in reader:
            line = reader.line_num
            if len(rows) >= MAX_ROWS:
                raise HistoryValidationError("History CSV exceeds 50,000 records.")
            if len(cells) != len(header):
                raise HistoryValidationError(f"Row {line}: incorrect number of columns.")
            r = dict(zip(header, cells))
            def fail(column: str, reason: str) -> None:
                raise HistoryValidationError(f"Row {line}, {column}: {reason}")
            try:
                date = dt.date.fromisoformat(r["date"])
                if date.isoformat() != r["date"]:
                    raise ValueError
            except ValueError:
                fail("date", "use YYYY-MM-DD.")
            if r["weekday"] != date.strftime("%A"):
                fail("weekday", "must match the date.")
            for column, allowed in (
                ("proposed_slot", {"morning", "afternoon", "evening"}),
                ("preferred_slot", {"morning", "afternoon", "evening", "", "unknown"}),
                ("address_type", {"home", "office"}),
                ("payment", {"COD", "prepaid"}),
                ("address_complete", {"0", "1"}),
                ("outcome_status", {"completed", "cancelled_before_dispatch", "unknown"}),
            ):
                if r[column] not in allowed:
                    fail(column, "value is not in the template's allowed options.")
            for column in ("prior_attempts", "prior_failures"):
                value = r[column]
                if not value.isascii() or not value.isdigit() or len(value) > 7:
                    fail(column, "use a non-negative integer (up to 7 digits).")
                r[column] = int(value)
            if r["prior_failures"] > r["prior_attempts"]:
                fail("prior_failures", "cannot exceed prior attempts.")
            completed = r["outcome_status"] == "completed"
            if (completed and r["failed_first_attempt"] not in {"0", "1"}) or (
                    not completed and r["failed_first_attempt"] != ""):
                fail("failed_first_attempt", "use 0/1 only for completed attempts; leave excluded outcomes blank.")
            r["address_complete"] = int(r["address_complete"])
            rows.append(r)
    except csv.Error:
        raise HistoryValidationError(f"Malformed CSV at or near line {reader.line_num}.") from None
    if not rows:
        raise HistoryValidationError("History CSV contains no attempts.")
    return pd.DataFrame(rows, columns=HISTORY_COLUMNS)


def evaluate_history_csv(raw: bytes, *, provenance: str, review_threshold: float = .40) -> dict:
    """Fit and report aggregate metrics only; never replace the active model."""
    if provenance not in {"synthetic", "anonymized_operational"}:
        raise ValueError("Select synthetic or anonymized_operational provenance.")
    if not .05 <= review_threshold <= .95:
        raise ValueError("Review threshold must be between 0.05 and 0.95.")
    df = parse_history_csv(raw)
    counts = Counter(df["outcome_status"])
    rb = train_risk_model(df, review_threshold)
    splits = {key: asdict(value) for key, value in rb.split_evaluations.items()}
    warnings = ["Provenance is operator-declared, not independently verified.",
                "Prior histories must be computed strictly before each attempt; this cannot be verified from aggregate rows.",
                "Evaluation is local only and does not change deployed model, orders, or plans."]
    # Keep readiness advisory; held-out quality is not equivalent to a field pilot.
    eligible = counts["completed"]
    if eligible < 500 or df.loc[df["outcome_status"] == "completed", "date"].nunique() < 30:
        warnings.append("Small sample or short observation period; collect more records before considering deployment.")
    test = splits.get("test", {})
    if test and (test.get("brier_improvement_pct") is None or test["brier_improvement_pct"] <= 0):
        warnings.append("Held-out Brier score does not improve over the constant training-rate baseline.")
    if test and test.get("average_precision") is None:
        warnings.append("Held-out failures are insufficient to estimate average precision.")
    return {
        "provenance": provenance, "provenance_verified": False,
        "evaluation_only": True, "rows": len(df), "completed": eligible,
        "excluded": len(df) - eligible, "model_available": rb.available,
        "model_version": rb.model_version, "review_threshold": review_threshold,
        "split_evaluations": splits, "model_error": rb.error_message or None,
        "warnings": warnings,
    }


def evaluate_history_file(path: Path, *, provenance: str, review_threshold: float = .40) -> dict:
    with path.open("rb") as handle:
        raw = handle.read(MAX_BYTES + 1)
    return evaluate_history_csv(raw, provenance=provenance, review_threshold=review_threshold)
