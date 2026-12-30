"""First-attempt failure risk model: chronological 60/15/15 split, sklearn pipeline, calibration metrics, and slot scoring."""

from __future__ import annotations

import datetime as dt
import hashlib
import warnings
from dataclasses import dataclass, field
from typing import Any

import numpy as np
import pandas as pd
from sklearn.compose import ColumnTransformer
from sklearn.impute import SimpleImputer
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import average_precision_score, brier_score_loss, precision_score, recall_score
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import OneHotEncoder, StandardScaler

from raahi.models import Order, ParcelRisk, SlotName, slot_for_time

CATEGORICAL_FEATURES = [
    "proposed_slot",
    "weekday",
    "address_type",
    "payment",
    "slot_pref_match",
    "address_slot_interaction",
]
NUMERIC_FEATURES = [
    "address_complete",
    "smoothed_failure_rate",
    "history_size_log",
    "cold_start",
]
ALL_MODEL_FEATURES = CATEGORICAL_FEATURES + NUMERIC_FEATURES

FORBIDDEN_LEAKAGE_COLUMNS = {
    "failed_first_attempt",
    "outcome_status",
    "true_prob",
    "realised_outcome",
    "delivered",
    "attempt_timestamp",
}

SLOTS: tuple[SlotName, ...] = ("morning", "afternoon", "evening")


def _slot_pref_match_label(proposed_slot: str, preferred_slot: str) -> str:
    pref = (preferred_slot or "").strip().lower()
    if pref in ("", "unknown", "none", "nan"):
        return "unknown"
    return "match" if pref == proposed_slot else "mismatch"


def build_feature_dataframe(
    records_df: pd.DataFrame,
    train_prior_rate: float,
    smoothing_alpha: float = 2.0,
) -> pd.DataFrame:
    """Transform raw pre-dispatch records into strictly leakage-free model feature DataFrame."""
    df = records_df.copy()

    # Explicitly ignore any outcome/leakage columns
    proposed_slot = df["proposed_slot"].astype(str).str.strip().str.lower()
    weekday = df["weekday"].astype(str).str.strip()
    address_type = df["address_type"].astype(str).str.strip().str.lower()
    payment = df["payment"].astype(str).str.strip()
    preferred = df["preferred_slot"].fillna("").astype(str).str.strip().str.lower()

    prior_att = pd.to_numeric(df["prior_attempts"], errors="coerce").fillna(0.0).clip(lower=0.0)
    prior_fail = pd.to_numeric(df["prior_failures"], errors="coerce").fillna(0.0).clip(lower=0.0)
    addr_complete = pd.to_numeric(df["address_complete"], errors="coerce")

    cold_start = (prior_att <= 0).astype(float)
    smoothed_rate = (prior_fail + smoothing_alpha * train_prior_rate) / (prior_att + smoothing_alpha)
    history_size_log = np.log1p(prior_att)

    slot_pref_match = [
        _slot_pref_match_label(ps, pf) for ps, pf in zip(proposed_slot, preferred)
    ]
    addr_slot_inter = [f"{at}__{ps}" for at, ps in zip(address_type, proposed_slot)]

    return pd.DataFrame(
        {
            "proposed_slot": proposed_slot,
            "weekday": weekday,
            "address_type": address_type,
            "payment": payment,
            "slot_pref_match": slot_pref_match,
            "address_slot_interaction": addr_slot_inter,
            "address_complete": addr_complete,
            "smoothed_failure_rate": smoothed_rate,
            "history_size_log": history_size_log,
            "cold_start": cold_start,
        }
    )


@dataclass
class SplitEvaluation:
    """Evaluation metrics for one chronological split."""

    split_name: str
    date_range: str
    sample_size: int
    failure_prevalence: float
    precision: float | None
    recall: float | None
    average_precision: float | None
    brier_score: float | None
    baseline_brier_score: float | None
    brier_improvement_pct: float | None
    undefined_notes: list[str] = field(default_factory=list)
    risk_band_table: list[dict[str, Any]] = field(default_factory=list)


