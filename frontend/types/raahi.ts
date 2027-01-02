export type PaymentModel = "active_route" | "fixed_shift";
export type RoutingProvider = "offline_haversine" | "osrm" | "local_json";
export type RoutingMode =
  | "offline_estimated"
  | "osrm_cached"
  | "osrm_live"
  | "osrm_fallback_offline"
  | "local_json";

export interface Region {
  id: string;
  city: string;
  timezone: string;
  kind: "synthetic" | "synthetic_inspired" | "amazon_augmented";
  notice?: string;
  currency?: string;
  available?: boolean;
}

export interface ScenarioSettings {
  region_id?: string;
  city?: string;
  timezone?: string;
  depot_id: string;
  depot_name: string;
  depot_lat: number;
  depot_lon: number;
  num_riders: number;
  rider_capacity_g: number;
  shift_start_s: number;
  shift_end_s: number;
  detour_factor: number;
  speed_kmh: number;
  entry_service_min: number;
  per_parcel_service_min: number;
  travel_rate_per_km: number;
  labour_rate_per_min: number;
  retry_cost_rs: number;
  contact_cost_rs: number;
  review_threshold: number;
  solver_seed: number;
  solver_max_iterations: number;
  payment_model: PaymentModel;
  routing_provider: RoutingProvider;
  osrm_base_url: string;
  osrm_profile: string;
  failure_prevalence_target: number | null;
}

export interface HealthResponse {
  status: string;
  active_batch_id: string;
  order_count: number;
  risk_model_available: boolean;
  risk_model_version: string;
  routing_provider: RoutingProvider;
  routing_mode?: RoutingMode;
  cache_hit?: boolean;
  matrix_source: string;
  fallback_used: boolean;
  stale_plans: boolean;
  public_demo?: boolean;
  csv_uploads_allowed?: boolean;
  gps_available?: boolean;
  dataset_kind?: "synthetic" | "custom" | "amazon_augmented" | "synthetic_inspired";
  region?: Region;
  dataset_name?: string;
  source_label?: string;
}

export interface ScenariosResponse {
  active_batch_id: string;
  active_meta: {
    batch_id: string;
    batch_name: string;
    planning_date: string;
    source_label: string;
    created_at_ist: string;
  };
  settings: ScenarioSettings;
  snapshot_settings: ScenarioSettings;
  snapshot_id: string;
  snapshot_version: number;
  stale_plans: boolean;
  contact_count: number;
  batches: Array<{
    batch_id: string;
    batch_name: string;
    planning_date: string;
    source_label: string;
    created_at_ist: string;
    order_count: number;
  }>;
}

export interface AddressReview {
  total_orders: number;
  needs_review: number;
  unverified_pins: number;
  basis: string;
  items: Array<{
    order_id: string;
    entrance_id: string;
    postal_code: string;
    building_ref: string;
    floor_ref: string;
    landmark_ref: string;
    lat: number;
    lon: number;
    confidence: "needs_review" | "unverified_pin";
    completeness_score: number;
    missing_details: string[];
    confidence_score: number;
    deductions: Record<string, number>;
    possible_duplicate_ids: string[];
    reasons: string[];
    nearby_entrance_ids: string[];
    possible_alias_ids: string[];
    possible_typo_ids: string[];
  }>;
}

export interface OrderItem {
  order_id: string;
  date: string;
  entrance_id: string;
  postal_code: string;
  building_ref: string;
  floor_ref: string;
  landmark_ref: string;
  lat: number;
  lon: number;
  weight_g: number;
  window_start_ist: string;
  window_end_ist: string;
  window_start_s: number;
  window_end_s: number;
  effective_start_ist: string;
  effective_end_ist: string;
  payment: "COD" | "prepaid";
  address_type: "home" | "office";
  address_complete: number;
  prior_attempts: number;
  prior_failures: number;
  preferred_slot: string;
  confirmed_start_ist: string | null;
  confirmed_end_ist: string | null;
  has_confirmation: boolean;
  assigned_rider: string | null;
  assigned_visit_id: string | null;
  eta_ist: string | null;
  eta_slot: string | null;
  failure_prob: number | null;
  delivery_status: string;
}

