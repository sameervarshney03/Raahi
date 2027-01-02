import type {
  BenchmarksResponse,
  CollectionPreview,
  BalancePreview,
  WalkingPreview,
  ConsolidationResponse,
  BusinessRoiResponse,
  CostBreakdownResponse,
  CustomerPortalView,
  DataQualityReport,
  CsvValidationSummary,
  DemoModeStatus,
  GeoAnalyticsResponse,
  HealthResponse,
  JobStatus,
  OrdersResponse,
  PendingProposal,
  PlansCompareResponse,
  RiderAssignmentsResponse,
  RiderAssignment,
  RiderOutcomesResponse,
  RiskPredictionsResponse,
  RouteGeometryResponse,
  ScenarioSettings,
  AddressReview,
  ScenariosResponse,
  SimulationStateResponse,
  SnapshotsResponse,
} from "@/types/raahi";

export const API_BASE = process.env.NEXT_PUBLIC_API_BASE_URL?.trim().replace(/\/+$/, "") ||
  (process.env.NODE_ENV === "production" ? "" : "http://127.0.0.1:8000");

let lastUnavailableSignal = 0;
let memorySessionId: string | undefined;
function getDemoSessionId(): string | undefined {
  if (typeof window === "undefined") return undefined;
  try {
    const saved = window.localStorage.getItem("raahi_demo_session");
    if (saved && /^[0-9a-f]{32}$/.test(saved)) return saved;
  } catch {
    // Browsers can disable local storage; keep the session for this tab instead.
  }
  if (!memorySessionId) memorySessionId = crypto.randomUUID().replace(/-/g, "");
  try { window.localStorage.setItem("raahi_demo_session", memorySessionId); } catch { /* tab memory fallback */ }
  return memorySessionId;
}

function sessionUrl(path: string): string {
  const session = getDemoSessionId();
  return `${API_BASE}${path}${session ? `${path.includes("?") ? "&" : "?"}session_id=${session}` : ""}`;
}

export class ApiError extends Error {
  status: number;
  payload: unknown;

  constructor(message: string, status: number, payload: unknown) {
    super(message);
    this.status = status;
    this.payload = payload;
  }
}

async function fetchJson<T>(path: string, init?: RequestInit): Promise<T> {
  const controller = new AbortController();
  const callerSignal = init?.signal;
  const abortFromCaller = () => controller.abort();
  if (callerSignal?.aborted) abortFromCaller();
  else callerSignal?.addEventListener("abort", abortFromCaller, { once: true });
  const timeout = setTimeout(() => controller.abort(), (path === "/api/v1/health" || path === "/api/v1/auth/session") ? 90_000 : 30_000);
  const sessionId = getDemoSessionId();
  try {
    const res = await fetch(`${API_BASE}${path}`, {
      ...init,
      signal: controller.signal,
      credentials: "include",
      headers: {
        ...(init?.body instanceof FormData ? {} : { "Content-Type": "application/json" }),
        ...(init?.headers || {}),
        ...(sessionId ? { "X-Raahi-Session": sessionId } : {}),
      },
      cache: "no-store",
    });

    if (!res.ok) {
      let payload: unknown = null;
      let msg = `API error (${res.status})`;
      try {
        payload = await res.json();
        if (payload && typeof payload === "object" && "detail" in payload) {
          const detail = (payload as { detail: unknown }).detail;
          if (typeof detail === "string") msg = detail;
          else if (detail && typeof detail === "object" && "detail" in detail) {
            msg = String((detail as { detail: unknown }).detail);
          }
        }
      } catch { /* keep HTTP status message */ }
      if (res.status === 401 && !["/api/v1/auth/session", "/api/v1/auth/login", "/api/v1/auth/logout"].includes(path) && typeof window !== "undefined") {
        window.dispatchEvent(new Event("raahi-private-session-required"));
      }
      throw new ApiError(msg, res.status, payload);
    }
    return await res.json() as T;
  } catch (error) {
    if (error instanceof ApiError || callerSignal?.aborted) throw error;
    if (path !== "/api/v1/health" && typeof window !== "undefined" && Date.now() - lastUnavailableSignal > 60_000) {
      lastUnavailableSignal = Date.now();
      window.dispatchEvent(new Event("raahi-api-unavailable"));
    }
    throw new ApiError(
      error instanceof DOMException && error.name === "AbortError"
        ? "The API timed out while waking or processing this request. Please retry."
        : error instanceof SyntaxError
        ? "The API returned an invalid response. Please retry."
        : "The API is temporarily unavailable. Please retry.",
      0,
      null
    );
  } finally {
    clearTimeout(timeout);
    callerSignal?.removeEventListener("abort", abortFromCaller);
  }
}