@dataclass
class RiskModelBundle:
    """Trained scikit-learn risk pipeline, metadata, and chronological evaluation report."""

    available: bool
    model_version: str
    pipeline: Pipeline | None
    train_prior_rate: float
    review_threshold: float
    split_evaluations: dict[str, SplitEvaluation] = field(default_factory=dict)
    feature_names: list[str] = field(default_factory=list)
    coefficients: np.ndarray | None = None
    error_message: str = ""

    def score_order_slot(self, order: Order, slot: SlotName) -> tuple[float, tuple[str, ...]]:
        """Score failure probability in [0, 1] for one order in a proposed slot with top-2 factor notes."""
        if not self.available or self.pipeline is None:
            return 0.0, ("Risk model unavailable",)

        weekday = dt.date.fromisoformat(order.date).strftime("%A")
        row_df = pd.DataFrame(
            [
                {
                    "proposed_slot": slot,
                    "weekday": weekday,
                    "address_type": order.address_type,
                    "payment": order.payment,
                    "preferred_slot": order.preferred_slot,
                    "prior_attempts": order.prior_attempts,
                    "prior_failures": order.prior_failures,
                    "address_complete": order.address_complete,
                }
            ]
        )
        X = build_feature_dataframe(row_df, train_prior_rate=self.train_prior_rate)
        probs = self.pipeline.predict_proba(X)[:, 1]
        prob = float(np.clip(probs[0], 0.0, 1.0))
        factors = self._explain_single_row(X, order, slot)
        return prob, factors

    def score_order_all_slots(self, order: Order) -> dict[SlotName, tuple[float, tuple[str, ...]]]:
        """Score morning, afternoon, and evening slots for one order."""
        return {slot: self.score_order_slot(order, slot) for slot in SLOTS}

    def score_order_at_eta(self, order: Order, eta_seconds: int) -> ParcelRisk:
        """Rescore a parcel at its final simulated ETA and compute all feasible slot scores."""
        eta_slot = slot_for_time(eta_seconds)
        prob, factors = self.score_order_slot(order, eta_slot)
        slot_probs: dict[str, float] = {}
        for s in SLOTS:
            sp, _ = self.score_order_slot(order, s)
            slot_probs[s] = sp
        return ParcelRisk(
            order_id=order.order_id,
            slot=eta_slot,
            failure_prob=prob,
            model_version=self.model_version,
            top_factors=factors,
            slot_probs=slot_probs,
        )

    def precompute_slot_scores(
        self, orders: list[Order]
    ) -> dict[str, dict[SlotName, tuple[float, tuple[str, ...]]]]:
        """Batch-score all (order, slot) pairs in one vectorized transform/predict call."""
        if not self.available or self.pipeline is None or not orders:
            return {}

        rows: list[dict[str, Any]] = []
        keys: list[tuple[Order, SlotName]] = []
        for order in orders:
            weekday = dt.date.fromisoformat(order.date).strftime("%A")
            for slot in SLOTS:
                keys.append((order, slot))
                rows.append(
                    {
                        "proposed_slot": slot,
                        "weekday": weekday,
                        "address_type": order.address_type,
                        "payment": order.payment,
                        "preferred_slot": order.preferred_slot,
                        "prior_attempts": order.prior_attempts,
                        "prior_failures": order.prior_failures,
                        "address_complete": order.address_complete,
                    }
                )

        X = build_feature_dataframe(pd.DataFrame(rows), train_prior_rate=self.train_prior_rate)
        probs = np.clip(self.pipeline.predict_proba(X)[:, 1], 0.0, 1.0)
        prep = self.pipeline.named_steps["preprocessor"]
        transformed = prep.transform(X)
        mat = transformed.toarray() if hasattr(transformed, "toarray") else np.asarray(transformed)

        out: dict[str, dict[SlotName, tuple[float, tuple[str, ...]]]] = {}
        for i, (order, slot) in enumerate(keys):
            factors = self._explain_transformed_row(mat[i], order, slot)
            out.setdefault(order.order_id, {})[slot] = (float(probs[i]), factors)
        return out

    def _explain_single_row(self, X: pd.DataFrame, order: Order, slot: SlotName) -> tuple[str, ...]:
        """Extract up to two descriptive feature contributions from fitted logistic coefficients."""
        if self.pipeline is None or self.coefficients is None or not self.feature_names:
            return ()

        prep = self.pipeline.named_steps["preprocessor"]
        transformed = prep.transform(X)
        vec = transformed.toarray()[0] if hasattr(transformed, "toarray") else np.asarray(transformed)[0]
        return self._explain_transformed_row(vec, order, slot)

    def _explain_transformed_row(
        self, vec: np.ndarray, order: Order, slot: SlotName
    ) -> tuple[str, ...]:
        if self.coefficients is None or not self.feature_names:
            return ()

        contribs = vec * self.coefficients
        # Group contributions by human-readable concept (active features with |contrib| > 1e-4)
        labeled: list[tuple[float, str]] = []
        for fname, val, c in zip(self.feature_names, vec, contribs):
            if abs(val) < 1e-9 or abs(c) < 1e-3:
                continue
            desc = _humanize_feature(fname, order, slot, c)
            if desc:
                labeled.append((c, desc))

        # Deduplicate descriptions keeping largest magnitude per description
        best_by_desc: dict[str, float] = {}
        for c, desc in labeled:
            if desc not in best_by_desc or abs(c) > abs(best_by_desc[desc]):
                best_by_desc[desc] = c

        ranked = sorted(best_by_desc.items(), key=lambda kv: abs(kv[1]), reverse=True)
        return tuple(desc for desc, _ in ranked[:2])


