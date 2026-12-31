"use client";

import React, { useState } from "react";
import { ChevronDown, ChevronRight, Layers } from "lucide-react";
import { useConsolidation } from "@/hooks/useRaahi";
import {
  Badge,
  Card,
  CardContent,
  CardHeader,
  CardTitle,
  KpiCard,
} from "@/components/ui/primitives";

export default function ConsolidationPage() {
  const [planKey, setPlanKey] = useState("D");
  const [expanded, setExpanded] = useState<Record<string, boolean>>({ V_E17: true });
  const { data } = useConsolidation(planKey);

  const toggle = (vid: string) =>
    setExpanded((prev) => ({ ...prev, [vid]: !prev[vid] }));

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-xl font-semibold text-slate-900">
            Grouped deliveries
          </h1>
          <p className="text-xs text-slate-500 mt-0.5">
            Group orders at the same supplied entrance when their delivery times and rider capacity allow. Each parcel is still recorded individually.
          </p>
        </div>
        <select
          value={planKey}
          onChange={(e) => setPlanKey(e.target.value)}
          className="h-9 rounded-md border border-slate-300 bg-white px-2.5 text-sm"
        >
          <option value="D">Plan D · Risk-Aware Rescheduling</option>
          <option value="C">Plan C · PyVRP Grouped Visits</option>
        </select>
      </div>

      <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-3">
        <KpiCard
          label="Before Visits"
          value={`${data?.original_parcel_count ?? 0} singletons`}
          sub={`${data?.assigned_parcel_count ?? 0} assigned parcels`}
        />
        <KpiCard
          label="After Consolidation"
          value={`${data?.resulting_visits ?? 0} visits`}
          sub={`${data?.shared_visit_count ?? 0} multi-parcel gates`}
          tone="teal"
          icon={<Layers className="h-4 w-4" />}
        />
        <KpiCard
          label="Gate Entry Time Saved"
          value={`${data?.total_entry_saved_min ?? 0} min`}
          sub="3 min saved per merged parcel"
          tone="teal"
        />
        <KpiCard
          label="Rejected Merges"
          value={String(data?.rejected_merges.length ?? 0)}
          sub="Explicit capacity/window reasons"
          tone={(data?.rejected_merges.length ?? 0) > 0 ? "amber" : "default"}
        />
      </div>

      <Card>
        <CardHeader>
          <CardTitle>Delivery stops (expand to view orders)</CardTitle>
        </CardHeader>
        <CardContent className="p-0">
          <div className="overflow-x-auto">
            <table className="w-full text-xs">
              <thead className="bg-slate-50 border-b border-slate-200 text-slate-600">
                <tr>
                  <th className="px-3 py-2 text-left">Visit / Gate</th>
                  <th className="px-3 py-2 text-left">Rider · Scheduled (local time)</th>
                  <th className="px-3 py-2 text-right">Parcels</th>
                  <th className="px-3 py-2 text-left">Shared Window (local time)</th>
                  <th className="px-3 py-2 text-right">Service (vs Sep)</th>
                  <th className="px-3 py-2 text-right">Saved</th>
                  <th className="px-3 py-2 text-left">Rider Capacity Util.</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {(data?.groups ?? []).map((g) => {
                  const isOpen = Boolean(expanded[g.visit_id]);
                  return (
                    <React.Fragment key={g.visit_id}>
                      <tr
                        onClick={() => toggle(g.visit_id)}
                        className="cursor-pointer hover:bg-slate-50"
                      >
                        <td className="px-3 py-2 font-medium text-slate-900">
                          <span className="inline-flex items-center gap-1.5">
                            {isOpen ? (
                              <ChevronDown className="h-3.5 w-3.5 text-slate-400" />
                            ) : (
                              <ChevronRight className="h-3.5 w-3.5 text-slate-400" />
                            )}
                            <span>{g.visit_id}</span>
                            <Badge variant={g.is_shared ? "teal" : "neutral"}>
                              {g.entrance_id}
                            </Badge>
                          </span>
                        </td>
                        <td className="px-3 py-2 text-slate-700">
                          {g.rider_id} · {g.scheduled_ist}
                        </td>
                        <td className="px-3 py-2 text-right font-semibold tabular-nums">
                          {g.parcel_count}
                        </td>
                        <td className="px-3 py-2 tabular-nums">
                          {g.shared_window_ist} (start ≤ {g.latest_start_ist})
                        </td>
                        <td className="px-3 py-2 text-right tabular-nums">
                          {g.service_min}m (vs {g.separate_service_min}m)
                        </td>
                        <td className="px-3 py-2 text-right font-semibold text-teal-700 tabular-nums">
                          {g.entry_time_saved_min}m
                        </td>
                        <td className="px-3 py-2 w-44">
                          <div className="flex items-center gap-2">
                            <div className="flex-1 h-2 bg-slate-200 rounded-full overflow-hidden">
                              <div
                                className="h-full bg-teal-600"
                                style={{ width: `${Math.min(100, g.capacity_utilization_pct)}%` }}
                              />
                            </div>
                            <span className="tabular-nums text-[11px] text-slate-600">
                              {g.total_weight_g} g ({g.capacity_utilization_pct}%)
                            </span>
                          </div>
                        </td>
                      </tr>
                      {isOpen && (
                        <tr className="bg-slate-50/70">
                          <td colSpan={7} className="px-8 py-2.5">
                            <div className="text-[11px] font-medium text-slate-600 mb-1.5">
                              Individual parcels in {g.visit_id}:
                            </div>
                            <div className="grid grid-cols-1 md:grid-cols-3 gap-2">
                              {g.parcels.map((p) => (
                                <div
                                  key={p.order_id}
                                  className="rounded border border-slate-200 bg-white px-2.5 py-1.5 text-xs"
                                >
                                  <div className="font-semibold text-slate-900 flex justify-between">
                                    <span>{p.order_id}</span>
                                    <span>{p.weight_g} g</span>
                                  </div>
                                  <div className="text-[11px] text-slate-600 mt-0.5">
                                    {p.payment} · {p.address_type} · {p.promised_window_ist} local time
                                  </div>
                                  {p.confirmed_window_ist && (
                                    <div className="text-[11px] text-teal-700 font-medium">
                                      Confirmed: {p.confirmed_window_ist} local time
                                    </div>
                                  )}
                                </div>
                              ))}
                            </div>
                          </td>
                        </tr>
                      )}
                    </React.Fragment>
                  );
                })}
              </tbody>
            </table>
          </div>
        </CardContent>
      </Card>

      {(data?.rejected_merges.length ?? 0) > 0 && (
      <Card>
        <CardHeader>
          <CardTitle>Orders that could not be grouped</CardTitle>
        </CardHeader>
        <CardContent className="p-0">
          {(data?.rejected_merges.length ?? 0) === 0 ? (
            <p className="p-4 text-xs text-slate-500">
              No same-entrance merge candidates were rejected in Plan C.
            </p>
          ) : (
            <table className="w-full text-xs">
              <thead className="bg-slate-50 border-b border-slate-200 text-slate-600">
                <tr>
                  <th className="px-3 py-2 text-left">Order</th>
                  <th className="px-3 py-2 text-left">Entrance</th>
                  <th className="px-3 py-2 text-left">Candidate Group</th>
                  <th className="px-3 py-2 text-left">Reason Code</th>
                  <th className="px-3 py-2 text-left">Detail</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {(data?.rejected_merges ?? []).map((r, i) => (
                  <tr key={i}>
                    <td className="px-3 py-2 font-medium">{r.order_id}</td>
                    <td className="px-3 py-2">{r.entrance_id}</td>
                    <td className="px-3 py-2">{r.candidate_visit_id}</td>
                    <td className="px-3 py-2">
                      <Badge variant="amber">{r.reason_code}</Badge>
                    </td>
                    <td className="px-3 py-2 text-slate-600">{r.detail}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </CardContent>
      </Card>
      )}
    </div>
  );
}
