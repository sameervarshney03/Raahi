"use client";

import React, { useEffect, useState } from "react";
import { Play, RefreshCw, Search, WifiOff, CheckCircle2 } from "lucide-react";
import {
  useGeoAnalytics,
  useInvalidateAllRaahi,
  usePlansCompare,
  useRiderAssignments,
  useRouteGeometry,
  useScenarios,
} from "@/hooks/useRaahi";
import { api } from "@/lib/api";
import { formatInr, getRiderColor } from "@/lib/utils";
import type { GeoLayerType, JobStatus } from "@/types/raahi";
import { RouteMap } from "@/components/RouteMap";
import { reviewWorkload } from "@/lib/workload";
import {
  Badge,
  Button,
  Card,
  CardContent,
  CardHeader,
  CardTitle,
} from "@/components/ui/primitives";

export default function RoutePlannerPage() {
  const [planKey, setPlanKey] = useState<string>("D");
  const [selectedRider, setSelectedRider] = useState<string>("all");
  const [orderSearch, setOrderSearch] = useState<string>("");
  const [geoLayer, setGeoLayer] = useState<GeoLayerType>("none");
  const [minSampleSize, setMinSampleSize] = useState<number>(3);
  const [activeJob, setActiveJob] = useState<JobStatus | null>(null);
  const [replanning, setReplanning] = useState(false);

  const { data: scenarios } = useScenarios();
  const { data: geometry } = useRouteGeometry(planKey);
  const { data: assignments } = useRiderAssignments(planKey, selectedRider);
  const { data: compare } = usePlansCompare("S1");
  const { data: geoData } = useGeoAnalytics(planKey, selectedRider, minSampleSize);
  const invalidate = useInvalidateAllRaahi();

  // Poll active optimisation job
  useEffect(() => {
    if (!activeJob || activeJob.status === "completed" || activeJob.status === "failed") {
      return;
    }
    const timer = setInterval(async () => {
      try {
        const next = await api.jobStatus(activeJob.job_id);
        setActiveJob(next);
        if (next.status === "completed") {
          await invalidate();
        }
      } catch {
        clearInterval(timer);
      }
    }, 350);
    return () => clearInterval(timer);
  }, [activeJob, invalidate]);

  const handleOptimiseAsync = async () => {
    const job = await api.optimise(false, true);
    setActiveJob(job);
    if (job.status === "completed") {
      await invalidate();
    }
  };

  const handleReplanSync = async () => {
    setReplanning(true);
    try {
      const job = await api.replan(true);
      setActiveJob(job);
      await invalidate();
    } finally {
      setReplanning(false);
    }
  };

  const baselineRow = compare?.plans.find((p) => p.plan_key === "S1");
  const currentRow = compare?.plans.find((p) => p.plan_key === planKey);

  const workload = reviewWorkload(geometry?.routes ?? []);
  const q = orderSearch.trim().toUpperCase();

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-xl font-semibold text-slate-900">Route Planner</h1>
          <p className="text-xs text-slate-500 mt-0.5">
            Review delivery routes, arrival times, rider loads and estimated costs.
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <Button
            size="sm"
            variant="primary"
            onClick={handleOptimiseAsync}
            disabled={activeJob?.status === "running" || activeJob?.status === "queued"}
          >
            <Play className="h-3.5 w-3.5" />
            Optimise routes
          </Button>
          <Button size="sm" variant="outline" onClick={handleReplanSync} disabled={replanning}>
            <RefreshCw className={`h-3.5 w-3.5 ${replanning ? "animate-spin" : ""}`} />
            Refresh existing plan
          </Button>
          <a href={api.exportUrl("manifest", planKey)} download>
            <Button size="sm" variant="outline">Export Manifest CSV</Button>
          </a>
        </div>
      </div>

      {/* Job Progress Indicator */}
      {activeJob && (
        <Card className="p-3 bg-slate-50">
          <div className="flex items-center justify-between text-xs mb-1.5">
            <span className="font-medium text-slate-800">
              Job {activeJob.job_id}: {activeJob.stage}{" "}
              {activeJob.deduplicated ? "(deduplicated active job)" : ""}
            </span>
            <span className="tabular-nums font-semibold text-teal-700">
              {activeJob.progress_pct}% ({activeJob.status})
            </span>
          </div>
          <div className="w-full h-2 rounded-full bg-slate-200 overflow-hidden">
            <div
              className="h-full bg-teal-700 transition-all duration-300"
              style={{ width: `${activeJob.progress_pct}%` }}
            />
          </div>
        </Card>
      )}

      {/* Offline / OSRM Indicator & Baseline Comparison Strip */}
      <div className="grid grid-cols-1 md:grid-cols-3 gap-3">
        <Card className="p-3">
          <div className="text-xs text-slate-500">Distance calculation</div>
          <div className="mt-1 flex items-center gap-2">
            {geometry?.routing_mode === "osrm_live" ? (
              <Badge variant="teal">
                <CheckCircle2 className="h-3 w-3" /> Road network (OSRM)
              </Badge>
            ) : geometry?.routing_mode === "osrm_cached" ? (
              <Badge variant="teal">
                <CheckCircle2 className="h-3 w-3" /> Saved road distances (OSRM)
              </Badge>
            ) : (
              <Badge variant="amber">
                <WifiOff className="h-3 w-3" />{" "}
                {geometry?.fallback_used
                  ? "OSRM Fallback -> Offline (Estimated)"
                  : "Offline Haversine (Estimated)"}
              </Badge>
            )}
          </div>
          <div className="mt-1 text-[11px] text-slate-500 truncate">
            {geometry?.fallback_reason || geometry?.matrix_source}
          </div>
          {geometry?.routing_mode?.startsWith("osrm_") && (
            <div className="mt-0.5 text-[10px] text-slate-500">
              Road estimates use typical road speeds, not real-time traffic. Traffic presets apply only to offline estimates.
            </div>
          )}
        </Card>

        <Card className="p-3">
          <div className="text-xs text-slate-500">Baseline (S1) vs Plan {planKey}</div>
          <div className="mt-1 text-sm font-semibold text-slate-900 tabular-nums">
            {formatInr(baselineRow?.expected_total_rs)} → {formatInr(currentRow?.expected_total_rs)}
          </div>
          <div className="text-[11px] text-teal-700 font-medium">
            {currentRow && currentRow.delta_vs_primary_rs != null && currentRow.km_saved_vs_primary != null
              ? `Δ ${formatInr(currentRow.delta_vs_primary_rs)} (${Math.abs(currentRow.km_saved_vs_primary).toFixed(2)} km ${currentRow.km_saved_vs_primary < 0 ? "extra" : "saved"})`
              : "—"}
          </div>
        </Card>

        <Card className="p-3">
          <div className="text-xs text-slate-500">Delivery coverage ({planKey})</div>
          <div className="mt-1 text-sm font-semibold text-slate-900">
            {currentRow?.assigned_count ?? 0} / {currentRow?.original_count ?? 0} parcels ·{" "}
            {currentRow?.visits ?? 0} visits
          </div>
          <div className="text-[11px] text-slate-500">
            Snapshot v{scenarios?.snapshot_version ?? 1} · {assignments?.status_note}
          </div>
        </Card>
      </div>

      {workload && (
        <Card>
          <CardHeader>
            <CardTitle>Rider workload review · Plan {planKey}</CardTitle>
          </CardHeader>
          <CardContent>
            {compare?.stale_plans && <p className="mb-2 text-xs text-amber-700">Plan is stale. Recalculate before using this review.</p>}
            <div className="grid grid-cols-2 gap-2 text-xs sm:grid-cols-4">
              <div className="rounded bg-slate-50 p-2">Mean route time <strong className="block text-base">{workload.averageMin.toFixed(1)} min</strong></div>
              <div className="rounded bg-slate-50 p-2">Longest route <strong className="block text-base">{workload.busiest ?? "None"}</strong></div>
              <div className="rounded bg-slate-50 p-2">Longest-shortest spread <strong className="block text-base">{workload.spreadMin.toFixed(1)} min</strong></div>
              <div className="rounded bg-slate-50 p-2">Riders without visits <strong className="block text-base">{workload.idleCount}</strong></div>
            </div>
            <div className="mt-3 overflow-x-auto">
              <table className="w-full text-xs">
                <thead className="text-left text-slate-500"><tr><th className="py-2">Rider</th><th>Route min</th><th>Visits</th><th>Parcels</th><th>Distance (km)</th><th>Peak load</th></tr></thead>
                <tbody>
                  {workload.rows.map(row => (
                    <tr key={row.rider_id} className="border-t border-slate-100">
                      <td className="py-2"><button type="button" className="font-semibold text-teal-700 underline" onClick={() => setSelectedRider(row.rider_id)}>{row.rider_id}</button></td>
                      <td>{row.paid_min.toFixed(1)}</td><td>{row.stop_count}</td><td>{row.parcel_count}</td><td>{row.distance_km.toFixed(1)}</td>
                      <td className={row.loadPct !== null && row.loadPct > 100 ? "font-semibold text-red-700" : ""}>{row.loadPct == null ? "Unknown" : row.loadPct.toFixed(0) + "%"}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            <p className="mt-2 text-xs text-slate-500">Review a rider by selecting their ID. Route time includes travel, waiting and service; it is not payroll. A spread alone does not justify transfers. Capacity, windows and custody still constrain replanning.</p>
          </CardContent>
        </Card>
      )}

      {/* Filters + Geographical Analytics Layer Controls */}
      <Card className="p-3">
        <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-5 gap-3">
          <div>
            <label className="block text-xs font-medium text-slate-600 mb-1">Plan Version</label>
            <select
              value={planKey}
              onChange={(e) => setPlanKey(e.target.value)}
              className="w-full h-9 rounded-md border border-slate-300 bg-white px-2.5 text-sm"
            >
              <option value="D">Plan D · Risk-Aware Rescheduling</option>
              <option value="C">Plan C · PyVRP Grouped Visits</option>
              <option value="B">Plan B · PyVRP Individual Visits</option>
              <option value="S1">Baseline S1 · Sequential Time NN</option>
              <option value="A">Plan A · Nearest Feasible Baseline</option>
            </select>
          </div>
          <div>
            <label className="block text-xs font-medium text-slate-600 mb-1">Filter Rider</label>
            <select
              value={selectedRider}
              onChange={(e) => setSelectedRider(e.target.value)}
              className="w-full h-9 rounded-md border border-slate-300 bg-white px-2.5 text-sm"
            >
              <option value="all">All Riders</option>
              {(geometry?.routes ?? []).map((r) => (
                <option key={r.rider_id} value={r.rider_id}>
                  {r.rider_id} ({r.parcel_count} parcels · {r.distance_km} km)
                </option>
              ))}
            </select>
          </div>
          <div>
            <label className="block text-xs font-medium text-slate-600 mb-1">
              Highlight Order / Entrance ID
            </label>
            <div className="relative">
              <Search className="h-4 w-4 text-slate-400 absolute left-2.5 top-2.5" />
              <input
                type="text"
                value={orderSearch}
                onChange={(e) => setOrderSearch(e.target.value)}
                placeholder="e.g. A101 or E17"
                className="w-full h-9 rounded-md border border-slate-300 bg-white pl-8 pr-3 text-sm"
              />
            </div>
          </div>
          <div>
            <label className="block text-xs font-medium text-slate-600 mb-1">
              Geographical Layer
            </label>
            <select
              aria-label="Geographical analytics layer"
              value={geoLayer}
              onChange={(e) => setGeoLayer(e.target.value as GeoLayerType)}
              className="w-full h-9 rounded-md border border-slate-300 bg-white px-2.5 text-sm"
            >
              <option value="none">Routes Only</option>
              <option value="order_density">Order Density Heatmap</option>
              <option value="predicted_risk">Predicted Failure Risk</option>
              <option value="observed_failures">Observed Failed Deliveries</option>
              <option value="consolidation">Consolidation Opportunities</option>
              <option value="reattempts">Reattempt Frequency</option>
              <option value="cost_density">Operational Cost Density</option>
            </select>
          </div>
          <div>
            <label className="block text-xs font-medium text-slate-600 mb-1">
              Min Sample Size (Observed)
            </label>
            <select
              aria-label="Min sample size"
              value={minSampleSize}
              onChange={(e) => setMinSampleSize(Number(e.target.value))}
              className="w-full h-9 rounded-md border border-slate-300 bg-white px-2.5 text-sm"
            >
              <option value={1}>n ≥ 1 (Unfiltered)</option>
              <option value={3}>n ≥ 3 (Recommended)</option>
              <option value={5}>n ≥ 5 (Strict)</option>
            </select>
          </div>
        </div>
      </Card>

      {/* Map + Stop Sequence Sidebar */}
      <div className="grid grid-cols-1 xl:grid-cols-12 gap-4">
        <div className="xl:col-span-7">
          <RouteMap
            geometry={geometry}
            assignments={assignments?.riders ?? []}
            selectedRider={selectedRider}
            highlightOrderId={orderSearch}
            heightClass="h-[520px]"
            geoData={geoData}
            geoLayer={geoLayer}
          />
        </div>

        <Card className="xl:col-span-5 flex flex-col max-h-[565px]">
          <CardHeader>
            <CardTitle>Delivery stops and rider loads</CardTitle>
          </CardHeader>
          <CardContent className="overflow-y-auto space-y-3 p-3">
            {(assignments?.riders ?? []).map((rider) => (
              <div key={rider.rider_id} className="rounded-md border border-slate-200 p-3 space-y-2">
                <div className="flex items-center justify-between">
                  <div className="flex items-center gap-2">
                    <span
                      className="h-3 w-3 rounded-full"
                      style={{ backgroundColor: getRiderColor(rider.rider_id) }}
                    />
                    <span className="text-sm font-semibold text-slate-900">{rider.rider_id}</span>
                    <span className="text-xs text-slate-500">
                      {rider.departure_ist}–{rider.return_ist} local time
                    </span>
                  </div>
                  <Badge variant={rider.is_feasible ? "teal" : "red"}>
                    {(rider.peak_load_g / 1000).toFixed(2)} / {(rider.capacity_g / 1000).toFixed(1)} kg
                  </Badge>
                </div>

                <div className="text-[11px] text-slate-500 flex flex-wrap gap-3">
                  <span>{rider.distance_km} km</span>
                  <span>Drive: {rider.driving_min}m (ret {rider.return_min}m)</span>
                  <span>Wait: {rider.wait_min}m</span>
                  <span>Svc: {rider.service_min}m</span>
                </div>

                <div className="space-y-1.5">
                  {rider.stops
                    .filter(
                      (s) =>
                        !q ||
                        s.entrance_id.toUpperCase().includes(q) ||
                        s.order_ids.some((o) => o.toUpperCase().includes(q))
                    )
                    .map((stop) => (
                      <div
                        key={stop.visit_id}
                        className="rounded border border-slate-100 bg-slate-50 px-2.5 py-1.5 text-xs flex items-center justify-between gap-2"
                      >
                        <div>
                          <div className="font-medium text-slate-900">
                            #{stop.sequence} Gate {stop.entrance_id}{" "}
                            <span className="text-slate-500 font-normal">
                              ({stop.service_start_ist}–{stop.service_end_ist})
                            </span>
                          </div>
                          <div className="text-[11px] text-slate-600">
                            {stop.order_ids.join(", ")} · {stop.visit_weight_g} g
                          </div>
                        </div>
                        {stop.entry_time_saved_min > 0 && (
                          <Badge variant="teal">-{stop.entry_time_saved_min}m gate</Badge>
                        )}
                      </div>
                    ))}
                </div>
              </div>
            ))}
          </CardContent>
        </Card>
      </div>

      {/* Geographical Analytics Area Summary */}
      {geoData && (
        <Card>
          <CardHeader className="flex flex-row flex-wrap items-center justify-between gap-2">
            <div>
              <CardTitle>Area-Level Geographical Analytics ({geoData.planning_date})</CardTitle>
              <p className="text-[11px] text-slate-500 mt-0.5">{geoData.note}</p>
            </div>
            <Badge variant="neutral">
              {geoData.data_origin} · Min Obs n ≥ {geoData.min_sample_size}
            </Badge>
          </CardHeader>
          <CardContent className="p-0 overflow-x-auto">
            <table className="w-full text-xs">
              <thead className="bg-slate-50 border-b border-slate-200 text-slate-600">
                <tr>
                  <th className="px-3 py-2 text-left">Sector / Area</th>
                  <th className="px-3 py-2 text-right">Entrances</th>
                  <th className="px-3 py-2 text-right">Orders</th>
                  <th className="px-3 py-2 text-right">Predicted Fail Risk</th>
                  <th className="px-3 py-2 text-right">Observed Outcomes</th>
                  <th className="px-3 py-2 text-right">Reattempts</th>
                  <th className="px-3 py-2 text-right">Gate Saved</th>
                  <th className="px-3 py-2 text-right">Allocated Cost</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100 tabular-nums">
                {geoData.sectors.map((sec) => (
                  <tr key={sec.sector}>
                    <td className="px-3 py-2 font-medium text-slate-900">{sec.sector}</td>
                    <td className="px-3 py-2 text-right">{sec.entrances}</td>
                    <td className="px-3 py-2 text-right">{sec.orders}</td>
                    <td className="px-3 py-2 text-right font-medium text-amber-700">
                      {(sec.avg_predicted_risk * 100).toFixed(1)}%
                    </td>
                    <td className="px-3 py-2 text-right">
                      {sec.observed_sample_sufficient && sec.observed_failure_rate !== null ? (
                        <span className="font-medium text-red-700">
                          {(sec.observed_failure_rate * 100).toFixed(1)}% ({sec.observed_failed}/{sec.observed_attempts})
                        </span>
                      ) : (
                        <span className="text-slate-400">
                          Insufficient sample ({sec.observed_attempts}/{geoData.min_sample_size})
                        </span>
                      )}
                    </td>
                    <td className="px-3 py-2 text-right">{sec.reattempt_count}</td>
                    <td className="px-3 py-2 text-right text-teal-700">{sec.consolidation_saved_min} min</td>
                    <td className="px-3 py-2 text-right font-medium">{formatInr(sec.total_cost_rs)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </CardContent>
        </Card>
      )}
    </div>
  );
}
