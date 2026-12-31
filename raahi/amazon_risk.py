"""Leakage-controlled observed Amazon features; no synthetic inputs or outcome fields."""
from __future__ import annotations
import numpy as np
import pandas as pd

CITIES = ("Austin", "Boston", "Chicago", "Los Angeles", "Seattle")
FEATURES = ("log_volume", "log_longest_dimension", "log_service_seconds", "has_window",
            "window_hours", "volume_missing") + tuple(f"city_{c}" for c in CITIES) + tuple(f"weekday_{i}" for i in range(7))
RAW_COLUMNS = ("city", "local_date", "depth_cm", "height_cm", "width_cm", "volume_cm3",
               "planned_service_seconds", "window_hours")
# Only a SELECT allowlist. Route/package identifiers are used for grouping and audit, never model features.
FEATURE_SQL = """r.city, r.local_date, p.depth_cm, p.height_cm, p.width_cm, p.volume_cm3,
p.planned_service_seconds,
(julianday(p.window_end_utc)-julianday(p.window_start_utc))*24 AS window_hours"""


def observed_features(rows: pd.DataFrame) -> np.ndarray:
    """Construct a fixed, deterministic, finite feature matrix from observed inputs."""
    n = len(rows)
    cols = []
    vals = rows["volume_cm3"].to_numpy(dtype=float)
    valid = np.isfinite(vals) & (vals > 0)
    cols.append(np.log1p(np.where(valid, vals, 0)))
    dims = np.column_stack([rows[c].to_numpy(dtype=float) for c in ("depth_cm", "height_cm", "width_cm")])
    dims = np.where(np.isfinite(dims) & (dims > 0), dims, 0)
    cols.append(np.log1p(dims.max(axis=1)))
    serv = rows["planned_service_seconds"].to_numpy(dtype=float)
    cols.append(np.log1p(np.where(np.isfinite(serv) & (serv >= 0), serv, 0)))
    window = rows["window_hours"].to_numpy(dtype=float)
    valid_window = np.isfinite(window) & (window > 0)
    cols.extend([valid_window.astype(float), np.where(valid_window, window, 0), (~valid).astype(float)])
    city = rows["city"].to_numpy()
    if any(c not in CITIES for c in pd.unique(city)):
        raise ValueError("Unsupported city; do not extrapolate to unobserved cities.")
    cols.extend([(city == c).astype(float) for c in CITIES])
    dow = pd.to_datetime(rows["local_date"], format="%Y-%m-%d", errors="raise").dt.dayofweek.to_numpy()
    cols.extend([(dow == i).astype(float) for i in range(7)])
    result = np.column_stack(cols).astype(np.float32)
    assert result.shape == (n, len(FEATURES)) and np.isfinite(result).all()
    return result


SPLIT_ENDS = ("2018-08-07", "2018-08-09", "2018-08-11")
SPLITS = ("train", "tuning", "calibration", "test")


def split_for_date(date: str) -> str:
    if date < SPLIT_ENDS[0]: return "train"
    if date < SPLIT_ENDS[1]: return "tuning"
    if date < SPLIT_ENDS[2]: return "calibration"
    return "test"


def calibrated_prob(model, calibrator, X: np.ndarray) -> np.ndarray:
    """Apply calibration fitted only on the dedicated calibration period."""
    raw = np.clip(model.predict_proba(X)[:, 1], 1e-7, 1 - 1e-7)
    logits = np.log(raw / (1 - raw)).reshape(-1, 1)
    return np.clip(calibrator.predict_proba(logits)[:, 1], 1e-7, 1 - 1e-7)
