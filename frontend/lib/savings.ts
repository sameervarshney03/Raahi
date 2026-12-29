import type { PlansCompareResponse } from "../types/raahi";

export function explainSavings(data: PlansCompareResponse) {
  const base = data.plans.find(p => p.plan_key === data.primary_baseline);
  const plan = data.plans.find(p => p.plan_key === "D");
  const headline = data.headline_savings_primary;
  if (data.stale_plans) return { error: "Recalculate the plans to compare current costs." };
  if (headline.suppressed) return { error: headline.suppression_reason || "Comparison unavailable." };
  if (!base || !plan || !base.original_count || base.original_count !== plan.original_count ||
      [base, plan].some(p => !p.is_complete || !p.is_feasible || p.assigned_count !== p.original_count)) {
    return { error: "Both plans must serve the full batch within route constraints." };
  }
  const components = [
    ["Travel", "travel_rs"], ["Labour", "labour_rs"],
    ["Expected retries", "retry_rs"], ["Customer contact", "contact_rs"],
  ] as const;
  const rows = components.map(([label, key]) => ({
    label, before: base[key], after: plan[key],
    saving: (Math.round(base[key] * 100) - Math.round(plan[key] * 100)) / 100,
  }));
  const total = headline.estimated_saving_total_rs;
  if (total == null || !Number.isFinite(total) ||
      rows.some(r => !Number.isFinite(r.before) || !Number.isFinite(r.after)) ||
      Math.abs(rows.reduce((sum, r) => sum + r.saving, 0) - total) > 0.051) {
    return { error: "The cost components do not reconcile. Recalculate before comparing." };
  }
  return { rows, total, count: base.original_count, distance: base.total_km - plan.total_km,
    failures: base.expected_failures - plan.expected_failures };
}
