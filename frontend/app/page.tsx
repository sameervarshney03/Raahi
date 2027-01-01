"use client";

import React from "react";
import { preventionAction } from "@/lib/prevention";
import { explainSavings } from "@/lib/savings";
import Link from "next/link";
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
import {
  Package,
  IndianRupee,
  ShieldAlert,
  Users,
  Layers,
  TrendingDown,
  ArrowRight,
  RotateCcw,
} from "lucide-react";
import {
  useConsolidation,
  useRefreshBatchRaahi,
  usePlansCompare,
  useRiderAssignments,
  useRiskPredictions,
  useRouteGeometry,
  useScenarios,
  useSnapshots,
} from "@/hooks/useRaahi";
import { api } from "@/lib/api";
import { formatInr, formatPct } from "@/lib/utils";
import { RouteMap } from "@/components/RouteMap";
import {
  Badge,
  Button,
  Card,
  CardContent,
  CardHeader,
  CardTitle,
  KpiCard,
} from "@/components/ui/primitives";

export default function OverviewPage() {
  const { data: scenarios } = useScenarios();
  const { data: compare, isError: compareError } = usePlansCompare("S1");
  const { data: risk } = useRiskPredictions("D");
  const { data: consolidation } = useConsolidation("D");
  const { data: geometry } = useRouteGeometry("D");
  const { data: assignments } = useRiderAssignments("D", "all");
  const { data: snapshots } = useSnapshots();
  const refreshBatch = useRefreshBatchRaahi();
  const [busy, setBusy] = React.useState(false);
  const [showDemoSettings, setShowDemoSettings] = React.useState(false);
  const [seed, setSeed] = React.useState("42");
  const [orderCount, setOrderCount] = React.useState("60");
  const [loadMessage, setLoadMessage] = React.useState<{ error: boolean; text: string } | null>(null);
  const validDemo = seed.trim() !== "" && Number.isInteger(Number(seed)) && Number(seed) >= 0 && Number(seed) <= 999999
    && orderCount.trim() !== "" && Number.isInteger(Number(orderCount)) && Number(orderCount) >= 20 && Number(orderCount) <= 100;

  const planD = compare?.plans.find((p) => p.plan_key === "D");
  const costs = compare && explainSavings(compare);
  const sav = costs?.error ? { suppressed: true, suppression_reason: costs.error,
    saving_percent: null, estimated_saving_total_rs: null, estimated_saving_per_order_rs: null } : compare?.headline_savings_primary;
  const queue = risk?.review_queue.filter(row => !row.confirmed) ?? [];
  const calls = queue.filter(row => preventionAction(row) === "Confirm availability");
  const manual = queue.length - calls.length;
  const activeRiders = assignments?.riders.filter((r) => r.stops.length > 0).length;

  const chartData =
    compare?.plans.map((p) => ({
      name: p.plan_key,
      Travel: p.travel_rs,
      Labour: p.labour_rs,
      Retry: p.retry_rs,
      Contact: p.contact_rs,
    })) ?? [];

  const handleLoadDemo = async (standard = false) => {
    if (busy || (!standard && !validDemo)) return;
    if (!window.confirm(standard
      ? "Reset this session to the original demo? Current orders, simulation progress and saved plans will be cleared."
      : "Load a new synthetic batch? This replaces the active orders and starts a fresh simulation.")) return;
    setBusy(true);
    setLoadMessage(null);
    try {
      if (standard) {
        await api.resetDemo();
        setSeed("42");
        setOrderCount("60");
      } else {
        await api.loadDemo("demo60", Number(seed), Number(orderCount));
      }
      await refreshBatch();
      setLoadMessage({ error: false, text: "Demo loaded. Open the route planner to review the new plan." });
    } catch (err) {
      setLoadMessage({ error: true, text: err instanceof Error ? err.message : "Could not load demo. Please retry." });
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="space-y-5">
      {/* Header Row */}
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-xl font-semibold text-slate-900">Dispatch Overview</h1>
          <p className="text-xs text-slate-500 mt-0.5">
            {scenarios?.active_meta.batch_name ?? "Active batch"} · Date:{" "}
            {scenarios?.active_meta.planning_date ?? "—"} · Comparison baseline:{" "}
            <b>Standard route (S1)</b> vs <b>Plan D</b> · Payment:{" "}
            <b>{compare ? (compare.payment_model === "fixed_shift" ? "Fixed Shift" : "Active Route") : "—"}</b>
          </p>
        </div>
        <div className="flex items-center gap-2">
          <Button size="sm" variant="outline" onClick={() => handleLoadDemo(true)} disabled={busy}>
            <RotateCcw className="h-3.5 w-3.5" />
            Reset demo
          </Button>
          <Button size="sm" variant="outline" onClick={() => setShowDemoSettings(v => !v)} aria-expanded={showDemoSettings} disabled={busy}>
            Customize demo
          </Button>
          <Link href="/analytics" className="inline-flex items-center rounded-md border border-teal-200 bg-teal-50 px-3 py-2 text-xs font-semibold text-teal-800 hover:bg-teal-100">Research analytics <ArrowRight className="ml-1 h-3 w-3"/></Link>
          <Link href="/routes">
            <Button size="sm" variant="primary">
              Open Route Planner <ArrowRight className="h-3.5 w-3.5" />
            </Button>
          </Link>
        </div>
      </div>

      {showDemoSettings && <Card>
        <CardHeader><CardTitle>Generate a synthetic order batch</CardTitle></CardHeader>
        <CardContent>
          <form className="flex flex-wrap items-end gap-3" onSubmit={e => { e.preventDefault(); void handleLoadDemo(); }}>
            <label className="text-sm flex flex-col gap-1">Order count
              <input type="number" min={20} max={100} step={1} required value={orderCount}
                onChange={e => setOrderCount(e.target.value)} disabled={busy}
                className="h-9 rounded-md border border-slate-300 px-3 w-36" />
            </label>
            <label className="text-sm flex flex-col gap-1">Random seed
              <input type="number" min={0} max={999999} step={1} required value={seed}
                onChange={e => setSeed(e.target.value)} disabled={busy}
                className="h-9 rounded-md border border-slate-300 px-3 w-36" />
            </label>
            <Button type="button" variant="outline" size="sm" disabled={busy}
              onClick={() => setSeed(String(Math.floor(Math.random() * 1000000)))}>Randomize seed</Button>
            <Button type="submit" variant="primary" disabled={busy || !validDemo}>{busy ? "Generating routes..." : "Generate & plan"}</Button>
          </form>
          <p className="mt-3 text-xs text-slate-600">Same seed and count reproduce the same orders. Custom batches use estimated road distances; the original 60-order, seed-42 demo uses its cached road data. Larger batches may exceed the four-rider capacity.</p>
        </CardContent>
      </Card>}
      {loadMessage && <p role={loadMessage.error ? "alert" : "status"} className={loadMessage.error ? "text-sm text-red-700" : "text-sm text-teal-700"}>{loadMessage.text}</p>}
      {busy && <p role="status" className="text-sm text-slate-600">Preparing the new batch and route plans. Please wait.</p>}

      {!compare && <p role="status" className="text-sm text-slate-600">{compareError ? "Unable to load the current route plan. Retry from Route Planner." : "Loading the current batch and route plan..."}</p>}

      {compare && planD && <section aria-label="Dispatch priorities" className="rounded-lg border bg-white p-4">
        <h2 className="text-sm font-semibold">Dispatch priorities · Plan D · v{compare.snapshot_version}</h2>
        {compare.stale_plans ? <Link href="/simulator" className="text-sm text-amber-800 underline">
          Plan settings changed. Recalculate before dispatch.
        </Link> : <div className="mt-3 grid gap-3 text-sm md:grid-cols-3">
          <Link href="/routes" className="rounded-md bg-slate-50 p-3 hover:underline">
            <strong className="block">{planD.original_count - planD.assigned_count} unassigned</strong>
            {planD.is_feasible ? planD.on_time_count + " planned on time" : "Review route constraints"}
          </Link>
          <Link href="/risk" className="rounded-md bg-slate-50 p-3 hover:underline">
            <strong className="block">{risk?.model_available ? calls.length + " availability checks" : "Risk estimates unavailable"}</strong>
            {risk?.model_available ? manual + " require manual review" : "Open risk review"}
          </Link>
          <Link href="/simulator" className="rounded-md bg-slate-50 p-3 hover:underline">
            <strong className="block">{costs?.rows ? formatInr(Math.abs(costs.total)) +
              (costs.total < 0 ? " extra cost" : " estimated savings") : "Savings unavailable"}</strong>
            {costs?.rows ? "Compare costs against " + compare.primary_baseline : costs?.error}
          </Link>
        </div>}
      </section>}

      {/* 6 KPI Cards */}
      <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-6 gap-3">
        <KpiCard
          label="Total Orders"
          value={planD ? String(planD.original_count) : "—"}
          sub={planD ? `${planD.assigned_count} assigned · ${planD.on_time_count} on-time` : "—"}
          icon={<Package className="h-4 w-4" />}
        />
        <KpiCard
          label="Est. Saving / Order"
          value={
            sav?.suppressed
              ? "Suppressed"
              : formatInr(sav?.estimated_saving_per_order_rs)
          }
          sub={
            sav?.suppressed
              ? sav.suppression_reason
              : sav && compare && sav.saving_percent != null && Number.isFinite(sav.saving_percent)
                ? `${sav.saving_percent.toFixed(1)}% vs ${compare.primary_baseline}`
                : "—"
          }
          tone={
            sav?.suppressed
              ? "amber"
              : (sav?.estimated_saving_per_order_rs ?? 0) >= 0
              ? "teal"
              : "red"
          }
          icon={<TrendingDown className="h-4 w-4" />}
        />
        <KpiCard
          label="Total Est. Savings"
          value={
            sav?.suppressed ? "—" : formatInr(sav?.estimated_saving_total_rs)
          }
          sub={`Plan D: ${formatInr(planD?.expected_total_rs)}`}
          tone="teal"
          icon={<IndianRupee className="h-4 w-4" />}
        />
        <KpiCard
          label="High-Risk Parcels"
          value={risk ? String(risk.high_risk_count) : "—"}
          sub={risk ? `Threshold ≥ ${Math.round(risk.review_threshold * 100)}% · ${risk.expected_failures} exp. fail` : "—"}
          tone={(risk?.high_risk_count ?? 0) > 0 ? "amber" : "default"}
          icon={<ShieldAlert className="h-4 w-4" />}
        />
        <KpiCard
          label="Assigned Riders"
          value={assignments ? `${activeRiders} / ${assignments.riders.length}` : "—"}
          sub={planD ? `${planD.total_km} km · ${planD.total_paid_minutes} route min` : "—"}
          icon={<Users className="h-4 w-4" />}
        />
        <KpiCard
          label="Consolidated Visits"
          value={consolidation ? `${consolidation.resulting_visits} stops` : "—"}
          sub={consolidation ? `${consolidation.shared_visit_count} shared gates · ${consolidation.total_entry_saved_min}m saved` : "—"}
          tone="teal"
          icon={<Layers className="h-4 w-4" />}
        />
      </div>

      {/* Main Grid: Interactive Map + Cost Comparison Chart */}
      <div className="grid grid-cols-1 xl:grid-cols-12 gap-4">
        <Card className="xl:col-span-7 overflow-hidden">
          <CardHeader className="flex flex-row items-center justify-between">
            <div>
              <CardTitle>Optimised delivery routes</CardTitle>
              <p className="text-xs text-slate-500 mt-0.5">
                {geometry?.matrix_source ?? "Loading matrix..."}
              </p>
            </div>
            <Link href="/routes" className="text-xs font-medium text-teal-700 hover:underline">
              Full Planner →
            </Link>
          </CardHeader>
          <CardContent className="p-3">
            <RouteMap
              geometry={geometry}
              assignments={assignments?.riders ?? []}
              heightClass="h-[380px]"
            />
          </CardContent>
        </Card>

        <Card className="xl:col-span-5">
          <CardHeader className="flex flex-row items-center justify-between">
            <div>
              <CardTitle>Plan Cost Comparison (₹)</CardTitle>
              <p className="text-xs text-slate-500 mt-0.5">
                Travel + Labour + Expected Retry + Contact across S1, A, S2, S3, B, C, D
              </p>
            </div>
            <Link href="/simulator" className="text-xs font-medium text-teal-700 hover:underline">
              Simulator →
            </Link>
          </CardHeader>
          <CardContent>
            <div className="h-[340px] w-full">
              <ResponsiveContainer width="100%" height="100%">
                <BarChart data={chartData} margin={{ top: 10, right: 10, left: 0, bottom: 5 }}>
                  <CartesianGrid strokeDasharray="3 3" stroke="#E2E8F0" />
                  <XAxis dataKey="name" tick={{ fontSize: 12 }} />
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

      {/* Operational Activity & Plan Snapshots */}
      <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
        <Card>
          <CardHeader className="flex flex-row items-center justify-between">
            <CardTitle>Open delivery reviews</CardTitle>
            <Link href="/risk" className="text-xs font-medium text-teal-700 hover:underline">
              Review Queue →
            </Link>
          </CardHeader>
          <CardContent className="p-0">
            <div className="overflow-x-auto">
              <table className="w-full text-xs">
                <thead className="bg-slate-50 border-b border-slate-200 text-slate-600">
                  <tr>
                    <th className="px-3 py-2 text-left font-medium">Order</th>
                    <th className="px-3 py-2 text-left font-medium">Rider / ETA</th>
                    <th className="px-3 py-2 text-right font-medium">Current Risk</th>
                    <th className="px-3 py-2 text-left font-medium">Suggested Slot</th>
                    <th className="px-3 py-2 text-right font-medium">Avoidable Retry</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-100">
                  {(compare?.stale_plans ? [] : queue).slice(0, 6).map((q) => (
                    <tr key={q.order_id} className="hover:bg-slate-50">
                      <td className="px-3 py-2 font-medium text-slate-900">
                        {q.order_id} <span className="text-slate-400">({q.entrance_id})</span>
                      </td>
                      <td className="px-3 py-2 text-slate-600">
                        {q.rider_id} · {q.current_eta_ist} local time
                      </td>
                      <td className="px-3 py-2 text-right font-medium text-amber-700 tabular-nums">
                        {formatPct(q.current_prob)}
                      </td>
                      <td className="px-3 py-2 text-slate-700">
                        {preventionAction(q) === "Confirm availability" ? `${q.suggested_slot} (${q.suggested_window_ist})` : "Manual review"}
                      </td>
                      <td className="px-3 py-2 text-right font-medium text-teal-700 tabular-nums">
                        {preventionAction(q) === "Confirm availability" ? formatInr(q.avoidable_retry_rs) : "—"}
                      </td>
                    </tr>
                  ))}
                  {!risk && (
                    <tr><td colSpan={5} className="px-3 py-4 text-center text-slate-500">Loading risk review…</td></tr>
                  )}
                  {risk && (compare?.stale_plans || queue.length === 0) && (
                    <tr>
                      <td colSpan={5} className="px-3 py-4 text-center text-slate-500">
                        {compare?.stale_plans ? "Recalculate to refresh suggestions." : "No pending slot reviews."}
                      </td>
                    </tr>
                  )}
                </tbody>
              </table>
            </div>
          </CardContent>
        </Card>

        <Card>
          <CardHeader>
            <CardTitle>Delivery plan history</CardTitle>
          </CardHeader>
          <CardContent className="p-0">
            <div className="overflow-x-auto">
              <table className="w-full text-xs">
                <thead className="bg-slate-50 border-b border-slate-200 text-slate-600">
                  <tr>
                    <th className="px-3 py-2 text-left font-medium">Version</th>
                    <th className="px-3 py-2 text-left font-medium">Trigger</th>
                    <th className="px-3 py-2 text-right font-medium">Contacts</th>
                    <th className="px-3 py-2 text-left font-medium">Created (IST)</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-100">
                  {(snapshots?.snapshots ?? []).slice(0, 6).map((s) => (
                    <tr key={s.snapshot_id} className="hover:bg-slate-50">
                      <td className="px-3 py-2 font-medium">
                        <Badge variant={s.snapshot_id === snapshots?.active_snapshot_id ? "teal" : "neutral"}>
                          v{s.version_num}
                        </Badge>
                      </td>
                      <td className="px-3 py-2 text-slate-800">{s.trigger_reason}</td>
                      <td className="px-3 py-2 text-right tabular-nums">{s.contact_count}</td>
                      <td className="px-3 py-2 text-slate-500">{s.created_at_ist}</td>
                    </tr>
                  ))}
                  {!snapshots && <tr><td colSpan={4} className="px-3 py-4 text-center text-slate-500">Loading snapshots…</td></tr>}
                </tbody>
              </table>
            </div>
          </CardContent>
        </Card>
      </div>
    </div>
  );
}
