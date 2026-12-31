"""Pydantic v2 request and response schemas for Raahi REST API v1."""

from __future__ import annotations

from typing import Any, Literal
from datetime import datetime

from pydantic import BaseModel, Field


class ScenarioSettingsSchema(BaseModel):
    region_id: str = "bengaluru"
    city: str = "Bengaluru"
    timezone: str = "Asia/Kolkata"
    depot_id: str = "HUB_HSR"
    depot_name: str = "HSR Layout Hub (Synthetic)"
    depot_lat: float = 12.9116
    depot_lon: float = 77.6389
    num_riders: int = Field(default=4, ge=1, le=60)
    rider_capacity_g: int = Field(default=15000, ge=1000, le=100000)
    shift_start_s: int = Field(default=9 * 3600, ge=0, lt=86400)
    shift_end_s: int = Field(default=18 * 3600, gt=0, le=86400)
    detour_factor: float = Field(default=1.3, ge=1.0, le=3.5)
    speed_kmh: float = Field(default=20.0, ge=5.0, le=80.0)
    entry_service_min: int = Field(default=3, ge=0, le=30)
    per_parcel_service_min: int = Field(default=2, ge=1, le=20)
    travel_rate_per_km: float = Field(default=4.0, ge=0.0, le=100.0)
    labour_rate_per_min: float = Field(default=2.0, ge=0.0, le=50.0)
    retry_cost_rs: float = Field(default=60.0, ge=0.0, le=1000.0)
    contact_cost_rs: float = Field(default=1.0, ge=0.0, le=100.0)
    review_threshold: float = Field(default=0.40, ge=0.05, le=0.95)
    solver_seed: int = 42
    solver_max_iterations: int = Field(default=350, ge=25, le=5000)
    payment_model: Literal["active_route", "fixed_shift"] = "active_route"
    routing_provider: Literal["offline_haversine", "osrm", "local_json"] = "offline_haversine"
    osrm_base_url: str = "https://router.project-osrm.org"
    osrm_profile: str = "driving"
    failure_prevalence_target: float | None = Field(default=None)


class ScenarioSettingsPatch(BaseModel):
    num_riders: int | None = Field(default=None, ge=1, le=60)
    rider_capacity_g: int | None = Field(default=None, ge=1000, le=100000)
    shift_start_s: int | None = Field(default=None, ge=0, lt=86400)
    shift_end_s: int | None = Field(default=None, gt=0, le=86400)
    detour_factor: float | None = Field(default=None, ge=1.0, le=3.5)
    speed_kmh: float | None = Field(default=None, ge=5.0, le=80.0)
    travel_rate_per_km: float | None = Field(default=None, ge=0.0, le=100.0)
    labour_rate_per_min: float | None = Field(default=None, ge=0.0, le=50.0)
    retry_cost_rs: float | None = Field(default=None, ge=0.0, le=1000.0)
    contact_cost_rs: float | None = Field(default=None, ge=0.0, le=100.0)
    review_threshold: float | None = Field(default=None, ge=0.05, le=0.95)
    payment_model: Literal["active_route", "fixed_shift"] | None = None
    routing_provider: Literal["offline_haversine", "osrm", "local_json"] | None = None
    osrm_base_url: str | None = None
    osrm_profile: str | None = None
    failure_prevalence_target: float | None = None
    clear_failure_prevalence_target: bool = False


class DemoLoadRequest(BaseModel):
    fixture: Literal["demo60", "three_parcel", "stress"] = "demo60"
    seed: int = Field(default=42, ge=0, le=999999, strict=True)
    order_count: int | None = Field(default=None, ge=20, le=100, strict=True)


class CreateScenarioRequest(BaseModel):
    batch_name: str = Field(min_length=1, max_length=120)
    fixture: Literal["demo60", "three_parcel", "stress", "clone_active"] = "demo60"
    seed: int = 42
    settings: ScenarioSettingsPatch | None = None