export interface OrdersResponse {
  batch_id: string;
  total: number;
  page: number;
  page_size: number;
  items: OrderItem[];
}

export interface RouteGeometryItem {
  rider_id: string;
  geometry_source: "osrm_road" | "schematic";
  cache_hit?: boolean;
  coordinates: [number, number][];
  stop_count: number;
  parcel_count: number;
  distance_km: number;
  paid_min: number;
  departure_ist: string;
  return_ist: string;
  peak_load_g: number;
  capacity_g: number;
}

export interface RouteGeometryResponse {
  plan_name: string;
  depot: {
    depot_id: string;
    depot_name: string;
    lat: number;
    lon: number;
  };
  routing_provider: RoutingProvider;
  routing_mode?: RoutingMode;
  cache_hit?: boolean;
  matrix_source: string;
  is_estimated: boolean;
  fallback_used: boolean;
  fallback_reason: string;
  attribution: string;
  routes: RouteGeometryItem[];
}

export interface DeliveryAttempt {
  attempt_id: number;
  batch_id: string;
  order_id: string;
  rider_id: string;
  attempt_number: number;
  status: "delivered" | "failed";
  failure_reason: string;
  recorded_at_ist: string;
}

export interface RiderStopParcel {
  order_id: string;
  weight_g: number;
  payment: string;
  address_type: string;
  promised_window_ist: string;
  confirmed_window_ist: string | null;
  failure_prob: number | null;
  delivery_status: "pending" | "delivered" | "failed";
  attempts: DeliveryAttempt[];
}

export interface RiderStop {
  sequence: number;
  visit_id: string;
  entrance_id: string;
  lat: number;
  lon: number;
  arrival_ist: string;
  wait_min: number;
  service_start_ist: string;
  service_end_ist: string;
  eta_slot: string;
  visit_weight_g: number;
  load_after_g: number;
  entry_time_saved_min: number;
  order_ids: string[];
  parcels: RiderStopParcel[];
}

export interface RiderAssignment {
  rider_id: string;
  departure_ist: string;
  return_ist: string;
  distance_km: number;
  driving_min: number;
  return_min: number;
  wait_min: number;
  service_min: number;
  paid_min: number;
  pre_idle_min: number;
  post_idle_min: number;
  peak_load_g: number;
  capacity_g: number;
  is_feasible: boolean;
  violations: string[];
  stops: RiderStop[];
}

export interface RiderAssignmentsResponse {
  batch_id: string;
  snapshot_id: string;
  stale_plans: boolean;
  plan_name: string;
  plan_label: string;
  is_complete: boolean;
  is_feasible: boolean;
  status_note: string;
  unassigned: Array<{
    order_id: string;
    entrance_id: string;
    reason_code: string;
    detail: string;
  }>;
  riders: RiderAssignment[];
}

export interface ConsolidationResponse {
  plan_name: string;
  original_parcel_count: number;
  assigned_parcel_count: number;
  resulting_visits: number;
  shared_visit_count: number;
  total_entry_saved_min: number;
  groups: Array<{
    visit_id: string;
    entrance_id: string;
    rider_id: string;
    scheduled_ist: string;
    parcel_count: number;
    is_shared: boolean;
    order_ids: string[];
    total_weight_g: number;
    capacity_utilization_pct: number;
    service_min: number;
    separate_service_min: number;
    entry_time_saved_min: number;
    shared_window_ist: string;
    latest_start_ist: string;
    parcels: Array<{
      order_id: string;
      weight_g: number;
      payment: string;
      address_type: string;
      promised_window_ist: string;
      confirmed_window_ist: string | null;
    }>;
  }>;
  rejected_merges: Array<{
    order_id: string;
    entrance_id: string;
    candidate_visit_id: string;
    reason_code: string;
    detail: string;
  }>;
}

