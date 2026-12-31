import type { AmazonRiskEvidence, AmazonRoutingEvidence, AmazonRoutingSummary } from "@/types/raahi";

export type ResearchAssumptions = { distanceMultiplier: number; kmPerLitre: number; kgCo2PerLitre: number; usdPerHour: number };
export const DEFAULT_ASSUMPTIONS: ResearchAssumptions = { distanceMultiplier: 1.3, kmPerLitre: 8, kgCo2PerLitre: 2.3, usdPerHour: 20 };
export const ASSUMPTION_LIMITS = {
  distanceMultiplier: {min: 1, max: 5},
  kmPerLitre: {min: 1, max: 100},
  kgCo2PerLitre: {min: 0, max: 10},
  usdPerHour: {min: 0, max: 500},
} as const;

/** Cohort filters are independent of the active planning batch. Missing cities
 * never fall back to all-city data, including a city missing Phase 5 routes. */
export function selectResearchCohort(city: string, risk?: AmazonRiskEvidence["evaluation"], routing?: AmazonRoutingEvidence["evaluation"]) {
  return {
    risk: city === "" ? risk?.test?.selected_model : risk?.by_city?.[city]?.model,
    cityPrior: city === "" ? risk?.test?.city_prior : risk?.by_city?.[city]?.city_prior,
    globalPrior: city === "" ? risk?.test?.global_prior : undefined,
    routing: city === "" ? routing?.overall : routing?.by_city[city],
  };
}

export function validResearchAssumptions(a: ResearchAssumptions) {
  return Object.entries(ASSUMPTION_LIMITS).every(([key, limit]) => {
    const v = a[key as keyof ResearchAssumptions];
    return Number.isFinite(v) && v >= limit.min && v <= limit.max;
  });
}

export function compareHistoricalCost(summary: AmazonRoutingSummary | undefined, a: ResearchAssumptions) {
  if (!summary?.paired_routes || !validResearchAssumptions(a)) return null;
  const recorded = summary.totals.recorded, optimized = summary.totals.raahi;
  const hours = (recorded.travel_s - optimized.travel_s) / 3600;
  const km = (recorded.geodesic_km - optimized.geodesic_km) * a.distanceMultiplier;
  const litres = km / a.kmPerLitre;
  return { hours, km, litres, kgCo2: litres * a.kgCo2PerLitre, usdTimeValue: hours * a.usdPerHour };
}

/** Explicit allowlist keeps raw orders, tracking tokens, coordinates and
 * package-level screening out of downloadable aggregate reports. */
export function aggregateResearchReport(city: string, risk: AmazonRiskEvidence["evaluation"], routing: AmazonRoutingEvidence["evaluation"], assumptions: ResearchAssumptions) {
  const cohort = selectResearchCohort(city, risk, routing);
  const metrics = (m: typeof cohort.risk) => m ? {
    n: m.n, failures: m.failures, prevalence: m.prevalence, average_precision: m.average_precision,
    roc_auc: m.roc_auc, brier: m.brier, review: m.review ? { threshold: m.review.threshold, reviewed: m.review.reviewed,
      true_positives: m.review.true_positives, false_positives: m.review.false_positives, precision: m.review.precision, recall: m.review.recall, lift: m.review.lift } : null
  } : null;
  const s = cohort.routing;
  return {
    schema_version: 1, historical_cohort: city || "All available cities (separate study cohorts)",
    risk: { dataset: risk?.dataset ?? null, model: risk?.selected_model ?? null, split: "untouched time-based test",
      selected_model: metrics(cohort.risk), city_prior: metrics(cohort.cityPrior), global_prior: metrics(cohort.globalPrior) },
    routing: { dataset: routing?.dataset ?? null, scope: "matched travel-time estimates, travel-only, station return",
      routes: s?.routes ?? null, matched_routes: s?.paired_routes ?? null, matched_stops: s?.paired_stops ?? null,
      methods: s?.paired_routes ? Object.fromEntries((["recorded","nearest","raahi"] as const).map(k => [k, {estimated_travel_s:s.totals[k].travel_s, geodesic_km:s.totals[k].geodesic_km}])) : null,
      reduction_vs_recorded_pct: s?.paired_routes ? s.travel_reduction_vs_recorded_pct : null,
      reduction_vs_nearest_pct: s?.paired_routes ? s.travel_reduction_vs_nearest_pct : null },
    assumptions, illustrative_difference: compareHistoricalCost(s, assumptions),
    caveats: ["Historical research cohorts are separate from the active simulated batch.",
      "Travel estimates and geodesic distances are not measured road journeys.",
      "Time value, fuel and CO2 differences are illustrative assumptions, not actual Amazon savings.",
      "Risk screening is retrospective and cannot establish prevented failures or Indian generalization.",
      "Source: Amazon Last Mile Routing Research Challenge 2021; CC BY-NC 4.0."],
  };
}