def _humanize_feature(fname: str, order: Order, slot: SlotName, contrib: float) -> str:
    direction = "higher risk" if contrib > 0 else "lower risk"
    if "payment_COD" in fname:
        return f"COD payment ({direction})"
    if "payment_prepaid" in fname:
        return f"Prepaid payment ({direction})"
    if "address_complete" in fname:
        status = "complete" if order.address_complete == 1 else "incomplete"
        return f"Address {status} ({direction})"
    if "smoothed_failure_rate" in fname:
        return (
            f"Prior history {order.prior_failures}/{order.prior_attempts} ({direction})"
            if order.prior_attempts > 0
            else f"No prior history ({direction})"
        )
    if "cold_start" in fname:
        return f"New customer cold-start ({direction})"
    if "slot_pref_match_mismatch" in fname:
        return f"{slot.title()} vs {order.preferred_slot} preference ({direction})"
    if "slot_pref_match_match" in fname:
        return f"Matches {order.preferred_slot} preference ({direction})"
    if "address_slot_interaction_" in fname:
        return f"{order.address_type.title()} in {slot} ({direction})"
    if "proposed_slot_" in fname:
        return f"{slot.title()} slot ({direction})"
    if "weekday_" in fname:
        return f"Day of week ({direction})"
    if "history_size_log" in fname:
        return f"Customer history depth ({direction})"
    return ""


