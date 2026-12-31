"use client";

import React, { useEffect, useState } from "react";
import {
  BarChart,
  Bar,
  XAxis,
  YAxis,
  CartesianGrid,
  Tooltip,
  Legend,
  ResponsiveContainer,
} from "recharts";
import { Calculator, Download } from "lucide-react";
import {
  useCostBreakdown,
  useInvalidateAllRaahi,
  usePlansCompare,
  useScenarios,
} from "@/hooks/useRaahi";
import { api } from "@/lib/api";
import { explainSavings } from "@/lib/savings";
import { formatInr } from "@/lib/utils";
import type { PaymentModel, RoutingProvider } from "@/types/raahi";
import {
  Badge,
  Button,
  Card,
  CardContent,
  CardHeader,
  CardTitle,
  KpiCard,
} from "@/components/ui/primitives";

export default function CostSimulatorPage() {
  const [baseline, setBaseline] = useState("S1");
  const [ledgerPlan, setLedgerPlan] = useState("D");
  const { data: scenarios } = useScenarios();
  const { data: compare, isPlaceholderData, isFetching, isError } = usePlansCompare(baseline, true);
  const { data: breakdown } = useCostBreakdown(ledgerPlan);
  const invalidate = useInvalidateAllRaahi();

  const [travelRate, setTravelRate] = useState(4.0);
  const [labourRate, setLabourRate] = useState(2.0);
  const [retryCost, setRetryCost] = useState(60.0);
  const [contactCost, setContactCost] = useState(1.0);
  const [paymentModel, setPaymentModel] = useState<PaymentModel>("active_route");
  const [trafficPreset, setTrafficPreset] = useState("20|1.3");
  const [routingProvider, setRoutingProvider] = useState<RoutingProvider>("offline_haversine");
  const [osrmUrl, setOsrmUrl] = useState("https://router.project-osrm.org");
  const [prevalenceTarget, setPrevalenceTarget] = useState<string>("default");
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    if (!scenarios?.settings) return;
    const s = scenarios.settings;
    setTravelRate(s.travel_rate_per_km);
    setLabourRate(s.labour_rate_per_min);
    setRetryCost(s.retry_cost_rs);
    setContactCost(s.contact_cost_rs);
    setPaymentModel(s.payment_model);
    setRoutingProvider(s.routing_provider);
    setOsrmUrl(s.osrm_base_url);
    setTrafficPreset(`${s.speed_kmh}|${s.detour_factor}`);
    setPrevalenceTarget(
      s.failure_prevalence_target !== null ? String(s.failure_prevalence_target) : "default"
    );
  }, [scenarios?.settings]);

  const handleRecalculate = async () => {
    if (!scenarios?.active_batch_id) return;
    setBusy(true);
    try {
      const [spdStr, detStr] = trafficPreset.split("|");
      await api.updateSettings(scenarios.active_batch_id, {
        travel_rate_per_km: travelRate,
        labour_rate_per_min: labourRate,
        retry_cost_rs: retryCost,
        contact_cost_rs: contactCost,
        payment_model: paymentModel,
        speed_kmh: Number(spdStr) || 20,
        detour_factor: Number(detStr) || 1.3,
        routing_provider: routingProvider,
        osrm_base_url: osrmUrl,
        failure_prevalence_target:
          prevalenceTarget === "default" ? null : Number(prevalenceTarget),
        clear_failure_prevalence_target: prevalenceTarget === "default",
      });
      await api.replan(true);
      await invalidate();
    } finally {
      setBusy(false);
    }
  };

  const detail = compare && explainSavings(compare);
  const sav = detail?.error
    ? { suppressed: true, suppression_reason: detail.error, estimated_saving_total_rs: null,
        estimated_saving_per_order_rs: null, saving_percent: null }
    : compare?.headline_savings_primary;
  const chartData =
    compare?.plans.map((p) => ({
      plan: p.plan_key,
      Travel: p.travel_rs,
      Labour: p.labour_rs,
      Retry: p.retry_rs,
      Contact: p.contact_rs,
    })) ?? [];

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-xl font-semibold text-slate-900">Cost &amp; Savings Simulator</h1>
          <p className="text-xs text-slate-500 mt-0.5">
            Compare estimated delivery costs for seven routing methods using the same orders and rates.
          </p>
        </div>
        <div className="flex items-center gap-2">
          <select
            value={baseline}
            onChange={(e) => setBaseline(e.target.value)}
            className="h-9 rounded-md border border-slate-300 bg-white px-2.5 text-sm"
          >
            <option value="S1">Standard route vs Raahi (S1 vs D)</option>
            <option value="A">Nearest-stop route vs Raahi (A vs D)</option>
            <option value="C">Grouped route vs Raahi (C vs D)</option>
          </select>
          <a href={api.exportUrl("ledger", ledgerPlan)} download>
            <Button size="sm" variant="outline">
              <Download className="h-3.5 w-3.5" />
              Export Ledger CSV
            </Button>
          </a>
        </div>
      </div>

      {/* Interactive Scenario Configuration Panel */}
      <Card>
        <CardHeader className="flex flex-row items-center justify-between">
          <CardTitle className="flex items-center gap-2">
            <Calculator className="h-4 w-4 text-teal-700" />
            Delivery costs and settings
          </CardTitle>
          <Button size="sm" variant="primary" onClick={handleRecalculate} disabled={busy}>
            {busy ? "Recalculating..." : "Recalculate All Plans"}
          </Button>
        </CardHeader>
        <CardContent className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-3 text-xs">
          <div>
            <label className="block font-medium text-slate-600 mb-1">Travel Rate (₹/km)</label>
            <input
              type="number"
              step="0.5"
              value={travelRate}
              onChange={(e) => setTravelRate(Number(e.target.value))}
              className="w-full h-9 rounded-md border border-slate-300 px-2.5 text-sm"
            />
          </div>
          <div>
            <label className="block font-medium text-slate-600 mb-1">Labour Rate (₹/min)</label>
            <input
              type="number"
              step="0.5"
              value={labourRate}
              onChange={(e) => setLabourRate(Number(e.target.value))}
              className="w-full h-9 rounded-md border border-slate-300 px-2.5 text-sm"
            />
          </div>
          <div>
            <label className="block font-medium text-slate-600 mb-1">Retry Cost (₹/fail)</label>
            <input
              type="number"
              step="5"
              value={retryCost}
              onChange={(e) => setRetryCost(Number(e.target.value))}
              className="w-full h-9 rounded-md border border-slate-300 px-2.5 text-sm"
            />
          </div>
          <div>
            <label className="block font-medium text-slate-600 mb-1">Contact Cost (₹/contact)</label>
            <input
              type="number"
              step="0.5"
              value={contactCost}
              onChange={(e) => setContactCost(Number(e.target.value))}
              className="w-full h-9 rounded-md border border-slate-300 px-2.5 text-sm"
            />
          </div>
          <div>
            <label className="block font-medium text-slate-600 mb-1">Rider Payment Model</label>
            <select
              value={paymentModel}
              onChange={(e) => setPaymentModel(e.target.value as PaymentModel)}
              className="w-full h-9 rounded-md border border-slate-300 bg-white px-2.5 text-sm"
            >
              <option value="active_route">Active-Route Payment (₹/route min)</option>
              <option value="fixed_shift">Fixed-Shift Payment (Full 9h shift)</option>
            </select>
          </div>
          <div>
            <label className="block font-medium text-slate-600 mb-1">
              Traffic Scenario{" "}
              {routingProvider === "osrm" && (
                <span className="text-[10px] font-normal text-amber-700">(Offline Fallback Only)</span>
              )}
            </label>
            <select
              value={trafficPreset}
              onChange={(e) => setTrafficPreset(e.target.value)}
              disabled={routingProvider === "osrm"}
              className="w-full h-9 rounded-md border border-slate-300 bg-white px-2.5 text-sm disabled:bg-slate-100 disabled:text-slate-500"
            >
              <option value="25|1.15">Light Traffic (25 km/h · 1.15×)</option>
              <option value="20|1.3">Urban model (20 km/h · 1.30×)</option>
              <option value="15|1.45">Peak Congestion (15 km/h · 1.45×)</option>
              <option value="12|1.6">Heavy Rain / Peak (12 km/h · 1.60×)</option>
            </select>
            <p className="mt-1 text-[10px] text-slate-500 leading-tight" data-testid="traffic-osrm-note">
              {routingProvider === "osrm"
                ? "OSRM uses static OpenStreetMap road speeds; traffic speed & detour factor apply exclusively to Offline Haversine."
                : "Speed & detour factor scale Offline Haversine distances and travel durations."}
            </p>
          </div>
          <details className="sm:col-span-2 lg:col-span-4 border-t border-slate-200 pt-3">
            <summary className="cursor-pointer font-medium text-sm text-slate-700">Advanced routing and risk settings</summary>
            <div className="mt-3 grid grid-cols-1 sm:grid-cols-2 gap-3">
          <div>
            <label className="block font-medium text-slate-600 mb-1">Synthetic training failure rate</label>
            <select
              value={prevalenceTarget}
              onChange={(e) => setPrevalenceTarget(e.target.value)}
              className="w-full h-9 rounded-md border border-slate-300 bg-white px-2.5 text-sm"
            >
              <option value="default">Default training data (~38.6%)</option>
              <option value="0.1">10% training failures</option>
              <option value="0.15">15% training failures</option>
              <option value="0.2">20% training failures</option>
              <option value="0.3">30% training failures</option>
              <option value="0.4">40% training failures</option>
            </select>
          </div>
          <div>
            <label className="block font-medium text-slate-600 mb-1">Routing Provider</label>
            <select
              value={routingProvider}
              onChange={(e) => setRoutingProvider(e.target.value as RoutingProvider)}
              className="w-full h-9 rounded-md border border-slate-300 bg-white px-2.5 text-sm"
            >
              <option value="offline_haversine">Offline Haversine × Detour</option>
              <option value="osrm">Road network (OSRM, with offline fallback)</option>
            </select>
          </div>
          {routingProvider === "osrm" && (
            <div className="sm:col-span-2">
              <label className="block font-medium text-slate-600 mb-1">OSRM Endpoint URL</label>
              <input
                type="text"
                value={osrmUrl}
                onChange={(e) => setOsrmUrl(e.target.value)}
                className="w-full h-9 rounded-md border border-slate-300 px-2.5 text-sm font-mono"
              />
            </div>
          )}
              <p className="sm:col-span-2 text-xs text-slate-500">Changing the training failure rate recalibrates the synthetic risk model; it is not the predicted failure rate of the active orders. Road network routing uses static speeds, not live traffic.</p>
            </div>
          </details>
        </CardContent>
      </Card>

      {(isPlaceholderData || isFetching || isError) && <p role="status" className="text-xs text-slate-600">{isError ? "Could not refresh comparison. Please retry." : "Updating comparison. The last available results remain visible."}</p>}
      {/* Headline Savings KPIs */}
      <div className="grid grid-cols-1 sm:grid-cols-3 gap-3">
        <KpiCard
          label={`Saving per order (${compare?.primary_baseline ?? baseline} vs D)`}
          value={sav?.suppressed ? "Suppressed" : formatInr(sav?.estimated_saving_per_order_rs)}
          sub={sav?.suppressed ? sav.suppression_reason : "1-retry completion scenario"}
          tone={
            sav?.suppressed
              ? "amber"
              : (sav?.estimated_saving_per_order_rs ?? 0) >= 0
              ? "teal"
              : "red"
          }
        />
        <KpiCard
          label="Total Estimated Saving"
          value={sav?.suppressed ? "—" : formatInr(sav?.estimated_saving_total_rs)}
          sub={`Saving %: ${sav?.saving_percent !== null && sav?.saving_percent !== undefined ? `${sav.saving_percent.toFixed(2)}%` : "—"}`}
          tone={sav?.suppressed ? "amber" : (sav?.estimated_saving_total_rs ?? 0) < 0 ? "red" : "teal"}
        />
        <KpiCard
          label="Payment Model Applied"
          value={compare?.payment_model === "fixed_shift" ? "Fixed Shift" : "Active Route"}
          sub={
            compare?.payment_model === "fixed_shift"
              ? "Saved route minutes count as ₹0 labour savings"
              : "Route minutes billed at configured ₹/min"
          }
        />
      </div>

      {detail?.rows && <Card>
        <CardHeader><CardTitle>Where the cost changes · {compare?.primary_baseline} to D</CardTitle></CardHeader>
        <CardContent className="space-y-3">
          <p className="text-sm">Across {detail.count} orders, Plan D costs {formatInr(Math.abs(detail.total))}
            {detail.total < 0 ? " more" : detail.total > 0 ? " less" : " extra"}.
            {" "}Distance changes by {(-detail.distance).toFixed(1)} km and expected failures by {(-detail.failures).toFixed(2)}.</p>
          <div className="overflow-x-auto">
            <table className="w-full text-right text-sm tabular-nums">
              <thead><tr className="text-slate-500"><th className="text-left">Cost</th><th>{compare?.primary_baseline}</th><th>Plan D</th><th>Saving</th></tr></thead>
              <tbody>{detail.rows.map(row => <tr key={row.label} className="border-t">
                <th scope="row" className="py-2 text-left font-medium">{row.label}</th>
                <td>{formatInr(row.before)}</td><td>{formatInr(row.after)}</td>
                <td className={row.saving < 0 ? "text-red-700" : "text-teal-800"}>{formatInr(row.saving)}</td>
              </tr>)}</tbody>
            </table>
          </div>
          <p className="text-xs text-slate-500">Negative savings indicate extra cost. Retry costs are estimates. Rounded components may differ from the total by a few paise.</p>
        </CardContent>
      </Card>}

      {/* Table + Component Chart */}
      <div className="grid grid-cols-1 xl:grid-cols-12 gap-4">
        <Card className="xl:col-span-7">
          <CardHeader>
            <CardTitle>Compare all routing methods</CardTitle>
          </CardHeader>
          <CardContent className="p-0">
            <div className="overflow-x-auto">
              <table className="w-full text-xs">
                <thead className="bg-slate-50 border-b border-slate-200 text-slate-600">
                  <tr>
                    <th className="px-3 py-2 text-left">Plan</th>
                    <th className="px-3 py-2 text-right">Distance</th>
                    <th className="px-3 py-2 text-right">Paid minutes</th>
                    <th className="px-3 py-2 text-right">Est. failures</th>
                    <th className="px-3 py-2 text-right">Travel</th>
                    <th className="px-3 py-2 text-right">Labour</th>
                    <th className="px-3 py-2 text-right">Est. retry</th>
                    <th className="px-3 py-2 text-right">Total (₹)</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-100">
                  {(compare?.plans ?? []).map((p) => (
                    <tr
                      key={p.plan_key}
                      className={p.plan_key === "D" ? "bg-teal-50/40 font-medium" : ""}
                    >
                      <td className="px-3 py-2">
                        <Badge variant={p.plan_key === "D" ? "teal" : p.plan_key === baseline ? "navy" : "neutral"}>
                          {p.plan_key}
                        </Badge>{" "}
                        <span className="text-slate-700">{p.label.split("·")[1] ?? p.label}</span>
                      </td>
                      <td className="px-3 py-2 text-right tabular-nums">{p.total_km} km</td>
                      <td className="px-3 py-2 text-right tabular-nums">{p.total_paid_minutes}m</td>
                      <td className="px-3 py-2 text-right tabular-nums">{p.expected_failures}</td>
                      <td className="px-3 py-2 text-right tabular-nums">{formatInr(p.travel_rs)}</td>
                      <td className="px-3 py-2 text-right tabular-nums">{formatInr(p.labour_rs)}</td>
                      <td className="px-3 py-2 text-right tabular-nums">{formatInr(p.retry_rs)}</td>
                      <td className="px-3 py-2 text-right font-semibold tabular-nums">
                        {formatInr(p.expected_total_rs)}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </CardContent>
        </Card>

        <Card className="xl:col-span-5">
          <CardHeader>
            <CardTitle>Component Cost Breakdown (₹)</CardTitle>
          </CardHeader>
          <CardContent>
            <div className="h-[300px] w-full">
              <ResponsiveContainer width="100%" height="100%">
                <BarChart data={chartData}>
                  <CartesianGrid strokeDasharray="3 3" stroke="#E2E8F0" />
                  <XAxis dataKey="plan" tick={{ fontSize: 12 }} />
                  <YAxis tick={{ fontSize: 11 }} />
                  <Tooltip formatter={(val: number) => formatInr(val)} />
                  <Legend wrapperStyle={{ fontSize: 11 }} />
                  <Bar dataKey="Travel" stackId="a" fill="#0F4C81" isAnimationActive={false} />
                  <Bar dataKey="Labour" stackId="a" fill="#3B82F6" isAnimationActive={false} />
                  <Bar dataKey="Retry" stackId="a" fill="#D97706" isAnimationActive={false} />
                  <Bar dataKey="Contact" stackId="a" fill="#64748B" isAnimationActive={false} />
                </BarChart>
              </ResponsiveContainer>
            </div>
          </CardContent>
        </Card>
      </div>

      {/* Per-Order Ledger */}
      <Card>
        <CardHeader className="flex flex-row items-center justify-between">
          <div>
            <CardTitle>Estimated cost per order</CardTitle>
            <p className="text-xs text-slate-500 mt-0.5">
              Ledger sum: <b>{formatInr(breakdown?.reconciliation.sum_total_rs)}</b> (Travel{" "}
              {formatInr(breakdown?.reconciliation.sum_travel_rs)} + Labour{" "}
              {formatInr(breakdown?.reconciliation.sum_labour_rs)} + Retry{" "}
              {formatInr(breakdown?.reconciliation.sum_retry_rs)} + Contact{" "}
              {formatInr(breakdown?.reconciliation.sum_contact_rs)})
            </p>
          </div>
          <select
            value={ledgerPlan}
            onChange={(e) => setLedgerPlan(e.target.value)}
            className="h-8 rounded-md border border-slate-300 bg-white px-2 text-xs"
          >
            <option value="D">Plan D</option>
            <option value="C">Plan C</option>
            <option value="B">Plan B</option>
            <option value="S1">Baseline S1</option>
            <option value="A">Plan A</option>
          </select>
        </CardHeader>
        <CardContent className="p-0">
          <div className="overflow-x-auto max-h-80">
            <table className="w-full text-xs">
              <thead className="bg-slate-50 border-b border-slate-200 text-slate-600 sticky top-0">
                <tr>
                  <th className="px-3 py-2 text-left">Order</th>
                  <th className="px-3 py-2 text-left">Rider · Visit</th>
                  <th className="px-3 py-2 text-left">ETA (local time)</th>
                  <th className="px-3 py-2 text-right">Alloc Travel</th>
                  <th className="px-3 py-2 text-right">Alloc Labour</th>
                  <th className="px-3 py-2 text-right">Exp Retry</th>
                  <th className="px-3 py-2 text-right">Contact</th>
                  <th className="px-3 py-2 text-right">Order Total</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {(breakdown?.ledger ?? []).map((row) => (
                  <tr key={row.order_id} className="hover:bg-slate-50">
                    <td className="px-3 py-1.5 font-medium">{row.order_id}</td>
                    <td className="px-3 py-1.5 text-slate-600">
                      {row.rider_id} · {row.visit_id}
                    </td>
                    <td className="px-3 py-1.5">{row.eta_ist}</td>
                    <td className="px-3 py-1.5 text-right tabular-nums">{formatInr(row.allocated_travel_rs)}</td>
                    <td className="px-3 py-1.5 text-right tabular-nums">{formatInr(row.allocated_labour_rs)}</td>
                    <td className="px-3 py-1.5 text-right tabular-nums">{formatInr(row.expected_retry_rs)}</td>
                    <td className="px-3 py-1.5 text-right tabular-nums">{formatInr(row.contact_rs)}</td>
                    <td className="px-3 py-1.5 text-right font-semibold tabular-nums">
                      {formatInr(row.allocated_total_rs)}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </CardContent>
      </Card>
    </div>
  );
}