export interface RiskPredictionsResponse {
  model_available: boolean;
  model_version: string;
  review_threshold: number;
  high_risk_count: number;
  expected_failures: number;
  distribution: Array<{ band: string; count: number }>;
  parcel_scores: Array<{
    order_id: string;
    entrance_id: string;
    rider_id: string;
    eta_ist: string;
    slot: string;
    failure_prob: number;
    high_risk: boolean;
    slot_probs: Record<string, number>;
    top_factors: string[];
    payment: string;
    address_type: string;
    preferred_slot: string;
    promised_window_ist: string;
    confirmed: boolean;
  }>;
  review_queue: Array<{
    order_id: string;
    entrance_id: string;
    rider_id: string;
    visit_id: string;
    current_eta_ist: string;
    current_slot: string;
    current_prob: number;
    suggested_slot: string | null;
    suggested_window_ist: string;
    suggested_prob: number;
    avoidable_retry_rs: number;
    estimated_route_delta_rs: number | null;
    fit_status: string;
    fit_reason: string;
    alternatives?: Array<{
      slot: string;
      window: string;
      probability: number;
      status: string;
      reason: string;
    }>;
    top_factors: string[];
    confirmed: boolean;
  }>;
}

export interface PlanComparisonRow {
  plan_key: string;
  label: string;
  is_complete: boolean;
  is_feasible: boolean;
  assigned_count: number;
  original_count: number;
  on_time_count: number;
  visits: number;
  total_km: number;
  driving_min: number;
  wait_min: number;
  service_min: number;
  total_paid_minutes: number;
  pre_idle_min: number;
  post_idle_min: number;
  expected_failures: number;
  contact_count: number;
  travel_rs: number;
  labour_rs: number;
  retry_rs: number;
  contact_rs: number;
  expected_total_rs: number;
  delta_vs_primary_rs: number | null;
  km_saved_vs_primary: number | null;
  runtime_ms: number;
  status_note: string;
}

export interface SavingsComparisonPayload {
  suppressed: boolean;
  suppression_reason: string;
  estimated_saving_total_rs: number | null;
  estimated_saving_per_order_rs: number | null;
  saving_percent: number | null;
  step_deltas: Array<{
    step: string;
    from_plan: string;
    to_plan: string;
    travel_saving_rs: number;
    labour_saving_rs: number;
    retry_saving_rs: number;
    contact_saving_rs: number;
    total_saving_rs: number;
    km_change: number;
    minutes_change: number;
    expected_failures_change: number;
  }>;
}

export interface PlansCompareResponse {
  batch_id: string;
  snapshot_id: string;
  snapshot_version: number;
  stale_plans: boolean;
  payment_model: PaymentModel;
  risk_available: boolean;
  primary_baseline: string;
  headline_savings_primary: SavingsComparisonPayload;
  headline_savings_vs_a: SavingsComparisonPayload;
  plans: PlanComparisonRow[];
}

export interface CostBreakdownResponse {
  plan_name: string;
  payment_model: PaymentModel;
  breakdown: Record<string, unknown>;
  reconciliation: Record<string, number>;
  ledger: Array<{
    order_id: string;
    rider_id: string;
    visit_id: string;
    allocated_travel_rs: number;
    allocated_labour_rs: number;
    expected_retry_rs: number;
    contact_rs: number;
    allocated_total_rs: number;
    failure_prob: number;
    eta_ist: string;
    allocation_note: string;
  }>;
}

export interface JobStatus {
  job_id: string;
  batch_id: string;
  status: "queued" | "running" | "completed" | "failed";
  progress_pct: number;
  stage: string;
  snapshot_id: string | null;
  version_num: number | null;
  error: string | null;
  created_at_ist: string;
  deduplicated: boolean;
}

export interface SnapshotsResponse {
  batch_id: string;
  active_snapshot_id: string;
  snapshots: Array<{
    snapshot_id: string;
    version_num: number;
    trigger_reason: string;
    contact_count: number;
    created_at_ist: string;
  }>;
}

export interface BenchmarksResponse {
  active_scenario_batch_id: string;
  active_model_version: string;
  active_prevalence_meta: Record<string, number>;
  model_evaluations: Array<{
    split: string;
    date_range: string;
    sample_size: number;
    failure_prevalence: number;
    precision: number | null;
    recall: number | null;
    average_precision: number | null;
    brier_score: number | null;
    baseline_brier_score: number | null;
    brier_improvement_pct: number | null;
    undefined_notes: string[];
    risk_band_table: Array<{
      risk_band: string;
      count: number;
      mean_predicted: number | null;
      observed_rate: number | null;
      baseline_rate: number;
    }>;
  }>;
  bench_30_seed: Array<Record<string, string | number>>;
  scalability: Array<Record<string, string | number>>;
  sensitivity: Array<Record<string, string | number>>;
  prevalence_scenarios: Array<Record<string, string | number>>;
  assumptions_and_limitations: string[];
}