def _evaluate_split(
    split_name: str,
    dates: list[str],
    y_true: np.ndarray,
    y_prob: np.ndarray,
    train_prior_rate: float,
    threshold: float,
) -> SplitEvaluation:
    n = int(len(y_true))
    date_range = f"{dates[0]} to {dates[-1]}" if dates else "N/A"
    notes: list[str] = []

    if n == 0:
        return SplitEvaluation(
            split_name=split_name,
            date_range=date_range,
            sample_size=0,
            failure_prevalence=0.0,
            precision=None,
            recall=None,
            average_precision=None,
            brier_score=None,
            baseline_brier_score=None,
            brier_improvement_pct=None,
            undefined_notes=["Split has 0 rows; metrics undefined."],
        )

    prev = float(np.mean(y_true))
    y_pred = (y_prob >= threshold).astype(int)

    pos_true = int(np.sum(y_true == 1))
    pos_pred = int(np.sum(y_pred == 1))

    if pos_pred == 0:
        prec: float | None = None
        notes.append(f"Precision undefined: 0 observations scored >= {threshold:.2f} threshold.")
    else:
        prec = float(precision_score(y_true, y_pred, zero_division=0))

    if pos_true == 0:
        rec: float | None = None
        ap: float | None = None
        notes.append("Recall and Average Precision undefined: 0 positive failures in split.")
    else:
        rec = float(recall_score(y_true, y_pred, zero_division=0))
        ap = float(average_precision_score(y_true, y_prob))

    brier = float(brier_score_loss(y_true, y_prob))
    baseline_probs = np.full_like(y_prob, fill_value=train_prior_rate, dtype=float)
    base_brier = float(brier_score_loss(y_true, baseline_probs))
    brier_imp = ((base_brier - brier) / base_brier * 100.0) if base_brier > 0 else None

    bands = [
        ("0.00–0.20", 0.0, 0.20),
        ("0.20–0.40", 0.20, 0.40),
        ("0.40–0.60", 0.40, 0.60),
        ("0.60–1.00", 0.60, 1.01),
    ]
    band_rows: list[dict[str, Any]] = []
    for label, lo, hi in bands:
        mask = (y_prob >= lo) & (y_prob < hi)
        cnt = int(np.sum(mask))
        band_rows.append(
            {
                "risk_band": label,
                "count": cnt,
                "mean_predicted": float(np.mean(y_prob[mask])) if cnt > 0 else None,
                "observed_rate": float(np.mean(y_true[mask])) if cnt > 0 else None,
                "baseline_rate": train_prior_rate,
            }
        )

    return SplitEvaluation(
        split_name=split_name,
        date_range=date_range,
        sample_size=n,
        failure_prevalence=prev,
        precision=prec,
        recall=rec,
        average_precision=ap,
        brier_score=brier,
        baseline_brier_score=base_brier,
        brier_improvement_pct=brier_imp,
        undefined_notes=notes,
        risk_band_table=band_rows,
    )


