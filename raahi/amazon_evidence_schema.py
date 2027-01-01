"""Schema for locally generated Phase 4 evaluation served to frontend clients."""
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

Count = Annotated[int, Field(ge=0)]
Probability = Annotated[float, Field(ge=0, le=1)]
Nonnegative = Annotated[float, Field(ge=0)]


class StrictEvidence(BaseModel):
    model_config = ConfigDict(strict=True, allow_inf_nan=False)


class ReviewMetrics(StrictEvidence):
    threshold: Probability
    reviewed: Count
    review_pct: Probability
    true_positives: Count
    false_positives: Count
    precision: Probability | None
    recall: Probability | None
    lift: Nonnegative | None


class RiskMetrics(StrictEvidence):
    n: Count
    failures: Count
    prevalence: Probability
    average_precision: Probability | None
    roc_auc: Probability | None
    brier: Probability
    log_loss: Nonnegative
    mean_score: Probability
    review: ReviewMetrics | None = None


class SplitCounts(StrictEvidence):
    start: str
    end: str
    n: Count
    failures: Count
    routes: Count


class HeldOutMetrics(StrictEvidence):
    selected_model: RiskMetrics
    global_prior: RiskMetrics
    city_prior: RiskMetrics


class CityMetrics(StrictEvidence):
    model: RiskMetrics
    city_prior: RiskMetrics


class CalibrationBand(StrictEvidence):
    band: Count
    n: Count
    mean_predicted: Probability
    observed_rate: Probability


class Sensitivity(StrictEvidence):
    excluded_metadata_conflicts: Count
    holdout_conflicts: Count
    holdout_with_conflicts: RiskMetrics


class AmazonRiskReport(StrictEvidence):
    schema_version: Literal[1]
    model_version: str
    dataset: str
    selected_model: str
    screening_status: Literal["research_only", "benchmark_only"]
    screening_eligible: bool
    source_candidate_count: Count
    source_failures: Count
    split_counts: dict[str, SplitCounts]
    test: HeldOutMetrics
    by_city: dict[str, CityMetrics]
    threshold: Probability
    notes: list[str]
    calibration_bands: list[CalibrationBand]
    sensitivity: Sensitivity
    without_planned_service_sensitivity: RiskMetrics | None = None
    route_cluster_bootstrap_95: dict[str, list[float]] | None = None