export type PrivateSession = { enabled: boolean; role: "dispatcher" | "rider" | null; rider_id: string | null };
export type PrivateManifest = { batch_id: string; snapshot_id: string; rider_id: string; riders: RiderAssignment[] };

export const api = {
  incidents: (signal?: AbortSignal) => fetchJson<import("./incidents").Incident[]>("/api/v1/incidents", { signal }),
  reportIncident: (report: import("./incidents").Report) =>
    fetchJson<import("./incidents").Incident>("/api/v1/incidents", {
      method: "POST", body: JSON.stringify(report),
    }),
  incidentAction: (id: string, action: import("./incidents").IncidentAction, decision = {}) =>
    fetchJson<import("./incidents").IncidentResult>(`/api/v1/incidents/${encodeURIComponent(id)}/${action}`, {
      method: "POST", body: JSON.stringify(decision),
    }),
  regions: () => fetchJson<{regions: import("@/types/raahi").Region[]}>("/api/v1/regions"),
  loadRegion: (id: string) => fetchJson<{batch_id: string; order_count: number; region: import("@/types/raahi").Region}>(
    "/api/v1/regions/" + encodeURIComponent(id) + "/load", {method: "POST"}),
  privateSession: () => fetchJson<PrivateSession>("/api/v1/auth/session"),
  privateSignIn: (token: string) => fetchJson<PrivateSession>("/api/v1/auth/login", {
    method: "POST", body: JSON.stringify({ token }),
  }),
  privateSignOut: () => fetchJson<PrivateSession>("/api/v1/auth/logout", { method: "POST" }),
  privateManifest: () => fetchJson<PrivateManifest>("/api/v1/auth/rider/manifest"),
  privateOutcome: (payload: {batch_id: string; snapshot_id: string; order_id: string; status: "delivered" | "failed"; failure_reason: string}) =>
    fetchJson<{message: string}>("/api/v1/auth/rider/outcome", { method: "POST", body: JSON.stringify(payload) }),
  collectionPreview: (payload: Record<string, unknown>) => fetchJson<CollectionPreview>("/api/v1/alternatives/collection", {method: "POST", body: JSON.stringify(payload)}),
  balancePreview: (payload: Record<string, unknown>) => fetchJson<BalancePreview>("/api/v1/alternatives/balance", {method: "POST", body: JSON.stringify(payload)}),
  walkingPreview: (payload: Record<string, unknown>) => fetchJson<WalkingPreview>("/api/v1/alternatives/walking", {method: "POST", body: JSON.stringify(payload)}),
  health: () => fetchJson<HealthResponse>("/api/v1/health"),
  scenarios: () => fetchJson<ScenariosResponse>("/api/v1/scenarios"),
  loadDemo: (fixture: "demo60" | "three_parcel" | "stress" = "demo60", seed = 42, orderCount?: number) =>
    fetchJson<{ batch_id: string; order_count: number }>("/api/v1/demo/load", {
      method: "POST",
      body: JSON.stringify({ fixture, seed, order_count: orderCount }),
    }),
  resetDemo: () => fetchJson<{ batch_id: string; order_count?: number }>("/api/v1/demo/reset", { method: "POST" }),
  uploadOrdersCsv: (file: File) => {
    const fd = new FormData();
    fd.append("file", file);
    return fetchJson<{
      batch_id: string;
      order_count: number;
      snapshot_id: string;
      version_num: number;
      data_quality_report?: DataQualityReport;
      validation_summary: CsvValidationSummary;
      address_review: AddressReview;
    }>("/api/v1/orders/upload", { method: "POST", body: fd });
  },
  reviewOrderAddresses: (file: File) => {
    const fd = new FormData();
    fd.append("file", file);
    return fetchJson<AddressReview>("/api/v1/orders/address-review", { method: "POST", body: fd });
  },
  activeAddressReview: () => fetchJson<AddressReview & { batch_id: string }>("/api/v1/orders/address-review"),
  validateRidersCsv: (file: File) => {
    const fd = new FormData();
    fd.append("file", file);
    return fetchJson<{ detail: string; validation_summary: CsvValidationSummary }>(
      "/api/v1/riders/validate", { method: "POST", body: fd }
    );
  },
  orders: (params: {
    search?: string;
    payment?: string;
    address_type?: string;
    high_risk_only?: boolean;
    page?: number;
    page_size?: number;
    plan?: string;
  }) => {
    const qs = new URLSearchParams();
    if (params.search) qs.set("search", params.search);
    if (params.payment && params.payment !== "all") qs.set("payment", params.payment);
    if (params.address_type && params.address_type !== "all") qs.set("address_type", params.address_type);
    if (params.high_risk_only) qs.set("high_risk_only", "true");
    qs.set("page", String(params.page ?? 1));
    qs.set("page_size", String(params.page_size ?? 25));
    qs.set("plan", params.plan ?? "D");
    return fetchJson<OrdersResponse>(`/api/v1/orders?${qs.toString()}`);
  },
  updateSettings: (
    batchId: string,
    patch: Partial<ScenarioSettings> & { clear_failure_prevalence_target?: boolean }
  ) =>
    fetchJson<{ batch_id: string; settings: ScenarioSettings; stale_plans: boolean }>(
      `/api/v1/scenarios/${encodeURIComponent(batchId)}/settings`,
      { method: "PATCH", body: JSON.stringify(patch) }
    ),
  optimise: (sync = false, allow_parcel_split = true) =>
    fetchJson<JobStatus>("/api/v1/optimise", {
      method: "POST",
      body: JSON.stringify({ sync, allow_parcel_split }),
    }),
  jobStatus: (jobId: string) => fetchJson<JobStatus>(`/api/v1/jobs/${encodeURIComponent(jobId)}`),
  replan: (allow_parcel_split = true) =>
    fetchJson<JobStatus>(`/api/v1/replan?allow_parcel_split=${allow_parcel_split}`, { method: "POST" }),
  routeGeometry: (plan = "D") => fetchJson<RouteGeometryResponse>(`/api/v1/routes/geometry?plan=${plan}`),
  riderAssignments: (plan = "D", riderId = "all") =>
    fetchJson<RiderAssignmentsResponse>(
      `/api/v1/riders/assignments?plan=${plan}&rider_id=${encodeURIComponent(riderId)}`
    ),
  consolidation: (plan = "D") => fetchJson<ConsolidationResponse>(`/api/v1/consolidation?plan=${plan}`),
  amazonEvidence: () => fetchJson<import("@/types/raahi").AmazonRiskEvidence>("/api/v1/risk/amazon-evidence"),
  riskPredictions: (plan = "D") => fetchJson<RiskPredictionsResponse>(`/api/v1/risk/predictions?plan=${plan}`),
  confirmAvailability: (order_id: string, confirmed_start_ist: string, confirmed_end_ist: string) =>
    fetchJson<{
      order_id: string;
      confirmed_start_ist: string;
      confirmed_end_ist: string;
      contact_count: number;
      snapshot_id: string;
      version_num: number;
    }>("/api/v1/confirmations", {
      method: "POST",
      body: JSON.stringify({ order_id, confirmed_start_ist, confirmed_end_ist }),
    }),
  comparePlans: (baseline = "S1") =>
    fetchJson<PlansCompareResponse>(`/api/v1/plans/compare?baseline=${encodeURIComponent(baseline)}`),
  costBreakdown: (plan = "D") => fetchJson<CostBreakdownResponse>(`/api/v1/costs/breakdown?plan=${plan}`),
  riderOutcomes: () => fetchJson<RiderOutcomesResponse>("/api/v1/rider/outcomes"),
  recordRiderOutcome: (payload: {
    batch_id: string;
    snapshot_id: string;
    expected_attempts: number;
    order_id: string;
    rider_id: string;
    status: "delivered" | "failed";
    failure_reason: string;
  }) =>
    fetchJson<{ message: string } & RiderOutcomesResponse>("/api/v1/rider/outcomes", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  snapshots: () => fetchJson<SnapshotsResponse>("/api/v1/snapshots"),
  restoreSnapshot: (snapshotId: string) =>
    fetchJson<{ restored_version: number; new_snapshot_id: string; new_version_num: number }>(
      `/api/v1/snapshots/${encodeURIComponent(snapshotId)}/restore`,
      { method: "POST" }
    ),
  amazonRouting: () => fetchJson<import("@/types/raahi").AmazonRoutingEvidence>("/api/v1/benchmarks/amazon-routing"),
  benchmarks: () => fetchJson<BenchmarksResponse>("/api/v1/benchmarks"),
  templateUrl: () => sessionUrl("/api/v1/orders/template"),
  sampleCsvUrl: () => sessionUrl("/api/v1/orders/sample"),
  exportUrl: (kind: "manifest" | "ledger" | "exceptions" | "orders", plan = "D") =>
    sessionUrl(`/api/v1/exports/${kind}?plan=${encodeURIComponent(plan)}`),
  simStreamUrl: (intervalMs = 700) => {
    const session = getDemoSessionId();
    return `${API_BASE}/api/v1/sim/stream?interval_ms=${intervalMs}${session ? `&session_id=${session}` : ""}`;
  },
  simState: (signal?: AbortSignal) => fetchJson<SimulationStateResponse>("/api/v1/sim/state", { signal }),
  simControl: (payload: {
    action: "start" | "pause" | "resume" | "reset" | "next_event" | "set_speed" | "tick";
    speed?: 1 | 2 | 5 | 10 | 60;
    tick_seconds?: number;
  }) =>
    fetchJson<SimulationStateResponse>("/api/v1/sim/control", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  triggerDisruption: (payload: {
    event_type:
      | "customer_unavailable"
      | "traffic_congestion"
      | "rider_breakdown"
      | "road_closure"
      | "urgent_order"
      | "order_cancellation"
      | "failed_delivery";
    params: Record<string, unknown>;
    idempotency_key?: string;
  }) =>
    fetchJson<{
      accepted: boolean;
      deduplicated: boolean;
      message: string;
      proposal: PendingProposal | null;
      simulation: SimulationStateResponse;
    }>("/api/v1/disruptions/trigger", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  acceptProposal: (proposalId: string) =>
    fetchJson<{ status: string; proposal_id: string; simulation: SimulationStateResponse }>(
      `/api/v1/disruptions/proposal/${encodeURIComponent(proposalId)}/accept`,
      { method: "POST" }
    ),
  rejectProposal: (proposalId: string) =>
    fetchJson<{ status: string; proposal_id: string; simulation: SimulationStateResponse }>(
      `/api/v1/disruptions/proposal/${encodeURIComponent(proposalId)}/reject`,
      { method: "POST" }
    ),
  restoreDisruptionPlan: () =>
    fetchJson<{ status: string; restored_tag: string; simulation: SimulationStateResponse }>(
      "/api/v1/disruptions/restore",
      { method: "POST" }
    ),
  customerTokens: () =>
    fetchJson<{
      batch_id: string;
      tokens: Array<{ order_id: string; entrance_id: string; token: string; status: string }>;
    }>("/api/v1/customer/tokens"),
  customerTrack: (token: string, signal?: AbortSignal) =>
    fetchJson<CustomerPortalView>(`/api/v1/customer/track/${encodeURIComponent(token)}`, { signal }),
  customerAction: (
    token: string,
    payload: {
      action: "confirm_availability" | "request_slot" | "add_landmark" | "authorize_security_desk";
      start_ist?: string;
      end_ist?: string;
      landmark?: string;
      authorized?: boolean;
    }
  ) =>
    fetchJson<{
      message: string;
      customer_view: CustomerPortalView;
      proposal: PendingProposal | null;
    }>(`/api/v1/customer/track/${encodeURIComponent(token)}/action`, {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  demoModeState: () => fetchJson<DemoModeStatus>("/api/v1/demo-mode/state"),
  demoModeStep: (step: number) =>
    fetchJson<{
      step_executed: number;
      note: string;
      demo_mode: DemoModeStatus;
      simulation: SimulationStateResponse;
    }>("/api/v1/demo-mode/step", {
      method: "POST",
      body: JSON.stringify({ step }),
    }),
  demoModeReset: () =>
    fetchJson<{ demo_mode: DemoModeStatus; simulation: SimulationStateResponse }>(
      "/api/v1/demo-mode/reset",
      { method: "POST" }
    ),
  recalculateProposalRecovery: (proposalId: string, unresolvedCostRs: number) =>
    fetchJson<{ proposal: PendingProposal; simulation: SimulationStateResponse }>(
      `/api/v1/disruptions/proposal/${encodeURIComponent(proposalId)}/recalculate?unresolved_cost_rs=${encodeURIComponent(String(unresolvedCostRs))}`,
      { method: "POST" }
    ),
  businessRoiDefault: () => fetchJson<BusinessRoiResponse>("/api/v1/business/roi"),
  computeBusinessRoi: (payload: Record<string, unknown>) =>
    fetchJson<BusinessRoiResponse>("/api/v1/business/roi", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  geoAnalytics: (plan = "D", riderId = "all", minSampleSize = 3) =>
    fetchJson<GeoAnalyticsResponse>(
      `/api/v1/analytics/geo?plan=${encodeURIComponent(plan)}&rider_id=${encodeURIComponent(riderId)}&min_sample_size=${minSampleSize}`
    ),
  realTemplateUrl: (
    kind: "orders" | "historical_attempts" | "riders" | "delivery_outcomes"
  ) => sessionUrl(`/api/v1/templates/${kind}`),
};