def train_risk_model(
    history_df: pd.DataFrame,
    review_threshold: float = 0.40,
) -> RiskModelBundle:
    """Train logistic regression risk model on chronological 60/15/15 date splits.

    Excludes cancellations before dispatch and unknown outcomes.
    Fits all preprocessing transforms strictly on the training split.
    """
    if history_df is None or history_df.empty:
        return RiskModelBundle(
            available=False,
            model_version="unavailable",
            pipeline=None,
            train_prior_rate=0.0,
            review_threshold=review_threshold,
            error_message="Historical attempts dataset is empty.",
        )

    df = history_df.copy()
    if "outcome_status" in df.columns:
        df = df[df["outcome_status"].astype(str).str.strip().str.lower() == "completed"].copy()

    df["failed_num"] = pd.to_numeric(df["failed_first_attempt"], errors="coerce")
    df = df[df["failed_num"].isin([0, 1])].copy()
    if df.empty:
        return RiskModelBundle(
            available=False,
            model_version="unavailable",
            pipeline=None,
            train_prior_rate=0.0,
            review_threshold=review_threshold,
            error_message="No valid completed first-attempt rows remain after excluding cancellations and unknowns.",
        )

    if "date" not in df.columns and "attempt_timestamp" in df.columns:
        df["date"] = df["attempt_timestamp"].astype(str).str.slice(0, 10)

    df["date"] = df["date"].astype(str).str.strip()
    unique_dates = sorted(df["date"].unique())

    if len(unique_dates) < 3:
        return RiskModelBundle(
            available=False,
            model_version="unavailable",
            pipeline=None,
            train_prior_rate=0.0,
            review_threshold=review_threshold,
            error_message=f"Need at least 3 distinct dates for train/val/test chronological split; found {len(unique_dates)}.",
        )

    if len(unique_dates) == 90:
        train_dates = unique_dates[:60]
        val_dates = unique_dates[60:75]
        test_dates = unique_dates[75:90]
    else:
        n_d = len(unique_dates)
        i1 = max(1, int(round(n_d * 0.67)))
        i2 = max(i1 + 1, int(round(n_d * 0.83)))
        if i2 >= n_d:
            i2 = n_d - 1
            i1 = max(1, i2 - 1)
        train_dates = unique_dates[:i1]
        val_dates = unique_dates[i1:i2]
        test_dates = unique_dates[i2:]

    train_df = df[df["date"].isin(train_dates)].copy()
    val_df = df[df["date"].isin(val_dates)].copy()
    test_df = df[df["date"].isin(test_dates)].copy()

    y_train = train_df["failed_num"].astype(int).to_numpy()
    if len(np.unique(y_train)) < 2:
        return RiskModelBundle(
            available=False,
            model_version="unavailable",
            pipeline=None,
            train_prior_rate=float(np.mean(y_train)) if len(y_train) else 0.0,
            review_threshold=review_threshold,
            error_message="Training split contains only one class; logistic regression cannot be fitted.",
        )

    train_prior_rate = float(np.mean(y_train))

    X_train = build_feature_dataframe(train_df, train_prior_rate=train_prior_rate)
    X_val = build_feature_dataframe(val_df, train_prior_rate=train_prior_rate)
    X_test = build_feature_dataframe(test_df, train_prior_rate=train_prior_rate)

    y_val = val_df["failed_num"].astype(int).to_numpy()
    y_test = test_df["failed_num"].astype(int).to_numpy()

    preprocessor = ColumnTransformer(
        transformers=[
            (
                "cat",
                OneHotEncoder(handle_unknown="ignore"),
                CATEGORICAL_FEATURES,
            ),
            (
                "num",
                Pipeline(
                    steps=[
                        ("imputer", SimpleImputer(strategy="mean")),
                        ("scaler", StandardScaler()),
                    ]
                ),
                NUMERIC_FEATURES,
            ),
        ]
    )

    pipeline = Pipeline(
        steps=[
            ("preprocessor", preprocessor),
            ("clf", LogisticRegression(max_iter=1000, C=1.0, random_state=42)),
        ]
    )

    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        pipeline.fit(X_train, y_train)

    p_train = np.clip(pipeline.predict_proba(X_train)[:, 1], 0.0, 1.0)
    p_val = np.clip(pipeline.predict_proba(X_val)[:, 1], 0.0, 1.0) if len(X_val) else np.array([])
    p_test = np.clip(pipeline.predict_proba(X_test)[:, 1], 0.0, 1.0) if len(X_test) else np.array([])

    evals = {
        "train": _evaluate_split(f"Train (earliest {len(train_dates)}d)", train_dates, y_train, p_train, train_prior_rate, review_threshold),
        "val": _evaluate_split(f"Validation (next {len(val_dates)}d)", val_dates, y_val, p_val, train_prior_rate, review_threshold),
        "test": _evaluate_split(f"Test (final {len(test_dates)}d untouched)", test_dates, y_test, p_test, train_prior_rate, review_threshold),
    }

    feat_names = list(pipeline.named_steps["preprocessor"].get_feature_names_out())
    coefs = pipeline.named_steps["clf"].coef_[0]
    sig = hashlib.sha256(
        f"{len(train_df)}:{train_dates[0]}:{test_dates[-1]}:{train_prior_rate:.6f}".encode("utf-8")
    ).hexdigest()[:8]
    model_version = f"logreg_v1_{sig}"

    return RiskModelBundle(
        available=True,
        model_version=model_version,
        pipeline=pipeline,
        train_prior_rate=train_prior_rate,
        review_threshold=review_threshold,
        split_evaluations=evals,
        feature_names=feat_names,
        coefficients=coefs,
    )