export interface RiderOutcomesResponse {
  batch_id: string;
  actuals: {
    total_orders: number;
    completed_orders: number;
    outstanding_orders: number;
    failed_first_attempts: number;
    retry_attempts_recorded: number;
    permanently_failed: number;
    is_closed_batch: boolean;
    observed_retry_cost_rs: number;
    planned_route_travel_labour_rs: number;
    observed_total_rs: number;
    actual_cost_per_completed_order_rs: number;
    note: string;
  };
  attempts: DeliveryAttempt[];
}

export interface LiveRiderTelemetry {
  rider_id: string;
  available: boolean;
  status: string;
  lat: number;
  lon: number;
  heading_deg: number;
  assigned_orders: string[];
  completed_orders: string[];
  failed_orders: string[];
  pending_orders: string[];
  remaining_capacity_g: number;
  capacity_g: number;
  remaining_distance_km: number;
  incurred_distance_km: number;
  total_distance_km: number;
  next_destination: string;
  next_eta_ist: string;
  expected_return_ist: string;
  operating_cost_rs: number;
  transfer_cost_rs: number;
  completed_segments: [number, number][][];
  remaining_segments: [number, number][][];
  carried_cancelled_orders: string[];
}

export interface LiveStopMarker {
  rider_id: string;
  sequence: number;
  visit_id: string;
  entrance_id: string;
  lat: number;
  lon: number;
  order_ids: string[];
  eta_ist: string;
  service_end_ist: string;
  marker_state: "completed" | "failed" | "cancelled" | "high_risk" | "pending";
  max_risk: number;
  delayed: boolean;
  weight_g: number;
}

export interface ScenarioCostSummary {
  distance_km: number;
  rider_min: number;
  travel_rs: number;
  labour_rs: number;
  expected_failures: number;
  expected_retry_rs: number;
  transfer_cost_rs: number;
  contact_cost_rs: number;
  total_cost_rs: number;
  delayed_deliveries: number;
  unassigned_orders: number;
  assigned_orders: number;
  cost_per_order_rs: number;
}

export interface DecisionExplanation {
  decision_id: string;
  sim_time_ist: string;
  triggering_event: string;
  affected_entity: string;
  previous_assignment: string;
  new_assignment: string;
  previous_eta_ist: string;
  updated_eta_ist: string;
  previous_failure_prob: number;
  updated_failure_prob: number;
  additional_distance_km: number;
  additional_operating_cost_rs: number;
  expected_retry_cost_avoided_rs: number;
  net_expected_benefit_rs: number;
  constraints_considered: string[];
  reassigned_count: number;
  recommended: boolean;
  reason: string;
}

export interface PendingProposal {
  incident_affected?: string[];
  incident_changes?: { order_id: string; before: [string, string]; after: [string, string] | null }[];
  proposal_id: string;
  status: string;
  created_at_ist: string;
  created_at_s?: number;
  created_disruption_count?: number;
  trigger_event: string;
  affected_target: string;
  scenario_a: ScenarioCostSummary;
  scenario_b: ScenarioCostSummary;
  scenario_c: ScenarioCostSummary;
  cost_analysis: {
    disruption_impact_rs: number;
    estimated_loss_avoided_rs: number;
    residual_disruption_cost_rs: number;
    additional_distance_km_vs_a: number;
    additional_rider_min_vs_a: number;
    coverage_differs: boolean;
    savings_suppressed: boolean;
    suppression_reason: string;
  };
  operational_exception: {
    severity: string;
    unassigned_count: number;
    reasons: Array<{ order_id: string; entrance_id: string; reason_code: string; detail: string }>;
    recommended_action: string;
  } | null;
  service_recovery?: ServiceRecoveryMetrics;
  reassigned_orders: string[];
  explanation: DecisionExplanation;
  handover_orders: string[];
}

export interface SimTimelineEvent {
  event_id: string;
  seq_num: number;
  event_type: string;
  sim_time_s: number;
  sim_time_ist: string;
  wall_time_ist: string;
  title: string;
  summary: string;
  details: Record<string, unknown>;
}