class OptimiseRequest(BaseModel):
    sync: bool = False
    allow_parcel_split: bool = True


class ConfirmationRequest(BaseModel):
    order_id: str = Field(min_length=1)
    confirmed_start_ist: str = Field(pattern=r"^\d{2}:\d{2}$")
    confirmed_end_ist: str = Field(pattern=r"^\d{2}:\d{2}$")


class RiderOutcomeRequest(BaseModel):
    order_id: str = Field(min_length=1)
    rider_id: str = Field(min_length=1)
    status: Literal["delivered", "failed"]
    failure_reason: str = ""
    batch_id: str | None = Field(default=None, min_length=1, max_length=80)
    snapshot_id: str | None = Field(default=None, min_length=1, max_length=80)
    expected_attempts: int | None = Field(default=None, ge=0, le=1)


class GpsLocationRequest(BaseModel):
    rider_id: str = Field(min_length=2, max_length=20)
    batch_id: str = Field(min_length=1, max_length=80)
    snapshot_id: str = Field(min_length=1, max_length=80)
    lat: float = Field(ge=-90, le=90)
    lon: float = Field(ge=-180, le=180)
    accuracy_m: float = Field(ge=0, le=100)
    captured_at: datetime


class GpsOutcomeRequest(BaseModel):
    batch_id: str = Field(min_length=1, max_length=80)
    snapshot_id: str = Field(min_length=1, max_length=80)
    order_id: str = Field(min_length=1, max_length=120)
    status: Literal["delivered", "failed"]
    failure_reason: str = Field(default="", max_length=300)


class GpsProblemRequest(BaseModel):
    batch_id: str = Field(min_length=1, max_length=80)
    snapshot_id: str = Field(min_length=1, max_length=80)
    category: Literal["vehicle_breakdown", "traffic", "address_issue", "safety", "other"]


class OrderOut(BaseModel):
    order_id: str
    date: str
    entrance_id: str
    postal_code: str = ""
    building_ref: str = ""
    floor_ref: str = ""
    landmark_ref: str = ""
    lat: float
    lon: float
    weight_g: int
    window_start_ist: str
    window_end_ist: str
    window_start_s: int
    window_end_s: int
    effective_start_ist: str
    effective_end_ist: str
    payment: str
    address_type: str
    address_complete: int
    prior_attempts: int
    prior_failures: int
    preferred_slot: str
    confirmed_start_ist: str | None = None
    confirmed_end_ist: str | None = None
    has_confirmation: bool = False
    assigned_rider: str | None = None
    assigned_visit_id: str | None = None
    eta_ist: str | None = None
    eta_slot: str | None = None
    failure_prob: float | None = None
    delivery_status: str = "pending"


class JobStatusOut(BaseModel):
    job_id: str
    batch_id: str
    status: Literal["queued", "running", "completed", "failed"]
    progress_pct: int
    stage: str
    snapshot_id: str | None = None
    version_num: int | None = None
    error: str | None = None
    created_at_ist: str
    deduplicated: bool = False


class ApiErrorOut(BaseModel):
    detail: str
    errors: list[dict[str, Any]] = Field(default_factory=list)


class SimControlRequest(BaseModel):
    action: Literal["start", "pause", "resume", "reset", "next_event", "set_speed", "tick"]
    speed: Literal[1, 2, 5, 10, 60] | None = None
    tick_seconds: int | None = Field(default=None, ge=1, le=14400)


class DisruptionTriggerRequest(BaseModel):
    event_type: Literal[
        "customer_unavailable",
        "traffic_congestion",
        "rider_breakdown",
        "road_closure",
        "urgent_order",
        "order_cancellation",
        "failed_delivery",
    ]
    params: dict[str, Any] = Field(default_factory=dict)
    idempotency_key: str | None = None


class CustomerActionRequest(BaseModel):
    action: Literal[
        "confirm_availability",
        "request_slot",
        "add_landmark",
        "authorize_security_desk",
    ]
    start_ist: str | None = Field(default=None, pattern=r"^\d{2}:\d{2}$")
    end_ist: str | None = Field(default=None, pattern=r"^\d{2}:\d{2}$")
    landmark: str | None = None
    authorized: bool | None = None


