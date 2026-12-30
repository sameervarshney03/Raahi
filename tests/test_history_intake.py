"""Tests of strict historical CSV intake and offline evaluation."""
import pytest

from raahi.fixtures import generate_historical_attempts
from raahi.history_intake import HISTORY_COLUMNS, HistoryValidationError, evaluate_history_csv, parse_history_csv


def sample(days=90, attempts_per_day=20):
    return generate_historical_attempts(seed=42, days=days, attempts_per_day=attempts_per_day).loc[:, list(HISTORY_COLUMNS)]


def encode(df):
    return df.to_csv(index=False).encode("utf-8")


def test_history_evaluation_uses_all_completed_dates_and_keeps_provenance():
    data = sample(days=120)
    result = evaluate_history_csv(encode(data), provenance="synthetic")
    assert result["model_available"]
    assert result["provenance"] == "synthetic"
    assert result["evaluation_only"] is True and result["provenance_verified"] is False
    assert result["completed"] == int((data.outcome_status == "completed").sum())
    assert sum(s["sample_size"] for s in result["split_evaluations"].values()) == result["completed"]
    assert result["split_evaluations"]["test"]["date_range"].endswith(str(data.date.max()))
    train, val, test = (result["split_evaluations"][key]["date_range"].split(" to ") for key in ("train", "val", "test"))
    assert train[1] < val[0] <= val[1] < test[0] <= test[1]


@pytest.mark.parametrize("column,value", [
    ("date", "not-a-date"), ("weekday", "Monday, mobile number 0000000000"),
    ("payment", "cash"), ("preferred_slot", "midnight"),
    ("prior_attempts", "-1"), ("prior_failures", "999999"),
    ("address_complete", "3"), ("outcome_status", "not-known"),
    ("failed_first_attempt", "2"),
])
def test_reject_invalid_history_without_echoing_raw_values(column, value):
    df = sample(days=5).head(2).copy()
    df[column] = df[column].astype(str)
    df.loc[df.index[0], column] = value
    with pytest.raises(HistoryValidationError) as exc:
        parse_history_csv(encode(df))
    assert f"Row 2, {column}" in str(exc.value)
    assert "0000000000" not in str(exc.value)


def test_reject_extra_identifiers_and_missing_fields():
    df = sample(days=5).head(2)
    with pytest.raises(HistoryValidationError):
        parse_history_csv(encode(df.assign(customer_name="private")))
    with pytest.raises(HistoryValidationError):
        parse_history_csv(encode(df.drop(columns=["date"])))


def test_tiny_history_has_no_model_and_no_silent_synthetic_fallback():
    result = evaluate_history_csv(encode(sample(days=1)), provenance="anonymized_operational")
    assert not result["model_available"]
    assert result["provenance"] == "anonymized_operational"
    assert result["model_error"]
    assert result["split_evaluations"] == {}