export interface SimulationStateResponse {
  current_stops?: { rider_id: string; sequence: number; entrance_id: string; eta: string; order_ids: string[]; from_loc: string | null; incoming_from_loc?: string | null }[];
  planning_manifest_read_only?: boolean;
  snapshot_revision?: string;
  disruption_count?: number;
  order_statuses?: Record<string, string>;
  sim_id: string;
  batch_id: string;
  status: "idle" | "running" | "paused" | "completed";
  speed: 1 | 2 | 5 | 10 | 60;
  sim_time_s: number;
  sim_time_ist: string;
  payment_model: PaymentModel;
  routing_provider: RoutingProvider;
  routing_mode: RoutingMode;
  matrix_source: string;
  fallback_used: boolean;
  depot: { depot_id: string; depot_name: string; lat: number; lon: number };
  metrics: {
    total_orders: number;
    pending_parcels: number;
    completed_deliveries: number;
    failed_deliveries: number;
    cancelled_orders: number;
    unassigned_orders: number;
    stranded_orders: number;
    stranded_retry_exposure_rs: number;
    delayed_deliveries: number;
    active_riders: number;
    total_riders: number;
    incurred_operating_cost_rs: number;
    projected_operating_cost_rs: number;
    transfer_cost_rs: number;
    incurred_retry_rs: number;
    contact_cost_rs: number;
  };
  stranded_order_ids: string[];
  hub_waiting_order_ids?: string[];
  riders: LiveRiderTelemetry[];
  stop_markers: LiveStopMarker[];
  active_disruptions: {
    traffic_multipliers: Array<Record<string, unknown>>;
    road_closures: Array<Record<string, unknown>>;
    broken_riders: string[];
  };
  pending_proposal: PendingProposal | null;
  can_restore_previous: boolean;
  restore_block_reason?: string | null;
  timeline: SimTimelineEvent[];
  customer_requests: Array<{
    request_id: string;
    order_id: string;
    action: string;
    summary: string;
    sim_time_ist: string;
    created_at_ist: string;
    has_proposal: boolean;
  }>;
  demo_mode_step: number;
  attribution: string;
}

export interface CustomerPortalView {
  snapshot_revision?: string;
  dataset_kind: "synthetic" | "custom" | "amazon_augmented" | "synthetic_inspired";
  region?: Region;
  token: string;
  order_id: string;
  customer_alias: string;
  entrance_id: string;
  weight_g: number;
  payment: string;
  delivery_status: string;
  promised_window_ist: string;
  confirmed_window_ist: string | null;
  eta_window_ist: string;
  exact_eta_ist: string;
  availability_confirmed: boolean;
  availability_source?: "original" | "customer_portal" | "dispatcher_verified" | "dispatcher_simulation" | null;
  landmark_note: string;
  security_desk_authorized: boolean;
  feasible_slots: Array<{
    slot: string;
    label: string;
    start_ist: string;
    end_ist: string;
    estimated_success_pct: number;
  }>;
  notifications: Array<{
    id: string;
    channel: string;
    timestamp_ist: string;
    message: string;
  }>;
  simulated_notice: string;
}

export interface DemoModeStatus {
  current_step: number;
  total_steps: number;
  scenario_selection_note: string;
  steps: Array<{
    step: number;
    id: string;
    title: string;
    description: string;
  }>;
}

export interface ServiceRecoveryMetrics {
  original_outstanding_orders: number;
  unassigned_before_recovery: number;
  rescued_orders: number;
  remaining_unassigned_orders: number;
  recovery_pct: number;
  unresolved_future_cost_rs: number;
  immediate_cost_b_rs: number;
  immediate_cost_c_rs: number;
  additional_recovery_expenditure_rs: number;
  additional_cost_per_rescued_parcel_rs: number | null;
  estimated_future_retry_expenditure_b_rs: number;
  estimated_future_retry_expenditure_c_rs: number;
  projected_total_with_future_b_rs: number;
  projected_total_with_future_c_rs: number;
  additional_handover_expenditure_rs: number;
  lower_coverage_plan_suppressed: boolean;
  policy_note: string;
}