class DemoStepRequest(BaseModel):
    step: int = Field(ge=1, le=12)


class BusinessRoiRequest(BaseModel):
    source_mode: Literal["current_scenario", "historical_benchmark", "custom"] = "current_scenario"
    scenario_preset: Literal["conservative", "central", "optimistic"] = "central"
    daily_order_volume: int = Field(default=500, ge=1, le=1000000)
    operating_days_per_month: int = Field(default=26, ge=1, le=31)
    operating_months_per_year: int = Field(default=12, ge=1, le=12)
    current_cost_per_delivery_rs: float | None = Field(default=None, ge=0.0, le=10000.0)
    current_failure_rate_pct: float | None = Field(default=None, ge=0.0, le=100.0)
    retry_cost_rs: float | None = Field(default=None, ge=0.0, le=5000.0)
    payment_model: Literal["active_route", "fixed_shift"] = "active_route"
    monthly_subscription_rs: float = Field(default=15000.0, ge=0.0, le=10000000.0)
    implementation_cost_rs: float = Field(default=50000.0, ge=0.0, le=50000000.0)
    adoption_pct: float | None = Field(default=None, ge=0.0, le=100.0)
    custom_saving_per_order_rs: float | None = Field(default=None, ge=-1000.0, le=5000.0)
    env_enabled: bool = False
    vehicle_category: str = ""
    factor_source: str = ""
    publication_date: str = ""
    factor_unit: str = "kg CO2e / km"
    tailpipe_factor_kg_per_km: float | None = Field(default=None, ge=0.0, le=50.0)
    total_energy_wtw_factor_kg_per_km: float | None = Field(default=None, ge=0.0, le=50.0)


class CollectionPreviewRequest(BaseModel):
    batch_id: str = Field(min_length=1, max_length=80)
    snapshot_id: str = Field(min_length=1, max_length=80)
    point_lat: float = Field(ge=-90, le=90, allow_inf_nan=False)
    point_lon: float = Field(ge=-180, le=180, allow_inf_nan=False)
    open_start_s: int = Field(ge=0, lt=86400)
    open_end_s: int = Field(gt=0, le=86400)
    max_distance_m: int = Field(ge=50, le=2000)
    capacity_parcels: int = Field(ge=1, le=50)
    capacity_weight_g: int = Field(ge=100, le=100000)
    consented_order_ids: list[str] = Field(min_length=1, max_length=50)


class WalkingPreviewRequest(BaseModel):
    batch_id: str = Field(min_length=1, max_length=80)
    snapshot_id: str = Field(min_length=1, max_length=80)
    rider_id: str = Field(min_length=1, max_length=20)
    first_stop_index: int = Field(ge=0, le=500)
    stop_count: int = Field(ge=2, le=8)
    parking_lat: float = Field(ge=-90, le=90, allow_inf_nan=False)
    parking_lon: float = Field(ge=-180, le=180, allow_inf_nan=False)
    walk_speed_kmh: float = Field(ge=1, le=7, allow_inf_nan=False)
    walk_detour: float = Field(ge=1, le=3, allow_inf_nan=False)
    max_carry_g: int = Field(ge=100, le=20000)
    max_walk_m: int = Field(ge=50, le=3000)
    direct_search_min: float = Field(ge=0, le=30, allow_inf_nan=False)
    parking_search_min: float = Field(ge=0, le=30, allow_inf_nan=False)
    parking_assumed_permitted: bool


class BalancePreviewRequest(BaseModel):
    batch_id: str = Field(min_length=1, max_length=80)
    snapshot_id: str = Field(min_length=1, max_length=80)
    max_extra_cost_rs: float = Field(ge=0, le=1000, allow_inf_nan=False)
    max_moves: int = Field(default=3, ge=1, le=3)
