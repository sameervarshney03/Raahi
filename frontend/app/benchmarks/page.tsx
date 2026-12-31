"use client";

import React from "react";
import {
  LineChart,
  Line,
  XAxis,
  YAxis,
  CartesianGrid,
  Tooltip,
  Legend,
  ResponsiveContainer,
} from "recharts";
import { AmazonRoutingPanel } from "@/components/AmazonRoutingPanel";
import { AmazonEvaluationPanel } from "@/components/AmazonRiskPanels";
import { useBenchmarks } from "@/hooks/useRaahi";
import { formatInr } from "@/lib/utils";
import {
  Badge,
  Card,
  CardContent,
  CardHeader,
  CardTitle,
} from "@/components/ui/primitives";

export default function BenchmarksPage() {
  const { data } = useBenchmarks();
  const testSplit = data?.model_evaluations.find((m) => m.split.includes("Test"));

  const calData =
    testSplit?.risk_band_table
      .filter((b) => b.mean_predicted !== null && b.observed_rate !== null)
      .map((b) => ({
        band: b.risk_band,
        Predicted: Number(((b.mean_predicted ?? 0) * 100).toFixed(1)),
        Observed: Number(((b.observed_rate ?? 0) * 100).toFixed(1)),
        Baseline: Number((b.baseline_rate * 100).toFixed(1)),
      })) ?? [];

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <h1 className="text-xl font-semibold text-slate-900">
            Benchmarks &amp; ML Model Evaluation
          </h1>
          <p className="text-xs text-slate-500 mt-0.5">
            Historical Amazon research and offline synthetic experiments are separate. Synthetic benchmark seeds 100–129, N = 50–500; active scenario `{data?.active_scenario_batch_id ?? "—"}`.
          </p>
        </div>
        <Badge variant="navy">Synthetic slot model: {data?.active_model_version ?? "loading"}</Badge>
      </div>

      <nav aria-label="Benchmark sections" className="flex flex-wrap gap-2 text-xs font-medium">
        {[["routing-evidence","Historical routing"],["risk-evidence","Observed ML risk"],["synthetic-evidence","Synthetic evaluation"]].map(([id,label]) =>
          <a key={id} href={`#${id}`} className="rounded-md border border-slate-200 bg-white px-3 py-2 text-teal-800 hover:bg-teal-50 focus-visible:outline-2 focus-visible:outline-teal-600">{label}</a>
        )}
      </nav>
      <section id="routing-evidence" className="scroll-mt-4"><AmazonRoutingPanel /></section>
      <section id="risk-evidence" className="scroll-mt-4"><AmazonEvaluationPanel /></section>

      {/* Active ML Model Chronological Split Evaluation + Calibration Chart */}
      <div id="synthetic-evidence" className="grid grid-cols-1 xl:grid-cols-12 gap-4 scroll-mt-4">
        <Card className="xl:col-span-7">
          <CardHeader>
            <CardTitle>Synthetic slot model — chronological 60 / 15 / 15 day evaluation</CardTitle>
          </CardHeader>
          <CardContent className="p-0">
            <div className="overflow-x-auto">
              <table className="w-full text-xs">
                <thead className="bg-slate-50 border-b border-slate-200 text-slate-600">
                  <tr>
                    <th className="px-3 py-2 text-left">Split</th>
                    <th className="px-3 py-2 text-right">n</th>
                    <th className="px-3 py-2 text-right">Prevalence</th>
                    <th className="px-3 py-2 text-right">Precision</th>
                    <th className="px-3 py-2 text-right">Recall</th>
                    <th className="px-3 py-2 text-right">AP</th>
                    <th className="px-3 py-2 text-right">Brier (vs Base)</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-100">
                  {(data?.model_evaluations ?? []).map((ev) => (
                    <tr key={ev.split}>
                      <td className="px-3 py-2 font-medium">
                        {ev.split}
                        <div className="text-[11px] text-slate-400">{ev.date_range}</div>
                      </td>
                      <td className="px-3 py-2 text-right tabular-nums">{ev.sample_size}</td>
                      <td className="px-3 py-2 text-right tabular-nums">
                        {(ev.failure_prevalence * 100).toFixed(1)}%
                      </td>
                      <td className="px-3 py-2 text-right tabular-nums">
                        {ev.precision !== null ? ev.precision.toFixed(3) : "Undefined"}
                      </td>
                      <td className="px-3 py-2 text-right tabular-nums">
                        {ev.recall !== null ? ev.recall.toFixed(3) : "Undefined"}
                      </td>
                      <td className="px-3 py-2 text-right tabular-nums">
                        {ev.average_precision !== null ? ev.average_precision.toFixed(3) : "—"}
                      </td>
                      <td className="px-3 py-2 text-right tabular-nums font-medium text-teal-700">
                        {ev.brier_score?.toFixed(4)} (vs {ev.baseline_brier_score?.toFixed(4)})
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
            <CardTitle>Untouched 15-Day Test Calibration (%)</CardTitle>
          </CardHeader>
          <CardContent>
            <div className="h-[220px] w-full">
              <ResponsiveContainer width="100%" height="100%">
                <LineChart data={calData}>
                  <CartesianGrid strokeDasharray="3 3" stroke="#E2E8F0" />
                  <XAxis dataKey="band" tick={{ fontSize: 11 }} />
                  <YAxis unit="%" tick={{ fontSize: 11 }} />
                  <Tooltip />
                  <Legend wrapperStyle={{ fontSize: 11 }} />
                  <Line type="monotone" dataKey="Predicted" stroke="#0F4C81" strokeWidth={2} isAnimationActive={false} />
                  <Line type="monotone" dataKey="Observed" stroke="#0D7A6F" strokeWidth={2} isAnimationActive={false} />
                  <Line
                    type="monotone"
                    dataKey="Baseline"
                    stroke="#94A3B8"
                    strokeDasharray="4 4"
                    isAnimationActive={false}
                  />
                </LineChart>
              </ResponsiveContainer>
            </div>
          </CardContent>
        </Card>
      </div>

      {/* 30-Seed Statistical Benchmark */}
      <Card>
        <CardHeader>
          <CardTitle>30-Seed Statistical Benchmark (60 Orders, 4 Riders, Active-Route Payment)</CardTitle>
        </CardHeader>
        <CardContent className="p-0">
          <div className="overflow-x-auto">
            <table className="w-full text-xs">
              <thead className="bg-slate-50 border-b border-slate-200 text-slate-600">
                <tr>
                  <th className="px-3 py-2 text-left">Method</th>
                  <th className="px-3 py-2 text-right">Mean ± SD (₹)</th>
                  <th className="px-3 py-2 text-right">95% CI (₹)</th>
                  <th className="px-3 py-2 text-right">Dist (km)</th>
                  <th className="px-3 py-2 text-right">Paid (min)</th>
                  <th className="px-3 py-2 text-right">Exp Fail</th>
                  <th className="px-3 py-2 text-right">Runtime (ms)</th>
                  <th className="px-3 py-2 text-right">Complete</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {(data?.bench_30_seed ?? []).map((row) => (
                  <tr key={String(row.method)} className="hover:bg-slate-50">
                    <td className="px-3 py-2 font-medium text-slate-900">{row.method}</td>
                    <td className="px-3 py-2 text-right tabular-nums">
                      {formatInr(Number(row.total_mean_rs))} ± {Number(row.std_rs).toFixed(1)}
                    </td>
                    <td className="px-3 py-2 text-right tabular-nums text-slate-600">
                      [{formatInr(Number(row.ci95_low_rs))}, {formatInr(Number(row.ci95_high_rs))}]
                    </td>
                    <td className="px-3 py-2 text-right tabular-nums">{row.km_mean}</td>
                    <td className="px-3 py-2 text-right tabular-nums">{row.paid_min_mean}</td>
                    <td className="px-3 py-2 text-right tabular-nums">{row.exp_fail_mean}</td>
                    <td className="px-3 py-2 text-right tabular-nums">{row.runtime_ms}</td>
                    <td className="px-3 py-2 text-right">{row.complete_batches}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </CardContent>
      </Card>

      {/* Scalability & Prevalence Scenarios */}
      <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
        <Card>
          <CardHeader>
            <CardTitle>Scalability (50 – 500 Orders, Proportional Fleet)</CardTitle>
          </CardHeader>
          <CardContent className="p-0">
            <table className="w-full text-xs">
              <thead className="bg-slate-50 border-b border-slate-200 text-slate-600">
                <tr>
                  <th className="px-3 py-2 text-left">Orders (Riders)</th>
                  <th className="px-3 py-2 text-right">S1 Cost (ms)</th>
                  <th className="px-3 py-2 text-right">Plan C Cost (ms)</th>
                  <th className="px-3 py-2 text-right">Plan D Cost (ms)</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {(data?.scalability ?? []).map((row) => (
                  <tr key={String(row.num_orders)}>
                    <td className="px-3 py-2 font-medium">
                      {row.num_orders} ({row.num_riders})
                    </td>
                    <td className="px-3 py-2 text-right tabular-nums">
                      {formatInr(Number(row.s1_rs))} ({row.s1_ms} ms)
                    </td>
                    <td className="px-3 py-2 text-right tabular-nums">
                      {formatInr(Number(row.plan_c_rs))} ({row.plan_c_ms} ms)
                    </td>
                    <td className="px-3 py-2 text-right font-semibold text-teal-700 tabular-nums">
                      {formatInr(Number(row.plan_d_rs))} ({row.plan_d_ms} ms)
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </CardContent>
        </Card>

        <Card>
          <CardHeader>
            <CardTitle>Calibrated Failure Prevalence Scenarios (10% – 40%)</CardTitle>
          </CardHeader>
          <CardContent className="p-0">
            <table className="w-full text-xs">
              <thead className="bg-slate-50 border-b border-slate-200 text-slate-600">
                <tr>
                  <th className="px-3 py-2 text-left">Target (Achieved)</th>
                  <th className="px-3 py-2 text-right">Test Brier (Base)</th>
                  <th className="px-3 py-2 text-right">S1 → D / Order</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {(data?.prevalence_scenarios ?? []).map((row) => (
                  <tr key={String(row.target_pct)}>
                    <td className="px-3 py-2 font-medium">
                      {row.target_pct}% ({row.achieved_pct}%)
                    </td>
                    <td className="px-3 py-2 text-right tabular-nums">
                      {row.test_brier} ({row.baseline_brier})
                    </td>
                    <td className="px-3 py-2 text-right font-semibold text-teal-700 tabular-nums">
                      {formatInr(Number(row.saving_s1_d_per_order))}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </CardContent>
        </Card>
      </div>

      {/* Sensitivity & Assumptions */}
      <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
        <Card>
          <CardHeader>
            <CardTitle>Parameter Sensitivity Analysis (Seed 42)</CardTitle>
          </CardHeader>
          <CardContent className="p-0">
            <div className="max-h-72 overflow-y-auto">
              <table className="w-full text-xs">
                <thead className="bg-slate-50 border-b border-slate-200 text-slate-600 sticky top-0">
                  <tr>
                    <th className="px-3 py-2 text-left">Dimension</th>
                    <th className="px-3 py-2 text-left">Setting</th>
                    <th className="px-3 py-2 text-right">S1 (₹)</th>
                    <th className="px-3 py-2 text-right">D (₹)</th>
                    <th className="px-3 py-2 text-right">S1→D / Ord</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-100">
                  {(data?.sensitivity ?? []).map((row, idx) => (
                    <tr key={idx}>
                      <td className="px-3 py-1.5 text-slate-600">{row.dimension}</td>
                      <td className="px-3 py-1.5 font-medium">{row.setting}</td>
                      <td className="px-3 py-1.5 text-right tabular-nums">
                        {formatInr(Number(row.s1_rs))}
                      </td>
                      <td className="px-3 py-1.5 text-right tabular-nums">
                        {formatInr(Number(row.plan_d_rs))}
                      </td>
                      <td className="px-3 py-1.5 text-right font-semibold text-teal-700 tabular-nums">
                        {formatInr(Number(row.saving_s1_d_per_order))}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </CardContent>
        </Card>

        <Card>
          <CardHeader>
            <CardTitle>Data Assumptions &amp; Operational Limitations</CardTitle>
          </CardHeader>
          <CardContent>
            <ul className="space-y-2 text-xs text-slate-700 list-disc pl-4">
              {(data?.assumptions_and_limitations ?? []).map((item, idx) => (
                <li key={idx}>{item}</li>
              ))}
            </ul>
          </CardContent>
        </Card>
      </div>
    </div>
  );
}