export interface DataQualityReport {
  filename: string;
  data_origin: string;
  planning_date: string;
  row_count: number;
  unique_entrances: number;
  avg_parcels_per_entrance: number;
  cod_share_pct: number;
  address_incomplete_pct: number;
  cold_start_pct: number;
  unknown_preferred_slot_pct: number;
  weight_min_g: number;
  weight_max_g: number;
  window_span_ist: string;
  warnings: string[];
}

export interface CsvValidationSummary {
  total_records: number;
  valid_records: number;
  invalid_records: number;
  duplicate_records: number;
  manual_correction_records: number;
}

export interface BusinessRoiCaseMetrics {
  adoption_pct: number;
  realization_factor: number;
  effective_saving_per_order_rs: number;
  daily_savings_rs: number;
  monthly_savings_rs: number;
  annual_gross_savings_rs: number;
  annual_subscription_cost_rs: number;
  implementation_cost_rs: number;
  net_annual_benefit_rs: number;
  first_year_net_benefit_rs: number;
  break_even_subscription_rs: number;
  recurring_break_even_orders_per_day?: number | null;
  first_year_break_even_orders_per_day?: number | null;
  daily_order_volume?: number;
  payback_months: number | null;
  payback_note: string;
  roi_pct: number | null;
  roi_note: string;
  negative_or_zero_warning: boolean;
}

export interface EnvironmentalReport {
  enabled: boolean;
  reason?: string;
  vehicle_category?: string;
  factor_source?: string;
  publication_date?: string;
  unit?: string;
  daily_baseline_km: number;
  daily_optimised_km: number;
  daily_distance_delta_km: number;
  distance_increased: boolean;
  tailpipe_tank_to_wheel?: {
    factor_kg_per_km: number | null;
    daily_baseline_kg: number | null;
    daily_optimised_kg: number | null;
    daily_delta_kg: number | null;
    annual_delta_kg: number | null;
    emissions_increased: boolean;
  };
  total_energy_well_to_wheel?: {
    factor_kg_per_km: number | null;
    daily_baseline_kg: number | null;
    daily_optimised_kg: number | null;
    daily_delta_kg: number | null;
    annual_delta_kg: number | null;
    emissions_increased: boolean;
  };
}

export interface BusinessRoiResponse {
  source_mode: "current_scenario" | "historical_benchmark" | "custom";
  scenario_preset: "conservative" | "central" | "optimistic";
  is_synthetic_projection: boolean;
  disclaimer: string;
  projection_unavailable_reason?: string;
  selected: BusinessRoiCaseMetrics | null;
  scenarios: {
    conservative: BusinessRoiCaseMetrics;
    central: BusinessRoiCaseMetrics;
    optimistic: BusinessRoiCaseMetrics;
  } | null;
  assumptions: Array<{ parameter: string; value: string; origin: string }>;
  environmental: EnvironmentalReport;
}

export type GeoLayerType =
  | "none"
  | "order_density"
  | "predicted_risk"
  | "observed_failures"
  | "consolidation"
  | "reattempts"
  | "cost_density";

export interface GeoAnalyticsNode {
  entrance_id: string;
  sector: string;
  lat: number;
  lon: number;
  rider_ids: string[];
  order_count: number;
  avg_predicted_risk: number;
  predicted_sample_sufficient: boolean;
  observed_attempts: number;
  observed_failed: number;
  observed_failure_rate: number | null;
  observed_sample_sufficient: boolean;
  reattempt_count: number;
  consolidation_saved_min: number;
  total_cost_rs: number;
}

export interface GeoAnalyticsResponse {
  planning_date: string;
  data_origin: string;
  rider_filter: string;
  min_sample_size: number;
  nodes: GeoAnalyticsNode[];
  sectors: Array<{
    sector: string;
    entrances: number;
    orders: number;
    avg_predicted_risk: number;
    observed_attempts: number;
    observed_failed: number;
    observed_failure_rate: number | null;
    observed_sample_sufficient: boolean;
    reattempt_count: number;
    consolidation_saved_min: number;
    total_cost_rs: number;
  }>;
  note: string;
}


