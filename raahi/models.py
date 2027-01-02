"""Typed domain models for Raahi last-mile delivery planning."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal

PaymentType = Literal["COD", "prepaid"]
AddressType = Literal["home", "office"]
SlotName = Literal["morning", "afternoon", "evening"]
PreferredSlot = Literal["morning", "afternoon", "evening", "unknown"]
RiderPaymentModel = Literal["active_route", "fixed_shift"]
RoutingProvider = Literal["offline_haversine", "osrm", "local_json"]

DEFAULT_DEPOT_ID = "HUB_HSR"
DEFAULT_DEPOT_NAME = "HSR Layout Hub (Synthetic)"
DEFAULT_DEPOT_LAT = 12.9116
DEFAULT_DEPOT_LON = 77.6389


def seconds_to_ist(seconds: int) -> str:
    """Format seconds since local midnight as HH:MM."""
    mins = int(round(seconds / 60.0))
    hours, rem = divmod(mins, 60)
    return f"{hours:02d}:{rem:02d}"


def ist_to_seconds(hhmm: str) -> int:
    """Parse strict HH:MM 24-hour local time string into seconds since midnight."""
    text = hhmm.strip()
    parts = text.split(":")
    if len(parts) != 2:
        raise ValueError(f"Invalid HH:MM time '{hhmm}'")
    h_str, m_str = parts
    if not (h_str.isdigit() and m_str.isdigit()) or len(h_str) != 2 or len(m_str) != 2:
        raise ValueError(f"Invalid HH:MM time '{hhmm}'")
    hour = int(h_str)
    minute = int(m_str)
    if hour < 0 or hour > 23 or minute < 0 or minute > 59:
        raise ValueError(f"Time out of range '{hhmm}'")
    return hour * 3600 + minute * 60


def slot_for_time(seconds: int) -> SlotName:
    """Classify a local wall-clock time (seconds since midnight) into morning/afternoon/evening."""
    if seconds < 12 * 3600:
        return "morning"
    if seconds < 16 * 3600:
        return "afternoon"
    return "evening"


def slot_bounds(slot: SlotName) -> tuple[int, int]:
    """Return [start_s, end_s] bounds in seconds since midnight for a slot.

    Morning: before 12:00 (00:00 - 11:59 -> service start < 12:00, upper end 12:00)
    Afternoon: 12:00 - 15:59 (12:00 <= start < 16:00, upper end 16:00)
    Evening: 16:00 onward (16:00 <= start, upper end 23:59)
    """
    if slot == "morning":
        return 0, 12 * 3600 - 1
    if slot == "afternoon":
        return 12 * 3600, 16 * 3600 - 1
    return 16 * 3600, 24 * 3600 - 1


@dataclass(frozen=True)
class ScenarioSettings:
    """Editable prototype assumptions and rate parameters."""

    depot_id: str = DEFAULT_DEPOT_ID
    depot_name: str = DEFAULT_DEPOT_NAME
    depot_lat: float = DEFAULT_DEPOT_LAT
    depot_lon: float = DEFAULT_DEPOT_LON
    num_riders: int = 4
    rider_capacity_g: int = 15000
    shift_start_s: int = 9 * 3600   # 09:00 local
    shift_end_s: int = 18 * 3600    # 18:00 local
    detour_factor: float = 1.3
    speed_kmh: float = 20.0
    entry_service_min: int = 3
    per_parcel_service_min: int = 2
    travel_rate_per_km: float = 4.0
    labour_rate_per_min: float = 2.0
    retry_cost_rs: float = 60.0
    contact_cost_rs: float = 1.0
    review_threshold: float = 0.40
    solver_seed: int = 42
    solver_max_iterations: int = 350
    payment_model: RiderPaymentModel = "active_route"
    routing_provider: RoutingProvider = "offline_haversine"
    osrm_base_url: str = "https://router.project-osrm.org"
    osrm_profile: str = "driving"
    failure_prevalence_target: float | None = None
    region_id: str = "bengaluru"
    city: str = "Bengaluru"
    timezone: str = "Asia/Kolkata"


@dataclass(frozen=True)
class Order:
    """Validated parcel order record."""

    order_id: str
    date: str
    entrance_id: str
    lat: float
    lon: float
    weight_g: int
    window_start_s: int
    window_end_s: int
    payment: PaymentType
    address_type: AddressType
    address_complete: int
    prior_attempts: int
    prior_failures: int
    preferred_slot: PreferredSlot
    postal_code: str = ""
    building_ref: str = ""
    floor_ref: str = ""
    landmark_ref: str = ""
    confirmed_start_s: int | None = None
    confirmed_end_s: int | None = None

    @property
    def effective_start_s(self) -> int:
        if self.confirmed_start_s is not None:
            return max(self.window_start_s, self.confirmed_start_s)
        return self.window_start_s

    @property
    def effective_end_s(self) -> int:
        if self.confirmed_end_s is not None:
            return min(self.window_end_s, self.confirmed_end_s)
        return self.window_end_s

    @property
    def has_confirmation(self) -> bool:
        return self.confirmed_start_s is not None and self.confirmed_end_s is not None


@dataclass(frozen=True)
class ValidationErrorItem:
    """Structured CSV validation issue with row number, cause, and remedy."""

    row_number: int | None
    column: str
    cause: str
    remedy: str


@dataclass
class TravelMatrix:
    """Shared integer travel matrix (metres and seconds) with provenance metadata."""

    location_ids: list[str]
    coords: dict[str, tuple[float, float]]
    distance_m: list[list[int]]
    duration_s: list[list[int]]
    source: str
    profile: str
    units: str
    generated_date: str
    is_estimated: bool = True
    cache_key: str = ""
    fallback_used: bool = False
    fallback_reason: str = ""
    cache_hit: bool = False

    def __post_init__(self) -> None:
        self._id_to_idx: dict[str, int] = {loc_id: i for i, loc_id in enumerate(self.location_ids)}

    def index_of(self, location_id: str) -> int:
        return self._id_to_idx[location_id]

    def dist(self, frm_id: str, to_id: str) -> int:
        return self.distance_m[self._id_to_idx[frm_id]][self._id_to_idx[to_id]]

    def dur(self, frm_id: str, to_id: str) -> int:
        return self.duration_s[self._id_to_idx[frm_id]][self._id_to_idx[to_id]]


@dataclass(frozen=True)
class VisitGroup:
    """One physical stop (single parcel or compatible shared-entrance group)."""

    visit_id: str
    entrance_id: str
    lat: float
    lon: float
    order_ids: tuple[str, ...]
    total_weight_g: int
    service_duration_s: int
    earliest_start_s: int
    latest_start_s: int
    effective_window_end_s: int
    entry_time_saved_s: int


@dataclass(frozen=True)
class RejectedMergeRecord:
    """Explicit reason why a parcel could not merge into an existing group."""

    order_id: str
    entrance_id: str
    candidate_visit_id: str
    reason_code: str
    detail: str


@dataclass(frozen=True)
class RouteStop:
    """Replayed scheduled visit within a rider route."""

    sequence: int
    visit_id: str
    entrance_id: str
    order_ids: tuple[str, ...]
    lat: float
    lon: float
    arrival_s: int
    wait_s: int
    service_start_s: int
    service_end_s: int
    travel_from_prev_m: int
    travel_from_prev_s: int
    load_after_g: int
    visit_weight_g: int
    earliest_start_s: int
    latest_start_s: int
    effective_window_end_s: int
    entry_time_saved_s: int
    # Optional for older persisted snapshots. Virtual anchors are not closable road nodes.
    incoming_from_loc: str | None = None

    @property
    def eta_slot(self) -> SlotName:
        return slot_for_time(self.service_start_s)


@dataclass
class RiderRoute:
    """Complete feasible or diagnosed route for a single rider."""

    rider_id: str
    stops: list[RouteStop]
    departure_s: int
    return_arrival_s: int
    return_distance_m: int
    return_duration_s: int
    total_distance_m: int
    total_travel_s: int
    total_wait_s: int
    total_service_s: int
    total_paid_s: int
    peak_load_g: int
    is_feasible: bool
    violations: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class UnassignedRecord:
    """Explicitly preserved unassigned parcel with failure/diagnostic reason."""

    order_id: str
    entrance_id: str
    reason_code: str
    detail: str


@dataclass
class ParcelRisk:
    """Risk prediction and coefficient explanation for a parcel at a slot or ETA."""

    order_id: str
    slot: SlotName
    failure_prob: float
    model_version: str
    top_factors: tuple[str, ...]
    slot_probs: dict[str, float] = field(default_factory=dict)


@dataclass
class PlanResult:
    """Complete output of a planning algorithm (A, B, C, or D)."""

    plan_name: Literal["A", "B", "C", "D"]
    label: str
    routes: list[RiderRoute]
    visits: list[VisitGroup]
    unassigned: list[UnassignedRecord]
    is_complete: bool
    is_feasible: bool
    status_note: str
    runtime_ms: float
    parcel_risks: dict[str, ParcelRisk] = field(default_factory=dict)
    solver_status: str = "ok"
    rejected_merges: list[RejectedMergeRecord] = field(default_factory=list)

    @property
    def assigned_order_ids(self) -> list[str]:
        ids: list[str] = []
        for route in self.routes:
            for stop in route.stops:
                ids.extend(stop.order_ids)
        return ids

    @property
    def total_distance_m(self) -> int:
        return sum(r.total_distance_m for r in self.routes)

    @property
    def total_paid_s(self) -> int:
        return sum(r.total_paid_s for r in self.routes)

    @property
    def total_entry_saved_s(self) -> int:
        return sum(v.entry_time_saved_s for v in self.visits)


@dataclass(frozen=True)
class CostBreakdown:
    """Auditable rupee cost breakdown for one plan."""

    plan_name: str
    original_order_count: int
    assigned_order_count: int
    is_complete: bool
    is_feasible: bool
    total_km: float
    total_paid_minutes: float
    expected_failures: float
    contact_count: int
    travel_rs: float
    labour_rs: float
    retry_rs: float
    contact_rs: float
    expected_total_rs: float
    on_time_count: int
    risk_available: bool = True
    payment_model: RiderPaymentModel = "active_route"


@dataclass(frozen=True)
class OrderCostAllocation:
    """Per-order cost ledger entry reconciling to the plan total."""

    order_id: str
    rider_id: str
    visit_id: str
    allocated_travel_rs: float
    allocated_labour_rs: float
    expected_retry_rs: float
    contact_rs: float
    allocated_total_rs: float
    failure_prob: float
    eta_ist: str
    allocation_note: str


@dataclass(frozen=True)
class DeliveryAttemptRecord:
    """Recorded rider handover attempt in SQLite."""

    attempt_id: int
    batch_id: str
    order_id: str
    rider_id: str
    attempt_number: int
    status: Literal["delivered", "failed"]
    failure_reason: str
    recorded_at_ist: str

