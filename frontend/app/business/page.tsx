"use client";

import React, { useState } from "react";
import { TrendingUp, Leaf, AlertTriangle, Calculator, Info } from "lucide-react";
import { useBusinessRoi, useScenarios, useHealth } from "@/hooks/useRaahi";
import { AmazonRoutingPanel } from "@/components/AmazonRoutingPanel";
import { api, ApiError } from "@/lib/api";
import { formatInr } from "@/lib/utils";
import type { BusinessRoiResponse, PaymentModel } from "@/types/raahi";
import {
  Badge,
  Button,
  Card,
  CardContent,
  CardHeader,
  CardTitle,
  KpiCard,
} from "@/components/ui/primitives";

export default function BusinessImpactPage() {
  const {data: health} = useHealth();
  return <BusinessForBatch key={health?.active_batch_id ?? "loading"} />;
}

function BusinessForBatch() {
  const { data: initialData, isLoading } = useBusinessRoi();
  const { data: scenarioData } = useScenarios();
  const [roi, setRoi] = useState<BusinessRoiResponse | null>(null);
  const [busy, setBusy] = useState(false);
  const [errMsg, setErrMsg] = useState("");

  // Form Controls
  const [sourceMode, setSourceMode] = useState<"current_scenario" | "historical_benchmark" | "custom">("current_scenario");
  const [scenarioPreset, setScenarioPreset] = useState<"conservative" | "central" | "optimistic">("central");
  const [dailyVolume, setDailyVolume] = useState("500");
  const [daysPerMonth, setDaysPerMonth] = useState("26");
  const [monthsPerYear, setMonthsPerYear] = useState("12");
  const [paymentModel, setPaymentModel] = useState<PaymentModel>("active_route");
  const [monthlySubRs, setMonthlySubRs] = useState("15000");
  const [implCostRs, setImplCostRs] = useState("50000");
  const [adoptionPct, setAdoptionPct] = useState("");
  const [customCostRs, setCustomCostRs] = useState("");
  const [customSavingRs, setCustomSavingRs] = useState("");
  const [customFailPct, setCustomFailPct] = useState("");
  const [retryCostRs, setRetryCostRs] = useState("60");

  // Optional Environmental Impact (Never invented — requires explicit verified inputs)
  const [envEnabled, setEnvEnabled] = useState(false);
  const [vehicleCategory, setVehicleCategory] = useState("");
  const [factorSource, setFactorSource] = useState("");
  const [publicationDate, setPublicationDate] = useState("");
  const [factorUnit, setFactorUnit] = useState("kg CO2e / km");
  const [tailpipeFactor, setTailpipeFactor] = useState("");
  const [wtwFactor, setWtwFactor] = useState("");

  const active = roi ?? initialData;
  const currentSource = sourceMode === "current_scenario";
  const customSource = sourceMode === "custom";
  const scenarioSettings = scenarioData?.settings;

  const handleCalculate = async (e: React.FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setErrMsg("");
    try {
      const payload: Record<string, unknown> = {
        source_mode: sourceMode,
        scenario_preset: scenarioPreset,
        daily_order_volume: Number(dailyVolume) || 1,
        operating_days_per_month: Number(daysPerMonth) || 26,
        operating_months_per_year: Number(monthsPerYear) || 12,
        payment_model: currentSource ? scenarioSettings?.payment_model ?? "active_route" : paymentModel,
        monthly_subscription_rs: Number(monthlySubRs) || 0,
        implementation_cost_rs: Number(implCostRs) || 0,
        retry_cost_rs: customSource && retryCostRs.trim() ? Number(retryCostRs) : null,
        adoption_pct: adoptionPct.trim() ? Number(adoptionPct) : null,
        current_cost_per_delivery_rs: customSource && customCostRs.trim() ? Number(customCostRs) : null,
        custom_saving_per_order_rs: customSource && customSavingRs.trim() ? Number(customSavingRs) : null,
        current_failure_rate_pct: customSource && customFailPct.trim() ? Number(customFailPct) : null,
        env_enabled: envEnabled,
        vehicle_category: vehicleCategory,
        factor_source: factorSource,
        publication_date: publicationDate,
        factor_unit: factorUnit,
        tailpipe_factor_kg_per_km: tailpipeFactor.trim() ? Number(tailpipeFactor) : null,
        total_energy_wtw_factor_kg_per_km: wtwFactor.trim() ? Number(wtwFactor) : null,
      };
      const res = await api.computeBusinessRoi(payload);
      setRoi(res);
    } catch (err) {
      setErrMsg(err instanceof ApiError ? err.message : "Failed to compute business ROI.");
    } finally {
      setBusy(false);
    }
  };

  if (isLoading && !active) {
    return <div className="p-6 text-sm text-slate-600">Loading business ROI projection...</div>;
  }

  const sel = active?.selected;
  const env = active?.environmental;

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <div className="flex flex-wrap items-center gap-2">
            <h1 className="text-xl font-semibold text-slate-900">Business Impact &amp; ROI Calculator</h1>
            <Badge variant={active?.is_synthetic_projection ? "amber" : "teal"}>
              {active?.is_synthetic_projection ? "Synthetic estimate" : "Custom estimate"}
            </Badge>
          </div>
          <p className="text-xs text-slate-500 mt-0.5">
            Estimate delivery savings, subscription costs and the time needed to recover setup costs.
          </p>
        </div>
      </div>

      <details className="rounded-md border border-teal-200 bg-white p-3">
        <summary className="cursor-pointer font-medium text-sm">Historical Amazon routing evidence and assumptions calculator</summary>
        <p className="text-xs text-slate-500 my-2">Separate historical comparison; not an input to the simulated ROI figures below and not actual Amazon savings.</p>
        <AmazonRoutingPanel />
      </details>
      {active?.disclaimer && (
        <div className="rounded-md border border-amber-200 bg-amber-50/70 px-4 py-2 text-xs text-amber-900 flex items-center gap-2">
          <Info className="h-4 w-4 shrink-0" />
          <span>{active.disclaimer}</span>
        </div>
      )}

      {errMsg && (
        <div className="rounded-md border border-red-200 bg-red-50 px-4 py-2 text-xs text-red-900 flex items-center gap-2">
          <AlertTriangle className="h-4 w-4 shrink-0" />
          <span>{errMsg}</span>
        </div>
      )}

      {active?.projection_unavailable_reason && (
        <div className="rounded-md border border-amber-200 bg-amber-50 px-4 py-3 text-sm text-amber-950">
          <strong>Current projection unavailable.</strong> {active.projection_unavailable_reason} Use the historical synthetic benchmark or enter an explicit custom saving instead.
        </div>
      )}

      {/* Headline KPI Cards */}
      {sel && <div className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-6 gap-3">
        <KpiCard
          label="Est. Daily Savings"
          value={formatInr(sel?.daily_savings_rs)}
          sub={`${formatInr(sel?.effective_saving_per_order_rs)}/order effective`}
          tone={sel?.negative_or_zero_warning ? "red" : "teal"}
        />
        <KpiCard
          label="Est. Monthly Savings"
          value={formatInr(sel?.monthly_savings_rs)}
          sub={`Break-even sub: ${formatInr(sel?.break_even_subscription_rs)}/mo`}
          tone={sel?.negative_or_zero_warning ? "amber" : "teal"}
        />
        <KpiCard
          label="Est. Annual Gross"
          value={formatInr(sel?.annual_gross_savings_rs)}
          sub={`Sub: ${formatInr(sel?.annual_subscription_cost_rs)}/yr`}
          tone="default"
        />
        <KpiCard
          label="Net Annual Benefit"
          value={formatInr(sel?.net_annual_benefit_rs)}
          sub={`Yr-1 net: ${formatInr(sel?.first_year_net_benefit_rs)}`}
          tone={(sel?.net_annual_benefit_rs ?? 0) > 0 ? "teal" : "red"}
        />
        <KpiCard
          label="Payback Period"
          value={sel?.payback_months === null || sel?.payback_months === undefined ? "Unachievable" : `${sel.payback_months} mo`}
          sub={sel?.payback_note}
          tone={sel?.payback_months === null ? "red" : "default"}
        />
        <KpiCard
          label="Year-1 ROI"
          value={sel?.roi_pct === null || sel?.roi_pct === undefined ? "N/A" : `${sel.roi_pct}%`}
          sub={sel?.roi_note}
          tone={(sel?.roi_pct ?? 0) > 0 ? "teal" : "amber"}
        />
      </div>}

      {sel?.daily_order_volume !== undefined && (
        <Card>
          <CardHeader><CardTitle>Break-even delivery volume</CardTitle></CardHeader>
          <CardContent>
            <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
              <KpiCard label="Modeled orders / day" value={sel.daily_order_volume.toLocaleString("en-IN")} />
              <KpiCard label="Recurring break-even" value={sel.recurring_break_even_orders_per_day == null ? "Not achievable" : sel.recurring_break_even_orders_per_day.toLocaleString("en-IN") + " orders/day"} sub="Covers subscription" />
              <KpiCard label="Year-1 break-even" value={sel.first_year_break_even_orders_per_day == null ? "Not achievable" : sel.first_year_break_even_orders_per_day.toLocaleString("en-IN") + " orders/day"} sub="Covers subscription + setup" />
            </div>
            <p className="mt-3 text-xs text-slate-500">Calculated using the selected adoption rate, saving per order and operating calendar. These are modeled thresholds, not observed business results.</p>
          </CardContent>
        </Card>
      )}

      {/* Config Form + Scenario Comparison & Source Ledger */}
      <div className="grid grid-cols-1 xl:grid-cols-12 gap-4">
        <Card className="xl:col-span-5">
          <CardHeader>
            <CardTitle className="flex items-center gap-2">
              <Calculator className="h-4 w-4 text-teal-700" /> Business assumptions
            </CardTitle>
          </CardHeader>
          <CardContent>
            <form onSubmit={handleCalculate} className="space-y-3 text-xs">
              <div className="grid grid-cols-2 gap-2.5">
                <div>
                  <label className="block font-medium text-slate-700 mb-1">Assumption Source</label>
                  <select
                    aria-label="Assumption source"
                    value={sourceMode}
                    onChange={(e) => setSourceMode(e.target.value as typeof sourceMode)}
                    className="w-full h-9 rounded-md border border-slate-300 bg-white px-2"
                  >
                    <option value="current_scenario">Current delivery plan</option>
                    <option value="historical_benchmark">30-Seed Historical Benchmark</option>
                    <option value="custom">Custom Assumptions</option>
                  </select>
                </div>
                <div>
                  <label className="block font-medium text-slate-700 mb-1">Savings scenario</label>
                  <select
                    aria-label="Sensitivity preset"
                    value={scenarioPreset}
                    onChange={(e) => setScenarioPreset(e.target.value as typeof scenarioPreset)}
                    className="w-full h-9 rounded-md border border-slate-300 bg-white px-2"
                  >
                    <option value="conservative">Conservative (lower savings)</option>
                    <option value="central">Central (expected estimate)</option>
                    <option value="optimistic">Optimistic (higher savings)</option>
                  </select>
                </div>
              </div>

              <div className="grid grid-cols-3 gap-2">
                <div>
                  <label className="block font-medium text-slate-700 mb-1">Daily Orders</label>
                  <input
                    aria-label="Daily orders"
                    type="number"
                    min="1"
                    value={dailyVolume}
                    onChange={(e) => setDailyVolume(e.target.value)}
                    className="w-full h-8 rounded-md border border-slate-300 px-2"
                  />
                </div>
                <div>
                  <label className="block font-medium text-slate-700 mb-1">Days / Month</label>
                  <input
                    type="number"
                    min="1"
                    max="31"
                    value={daysPerMonth}
                    onChange={(e) => setDaysPerMonth(e.target.value)}
                    className="w-full h-8 rounded-md border border-slate-300 px-2"
                  />
                </div>
                <div>
                  <label className="block font-medium text-slate-700 mb-1">Months / Year</label>
                  <input
                    type="number"
                    min="1"
                    max="12"
                    value={monthsPerYear}
                    onChange={(e) => setMonthsPerYear(e.target.value)}
                    className="w-full h-8 rounded-md border border-slate-300 px-2"
                  />
                </div>
              </div>

              <p className="text-xs text-slate-600">Daily savings scale the estimated saving per order to the chosen volume. This does not optimise that many orders.</p>
              {currentSource && <div className="rounded-md bg-slate-50 p-3 text-slate-700">
                <strong>Rates inherited from Cost Simulator</strong>
                {scenarioSettings ? <>
                  <p>Travel: {formatInr(scenarioSettings.travel_rate_per_km)}/km | Labour: {formatInr(scenarioSettings.labour_rate_per_min)}/min</p>
                  <p>Retry: {formatInr(scenarioSettings.retry_cost_rs)}/failure | Contact: {formatInr(scenarioSettings.contact_cost_rs)}</p>
                  <p>Payment: {scenarioSettings.payment_model === "fixed_shift" ? "Fixed shift" : "Active route"}</p>
                </> : <p>Loading active delivery rates...</p>}
                <a href="/simulator" className="underline text-teal-700">Change delivery rates</a>
              </div>}
              <div className="grid grid-cols-2 gap-2.5">
                {!currentSource && <>
                <div>
                  <label className="block font-medium text-slate-700 mb-1">Rider Payment Model</label>
                  <select
                    aria-label="ROI payment model"
                    value={paymentModel}
                    onChange={(e) => setPaymentModel(e.target.value as PaymentModel)}
                    className="w-full h-8 rounded-md border border-slate-300 bg-white px-2"
                  >
                    <option value="active_route">Active-Route Billing</option>
                    <option value="fixed_shift">Fixed-Shift Payroll</option>
                  </select>
                </div>
                {customSource && (
                <div>
                  <label className="block font-medium text-slate-700 mb-1">Retry Cost (₹/fail)</label>
                  <input
                    type="number"
                    min="0"
                    step="1"
                    value={retryCostRs}
                    onChange={(e) => setRetryCostRs(e.target.value)}
                    className="w-full h-8 rounded-md border border-slate-300 px-2"
                  />
                </div>
                )}
                </>}
                <div>
                  <label className="block font-medium text-slate-700 mb-1">Monthly Subscription (₹)</label>
                  <input
                    aria-label="Monthly subscription"
                    type="number"
                    min="0"
                    step="100"
                    value={monthlySubRs}
                    onChange={(e) => setMonthlySubRs(e.target.value)}
                    className="w-full h-8 rounded-md border border-slate-300 px-2"
                  />
                </div>
                <div>
                  <label className="block font-medium text-slate-700 mb-1">One-Time Implementation (₹)</label>
                  <input
                    aria-label="Implementation cost"
                    type="number"
                    min="0"
                    step="500"
                    value={implCostRs}
                    onChange={(e) => setImplCostRs(e.target.value)}
                    className="w-full h-8 rounded-md border border-slate-300 px-2"
                  />
                </div>
              </div>

              <div className="grid grid-cols-2 sm:grid-cols-4 gap-2">
                <div>
                  <label className="block font-medium text-slate-700 mb-1">Adoption %</label>
                  <input
                    type="number"
                    min="0"
                    max="100"
                    placeholder="Preset"
                    value={adoptionPct}
                    onChange={(e) => setAdoptionPct(e.target.value)}
                    className="w-full h-8 rounded-md border border-slate-300 px-2"
                  />
                </div>
                <div>
                  <label className="block font-medium text-slate-700 mb-1">Cost per order (₹)</label>
                  <input
                    type="number"
                    min="0"
                    step="0.5"
                    placeholder="Auto"
                    disabled={!customSource}
                    value={customSource ? customCostRs : ""}
                    onChange={(e) => setCustomCostRs(e.target.value)}
                    className="w-full h-8 rounded-md border border-slate-300 px-2"
                  />
                </div>
                <div>
                  <label className="block font-medium text-slate-700 mb-1">Failure rate %</label>
                  <input
                    type="number"
                    min="0"
                    max="100"
                    step="0.1"
                    placeholder="Auto"
                    disabled={!customSource}
                    value={customSource ? customFailPct : ""}
                    onChange={(e) => setCustomFailPct(e.target.value)}
                    className="w-full h-8 rounded-md border border-slate-300 px-2"
                  />
                </div>
                <div>
                  <label className="block font-medium text-slate-700 mb-1">Saving per order (₹)</label>
                  <input
                    aria-label="Custom saving per order"
                    type="number"
                    step="0.5"
                    placeholder="Auto"
                    disabled={!customSource}
                    value={customSource ? customSavingRs : ""}
                    onChange={(e) => setCustomSavingRs(e.target.value)}
                    className="w-full h-8 rounded-md border border-slate-300 px-2"
                  />
                </div>
              </div>

              {customSource && <p className="text-xs text-slate-500">Custom delivery cost, failure rate and retry cost describe your assumptions. Enter your own saving per order to change the savings projection; otherwise it uses the active plan.</p>}
              {/* Optional Environmental Section */}
              <div className="rounded-md border border-slate-200 bg-slate-50 p-3 space-y-2">
                <label className="flex items-center gap-2 font-semibold text-slate-800 cursor-pointer">
                  <input
                    type="checkbox"
                    checked={envEnabled}
                    onChange={(e) => setEnvEnabled(e.target.checked)}
                  />
                  <Leaf className="h-3.5 w-3.5 text-teal-700" /> Enable Optional Environmental Impact (Verified Factors Only)
                </label>
                {envEnabled && (
                  <div className="grid grid-cols-2 gap-2 pt-1">
                    <input
                      type="text"
                      value={vehicleCategory}
                      onChange={(e) => setVehicleCategory(e.target.value)}
                      placeholder="Vehicle category (e.g. Petrol 2W BS-VI)"
                      className="h-8 rounded border border-slate-300 bg-white px-2"
                    />
                    <input
                      type="text"
                      value={factorSource}
                      onChange={(e) => setFactorSource(e.target.value)}
                      placeholder="Source (e.g. ARAI / India GHG Program)"
                      className="h-8 rounded border border-slate-300 bg-white px-2"
                    />
                    <input
                      type="text"
                      value={publicationDate}
                      onChange={(e) => setPublicationDate(e.target.value)}
                      placeholder="Publication date (e.g. 2024-06)"
                      className="h-8 rounded border border-slate-300 bg-white px-2"
                    />
                    <input
                      type="text"
                      value={factorUnit}
                      onChange={(e) => setFactorUnit(e.target.value)}
                      placeholder="Unit (kg CO2e / km)"
                      className="h-8 rounded border border-slate-300 bg-white px-2"
                    />
                    <input
                      type="number"
                      step="0.001"
                      min="0"
                      value={tailpipeFactor}
                      onChange={(e) => setTailpipeFactor(e.target.value)}
                      placeholder="Tailpipe factor (kg/km)"
                      className="h-8 rounded border border-slate-300 bg-white px-2"
                    />
                    <input
                      type="number"
                      step="0.001"
                      min="0"
                      value={wtwFactor}
                      onChange={(e) => setWtwFactor(e.target.value)}
                      placeholder="Total Energy WTW factor (kg/km)"
                      className="h-8 rounded border border-slate-300 bg-white px-2"
                    />
                  </div>
                )}
              </div>

              <Button type="submit" size="sm" variant="primary" disabled={busy}>
                <TrendingUp className="h-3.5 w-3.5" /> {busy ? "Calculating..." : "Calculate Business ROI"}
              </Button>
            </form>
          </CardContent>
        </Card>

        {/* Scenario Sensitivity + Source Audit */}
        <div className="xl:col-span-7 space-y-4">
          <Card>
            <CardHeader>
              <CardTitle>Conservative, Central &amp; Optimistic Scenarios</CardTitle>
            </CardHeader>
            <CardContent className="p-0 overflow-x-auto">
              <table className="w-full text-xs">
                <thead className="bg-slate-50 border-b border-slate-200 text-slate-600">
                  <tr>
                    <th className="px-3 py-2 text-left">Scenario</th>
                    <th className="px-3 py-2 text-right">Saving per order</th>
                    <th className="px-3 py-2 text-right">Monthly Gross</th>
                    <th className="px-3 py-2 text-right">Net Annual</th>
                    <th className="px-3 py-2 text-right">Payback</th>
                    <th className="px-3 py-2 text-right">Year-1 ROI</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-100 tabular-nums">
                  {(["conservative", "central", "optimistic"] as const).map((k) => {
                    const row = active?.scenarios?.[k];
                    if (!row) return null;
                    return (
                      <tr key={k} className={active?.scenario_preset === k ? "bg-teal-50/50 font-medium" : ""}>
                        <td className="px-3 py-2 capitalize">
                          {k} ({row.adoption_pct}% × {row.realization_factor})
                        </td>
                        <td className="px-3 py-2 text-right">{formatInr(row.effective_saving_per_order_rs)}</td>
                        <td className="px-3 py-2 text-right">{formatInr(row.monthly_savings_rs)}</td>
                        <td className="px-3 py-2 text-right">{formatInr(row.net_annual_benefit_rs)}</td>
                        <td className="px-3 py-2 text-right">{row.payback_note}</td>
                        <td className="px-3 py-2 text-right">{row.roi_note}</td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </CardContent>
          </Card>

          <Card>
            <CardHeader>
              <CardTitle>Calculation details</CardTitle>
            </CardHeader>
            <CardContent className="p-0 overflow-x-auto">
              <table className="w-full text-xs">
                <thead className="bg-slate-50 border-b border-slate-200 text-slate-600">
                  <tr>
                    <th className="px-3 py-2 text-left">Parameter</th>
                    <th className="px-3 py-2 text-left">Applied Value</th>
                    <th className="px-3 py-2 text-left">Numerical Source</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-100">
                  {(active?.assumptions ?? []).map((a) => (
                    <tr key={a.parameter}>
                      <td className="px-3 py-2 font-medium text-slate-800">{a.parameter}</td>
                      <td className="px-3 py-2 text-slate-900">{a.value}</td>
                      <td className="px-3 py-2 text-slate-500">{a.origin}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </CardContent>
          </Card>

          <Card>
            <CardHeader className="flex flex-row items-center justify-between gap-2">
              <CardTitle className="flex items-center gap-2">
                <Leaf className="h-4 w-4 text-teal-700" /> Environmental Impact (Tailpipe vs Total Energy WTW)
              </CardTitle>
              <Badge variant={env?.enabled ? "teal" : "neutral"}>
                {env?.enabled ? "Verified Factor Active" : "Disabled — Manual Factor Required"}
              </Badge>
            </CardHeader>
            <CardContent className="text-xs space-y-2">
              {!env?.enabled ? (
                <div className="space-y-1.5 text-slate-600">
                  <p>{env?.reason}</p>
                  <p className="text-[11px] text-slate-500">
                    Scaled daily distance: S1 Baseline <b>{env?.daily_baseline_km} km</b> → Plan D{" "}
                    <b>{env?.daily_optimised_km} km</b> (Δ{" "}
                    <b className={env?.distance_increased ? "text-amber-700" : "text-teal-700"}>
                      {env?.daily_distance_delta_km && env.daily_distance_delta_km > 0 ? "+" : ""}
                      {env?.daily_distance_delta_km} km/day
                    </b>
                    ).
                  </p>
                </div>
              ) : (
                <div className="space-y-2">
                  <div className="text-[11px] text-slate-600">
                    Vehicle: <b>{env.vehicle_category}</b> · Source: <b>{env.factor_source}</b> ({env.publication_date}) · Unit:{" "}
                    <b>{env.unit}</b>
                  </div>
                  <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                    <div className="rounded border border-slate-200 p-2.5">
                      <div className="font-semibold text-slate-800">Tailpipe (Tank-to-Wheel)</div>
                      {env.tailpipe_tank_to_wheel?.daily_delta_kg !== null &&
                      env.tailpipe_tank_to_wheel?.daily_delta_kg !== undefined ? (
                        <div className="mt-1 space-y-0.5 tabular-nums">
                          <div>Baseline: {env.tailpipe_tank_to_wheel.daily_baseline_kg} kg/day</div>
                          <div>Optimised: {env.tailpipe_tank_to_wheel.daily_optimised_kg} kg/day</div>
                          <div className={env.tailpipe_tank_to_wheel.emissions_increased ? "text-red-700 font-semibold" : "text-teal-700 font-semibold"}>
                            Δ {env.tailpipe_tank_to_wheel.daily_delta_kg > 0 ? "+" : ""}
                            {env.tailpipe_tank_to_wheel.daily_delta_kg} kg/day ({env.tailpipe_tank_to_wheel.annual_delta_kg} kg/yr)
                          </div>
                        </div>
                      ) : (
                        <div className="text-slate-500 mt-1">Tailpipe factor not provided.</div>
                      )}
                    </div>
                    <div className="rounded border border-slate-200 p-2.5">
                      <div className="font-semibold text-slate-800">Total Energy-Related (Well-to-Wheel)</div>
                      {env.total_energy_well_to_wheel?.daily_delta_kg !== null &&
                      env.total_energy_well_to_wheel?.daily_delta_kg !== undefined ? (
                        <div className="mt-1 space-y-0.5 tabular-nums">
                          <div>Baseline: {env.total_energy_well_to_wheel.daily_baseline_kg} kg/day</div>
                          <div>Optimised: {env.total_energy_well_to_wheel.daily_optimised_kg} kg/day</div>
                          <div className={env.total_energy_well_to_wheel.emissions_increased ? "text-red-700 font-semibold" : "text-teal-700 font-semibold"}>
                            Δ {env.total_energy_well_to_wheel.daily_delta_kg > 0 ? "+" : ""}
                            {env.total_energy_well_to_wheel.daily_delta_kg} kg/day ({env.total_energy_well_to_wheel.annual_delta_kg} kg/yr)
                          </div>
                        </div>
                      ) : (
                        <div className="text-slate-500 mt-1">Total energy WTW factor not provided.</div>
                      )}
                    </div>
                  </div>
                </div>
              )}
            </CardContent>
          </Card>
        </div>
      </div>
    </div>
  );
}