export interface CollectionPreview {
  before: CollectionMetrics;
  after: CollectionMetrics;
  comparison_issue: string | null;
  operating_saving_rs: number | null;
  orders: Array<{order_id: string; original_entrance: string; one_way_straight_line_m: number; receiving_start_ist: string; receiving_end_ist: string; proposed_rider: string | null; proposed_ist: string | null}>;
  note: string;
}
export interface CollectionMetrics {
  assigned: number; visits: number; distance_km: number; route_minutes: number;
  operating_cost_rs: number; feasible: boolean;
}
export interface WalkingAlternative {
  feasible: boolean; violations: string[]; driving_m: number; walking_m: number;
  elapsed_min: number; end_ist: string;
  stops: Array<{sequence: number; entrance_id: string; start_ist: string; end_ist: string}>;
}
export interface WalkingPreview {
  direct: WalkingAlternative;
  park_and_walk: WalkingAlternative;
  time_saving_min: number | null;
  carry_weight_g: number;
  note: string;
}


export interface BalanceMetrics {
  max_route_min: number; spread_min: number; operating_cost_rs: number;
  riders: Array<{rider_id:string; route_min:number; parcels:number; peak_load_g:number}>;
}
export interface BalancePreview {
  before: BalanceMetrics; after: BalanceMetrics;
  moves: Array<{order_ids:string[]; from_rider:string; to_rider:string}>;
  note: string;
}
export interface AmazonRiskMetrics {
  n: number; failures: number; prevalence: number; average_precision: number | null;
  roc_auc: number | null; brier: number; log_loss: number; mean_score: number;
  review?: {threshold: number; reviewed: number; review_pct: number; true_positives: number;
    false_positives: number; precision: number | null; recall: number | null; lift: number | null};
}
export interface AmazonRiskEvidence {
  available: boolean;
  batch_id: string;
  region: string;
  reason?: string;
  screening_reason?: string | null;
  evaluation?: {
    dataset: string; model_version: string; selected_model: string; screening_status: string;
    screening_eligible: boolean; source_candidate_count: number; source_failures: number;
    split_counts: Record<string,{start: string; end: string; n: number; failures: number; routes: number}>;
    test: Record<"global_prior" | "city_prior" | "selected_model", AmazonRiskMetrics>;
    by_city: Record<string,{model: AmazonRiskMetrics; city_prior: AmazonRiskMetrics}>;
    threshold: number; notes: string[];
    sensitivity: {excluded_metadata_conflicts: number; holdout_conflicts: number; holdout_with_conflicts: AmazonRiskMetrics};
    without_planned_service_sensitivity?: AmazonRiskMetrics;
    route_cluster_bootstrap_95?: Record<string,number[]>;
    calibration_bands: {band: number; n: number; mean_predicted: number; observed_rate: number}[];
  };
  screening?: {date: string; split: string; unavailable: number; total: number;
    rows: {order_id: string; probability: number; review: boolean}[]} | null;
}
export type AmazonRoutingMethod = "recorded" | "nearest" | "raahi";
export interface AmazonRoutingTotals {
  travel_s: number; geodesic_km: number; planned_elapsed_s: number;
}
export interface AmazonRoutingSummary {
  routes: number; paired_routes: number; paired_stops: number; paired_parcel_entries: number; totals: Record<AmazonRoutingMethod,AmazonRoutingTotals>;
  feasible_routes: Record<AmazonRoutingMethod,number>;
  travel_reduction_vs_recorded_pct: number | null; travel_reduction_vs_nearest_pct: number | null;
  wins_vs_recorded: number; wins_vs_nearest: number;
}
export interface AmazonRoutingEvidence {
  available: boolean; reason?: string;
  evaluation?: {
    dataset: string; cohort: string; route_count: number; stops: number; parcels: number;
    overall: AmazonRoutingSummary; by_city: Record<string,AmazonRoutingSummary>;
    constrained: AmazonRoutingSummary; constrained_unavailable: number; duplicate_parcel_routes: number;
    constrained_pairwise: Record<"recorded"|"nearest",{routes:number; travel_reduction_pct:number|null; elapsed_reduction_pct:number|null; wins:number}>;
    scaling: {stops:number; median_runtime_ms:number; min_runtime_ms:number; max_runtime_ms:number; complete_runs:number; runs:number}[];
    notes: string[]; solver_iterations: number;
  };
}
