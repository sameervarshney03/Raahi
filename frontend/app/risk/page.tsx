"use client";

import React, { useState } from "react";
import {
  BarChart,
  Bar,
  XAxis,
  YAxis,
  CartesianGrid,
  Tooltip,
  ResponsiveContainer,
} from "recharts";
import { ShieldAlert, RotateCcw, CheckCircle2 } from "lucide-react";
import {
  useInvalidateAllRaahi,
  useRiskPredictions,
  useSnapshots,
} from "@/hooks/useRaahi";
import { api, ApiError } from "@/lib/api";
import { parseWindow, preventionAction, windowError } from "@/lib/prevention";
import { formatInr } from "@/lib/utils";
import {
  Badge,
  Button,
  Card,
  CardContent,
  CardHeader,
  CardTitle,
} from "@/components/ui/primitives";

export default function FailurePredictionPage() {
  const { data: risk } = useRiskPredictions("D");
  const { data: snapshots } = useSnapshots();
  const invalidate = useInvalidateAllRaahi();

  const [selectedOrderId, setSelectedOrderId] = useState<string>("");
  const [filter, setFilter] = useState("All");
  const [draft, setDraft] = useState<{ key: string; start: string; end: string } | null>(null);
  const form = React.useRef<HTMLFormElement>(null);
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState<{ type: "ok" | "err"; text: string } | null>(null);

  const queue = risk?.review_queue ?? [];
  const actions = ["Confirm availability", "Manual review", "Confirmed"];
  const visible = queue.filter(row => filter === "All" || preventionAction(row) === filter);
  const selected = risk?.parcel_scores.find(row => row.order_id === selectedOrderId);
  const activeOid = selected?.order_id || queue.find(row => preventionAction(row) === actions[0])?.order_id
    || queue[0]?.order_id || risk?.parcel_scores[0]?.order_id || "";
  const parcel = risk?.parcel_scores.find(row => row.order_id === activeOid);
  const candidate = queue.find(row => row.order_id === activeOid);
  const ready = candidate && preventionAction(candidate) === "Confirm availability";
  const promised = parcel?.promised_window_ist ?? "";
  const suggested = ready ? candidate.suggested_window_ist : "";
  const key = JSON.stringify([activeOid, promised, suggested, parcel?.entrance_id, parcel?.confirmed]);
  const defaults = parseWindow(suggested);
  const confStart = draft?.key === key ? draft.start : defaults?.[0] ?? "";
  const confEnd = draft?.key === key ? draft.end : defaults?.[1] ?? "";
  const errorText = windowError(confStart, confEnd, promised);

  const chooseOrder = (oid: string) => {
    setSelectedOrderId(oid);
    setDraft(null);
    setMsg(null);
    form.current?.scrollIntoView({ block: "center" });
  };

  const handleConfirm = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!activeOid || errorText || busy) return;
    setBusy(true);
    setMsg(null);
    try {
      const res = await api.confirmAvailability(activeOid, confStart, confEnd);
      setMsg({
        type: "ok",
        text: `Confirmed ${res.order_id} (${res.confirmed_start_ist}–${res.confirmed_end_ist} IST) & saved snapshot v${res.version_num}.`,
      });
      setDraft(null);
      await invalidate();
    } catch (err) {
      setMsg({
        type: "err",
        text: err instanceof ApiError ? err.message : "Failed to confirm slot.",
      });
    } finally {
      setBusy(false);
    }
  };

  const handleRestore = async (snapId: string) => {
    setBusy(true);
    setMsg(null);
    try {
      const res = await api.restoreSnapshot(snapId);
      setMsg({
        type: "ok",
        text: `Restored snapshot v${res.restored_version} (saved as v${res.new_version_num}).`,
      });
      setDraft(null);
      await invalidate();
    } catch (err) {
      setMsg({
        type: "err",
        text: err instanceof ApiError ? err.message : "Snapshot restore failed.",
      });
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-xl font-semibold text-slate-900">First-Attempt Failure Prediction</h1>
          <p className="text-xs text-slate-500 mt-0.5">
            Model: <code className="font-mono">{risk?.model_version ?? "loading"}</code> · Review
            threshold: {Math.round((risk?.review_threshold ?? 0.4) * 100)}% · Descriptive logistic
            associations (orders are never auto-cancelled).
          </p>
        </div>
        <div className="flex items-center gap-2">
          <Badge variant="amber">
            <ShieldAlert className="h-3 w-3" /> {risk?.high_risk_count ?? 0} High-Risk Parcels
          </Badge>
          <Badge variant="neutral">Expected Failures: {risk?.expected_failures ?? 0}</Badge>
        </div>
      </div>

      {msg && (
        <div
          className={`rounded-md border px-4 py-2.5 text-sm flex items-center gap-2 ${
            msg.type === "ok"
              ? "border-teal-200 bg-teal-50 text-teal-900"
              : "border-red-200 bg-red-50 text-red-800"
          }`}
        >
          <CheckCircle2 className="h-4 w-4 shrink-0" />
          <span>{msg.text}</span>
        </div>
      )}

      <div className="grid grid-cols-1 xl:grid-cols-12 gap-4">
        {/* Risk Distribution Chart */}
        <Card className="xl:col-span-5">
          <CardHeader>
            <CardTitle>Risk Probability Distribution (Plan D ETAs)</CardTitle>
          </CardHeader>
          <CardContent>
            <div className="h-[250px] w-full">
              <ResponsiveContainer width="100%" height="100%">
                <BarChart data={risk?.distribution ?? []}>
                  <CartesianGrid strokeDasharray="3 3" stroke="#E2E8F0" />
                  <XAxis dataKey="band" tick={{ fontSize: 12 }} />
                  <YAxis allowDecimals={false} tick={{ fontSize: 11 }} />
                  <Tooltip />
                  <Bar dataKey="count" fill="#0F4C81" radius={[4, 4, 0, 0]} isAnimationActive={false} />
                </BarChart>
              </ResponsiveContainer>
            </div>
          </CardContent>
        </Card>

        {/* Simulated Confirmation + Snapshot Undo */}
        <Card className="xl:col-span-7">
          <CardHeader>
            <CardTitle>Simulated Customer Confirmation &amp; Snapshot Undo</CardTitle>
          </CardHeader>
          <CardContent className="grid grid-cols-1 md:grid-cols-2 gap-4">
            <form ref={form} onSubmit={handleConfirm} className="space-y-3">
              <div>
                <label className="block text-xs font-medium text-slate-600 mb-1">Order ID</label>
                <select
                  value={activeOid}
                  disabled={busy} onChange={(e) => chooseOrder(e.target.value)}
                  className="w-full h-9 rounded-md border border-slate-300 bg-white px-2.5 text-sm"
                >
                  {(risk?.parcel_scores ?? []).map((p) => (
                    <option key={p.order_id} value={p.order_id}>
                      {p.order_id} ({p.entrance_id}) · {(p.failure_prob * 100).toFixed(1)}% ({p.promised_window_ist})
                    </option>
                  ))}
                </select>
              </div>
              {parcel && <div className="rounded-md bg-slate-50 p-3 text-xs space-y-1">
                <strong>{parcel.confirmed ? "Previously confirmed" : ready ? "Check availability before replanning" : "Manual confirmation"}</strong>
                <p>Promised {promised} IST. {candidate?.fit_reason}</p>
                {ready && <p>Suggested {suggested} IST. Estimated failure risk drops by {((candidate.current_prob - candidate.suggested_prob) * 100).toFixed(1)} percentage points.</p>}
                {!ready && <p>Enter the time agreed with the customer. No alternative has been preselected.</p>}
                {parcel.payment.toLowerCase() === "cod" && <p>Confirm that payment will be ready on arrival.</p>}
              </div>}
              <div className="grid grid-cols-2 gap-2">
                <div>
                  <label className="block text-xs font-medium text-slate-600 mb-1">
                    Confirmed Start (IST)
                  </label>
                  <input
                    type="text"
                    value={confStart}
                    onChange={(e) => setDraft({ key, start: e.target.value, end: confEnd })}
                    placeholder="16:00"
                    className="w-full h-9 rounded-md border border-slate-300 px-2.5 text-sm font-mono"
                  />
                </div>
                <div>
                  <label className="block text-xs font-medium text-slate-600 mb-1">
                    Confirmed End (IST)
                  </label>
                  <input
                    type="text"
                    value={confEnd}
                    onChange={(e) => setDraft({ key, start: confStart, end: e.target.value })}
                    placeholder="18:00"
                    className="w-full h-9 rounded-md border border-slate-300 px-2.5 text-sm font-mono"
                  />
                </div>
              </div>
              {(confStart || confEnd) && errorText && <p role="alert" className="text-xs text-red-700">{errorText}</p>}
              <Button type="submit" variant="primary" size="md" disabled={busy || !activeOid || !!errorText} className="w-full">
                {busy ? "Replanning..." : "Confirm Availability & Replan All Stops"}
              </Button>
              <p className="text-[11px] text-slate-500">
                Requires non-empty intersection with the promised window; simulated contact cost is charged once per confirmed order.
              </p>
            </form>

            <div className="space-y-2">
              <div className="text-xs font-medium text-slate-700">Saved Snapshots (Restore / Undo)</div>
              <div className="max-h-48 overflow-y-auto space-y-1.5 pr-1">
                {(snapshots?.snapshots ?? []).map((s) => (
                  <div
                    key={s.snapshot_id}
                    className="flex items-center justify-between gap-2 rounded border border-slate-200 px-2.5 py-1.5 text-xs"
                  >
                    <div className="min-w-0">
                      <div className="font-medium text-slate-900 truncate">
                        v{s.version_num} · {s.trigger_reason}
                      </div>
                      <div className="text-[11px] text-slate-500">
                        Contacts: {s.contact_count} · {s.created_at_ist}
                      </div>
                    </div>
                    <Button
                      size="sm"
                      variant="outline"
                      disabled={busy || s.snapshot_id === snapshots?.active_snapshot_id}
                      onClick={() => handleRestore(s.snapshot_id)}
                    >
                      <RotateCcw className="h-3 w-3" />
                      Restore
                    </Button>
                  </div>
                ))}
              </div>
            </div>
          </CardContent>
        </Card>
      </div>

      {/* High-Risk Review Queue */}
      <Card>
        <CardHeader>
          <CardTitle>Failed delivery prevention</CardTitle>
          <div className="flex flex-wrap gap-2" aria-label="Filter prevention queue">
            {["All", ...actions].map(action => (
              <button type="button" key={action} aria-pressed={filter === action}
                className="rounded border px-3 py-2 text-xs aria-pressed:bg-teal-800 aria-pressed:text-white"
                onClick={() => setFilter(action)}>
                {action} ({action === "All" ? queue.length : queue.filter(row => preventionAction(row) === action).length})
              </button>
            ))}
          </div>
        </CardHeader>
        <CardContent className="p-0">
          <div className="overflow-x-auto">
            <table className="w-full text-xs">
              <thead className="bg-slate-50 border-b border-slate-200 text-slate-600">
                <tr>
                  <th className="px-3 py-2 text-left">Order</th>
                  <th className="px-3 py-2 text-left">ETA (Slot)</th>
                  <th className="px-3 py-2 text-right">Current P(fail)</th>
                  <th className="px-3 py-2 text-left">Suggested Action</th>
                  <th className="px-3 py-2 text-right">Alt P(fail)</th>
                  <th className="px-3 py-2 text-right">Avoidable Retry</th>
                  <th className="px-3 py-2 text-left">Feature Explanations</th>
                  <th className="px-3 py-2 text-left">Fit / Action</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {risk && !visible.length && <tr><td colSpan={8} className="p-4 text-slate-500">No orders in this category.</td></tr>}
                {visible.map((q) => (
                  <tr key={q.order_id} className="hover:bg-slate-50">
                    <td className="px-3 py-2 font-semibold text-slate-900">
                      {q.order_id} <span className="text-slate-400">({q.entrance_id})</span>
                    </td>
                    <td className="px-3 py-2">
                      {q.current_eta_ist} ({q.current_slot})
                    </td>
                    <td className="px-3 py-2 text-right font-semibold text-amber-700 tabular-nums">
                      {(q.current_prob * 100).toFixed(1)}%
                    </td>
                    <td className="px-3 py-2">
                      {q.suggested_slot ? (
                        <div className="min-w-40">
                          <span className="font-medium">
                            {q.confirmed ? "Keep confirmed time" : q.fit_status === "fits_route"
                              ? "Offer " + q.suggested_slot + " (" + q.suggested_window_ist + ")" : "Keep current route"}
                          </span>
                          {!!q.alternatives?.length && <details className="mt-1">
                            <summary className="cursor-pointer text-blue-800">Compare lower-risk slots</summary>
                            {q.alternatives.map(option => <div key={option.slot} className="mt-2 border-t pt-1">
                              <strong>{option.window} IST � {(option.probability * 100).toFixed(1)}% risk</strong>
                              <p>{option.reason}</p>
                            </div>)}
                          </details>}
                        </div>
                      ) : (
                        <span className="text-slate-400">No better slot</span>
                      )}
                    </td>
                    <td className="px-3 py-2 text-right tabular-nums">
                      {q.suggested_slot ? `${(q.suggested_prob * 100).toFixed(1)}%` : "—"}
                    </td>
                    <td className="px-3 py-2 text-right font-semibold text-teal-700 tabular-nums">
                      {formatInr(q.avoidable_retry_rs)}
                    </td>
                    <td className="px-3 py-2 text-slate-600 max-w-xs">
                      {q.top_factors.join("; ")}
                    </td>
                    <td className="px-3 py-2">
                      <p className="font-semibold">{preventionAction(q)}</p>
                      <p className="mb-2 min-w-44 text-slate-600">{q.fit_reason}</p>
                      <Button
                        size="sm"
                        variant="outline"
                        disabled={busy} onClick={() => chooseOrder(q.order_id)}
                      >
                        {preventionAction(q) === "Confirm availability" ? "Load suggestion" : "Review"}
                      </Button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </CardContent>
      </Card>

      {/* All Parcel Probabilities & Alternative Slot Probabilities */}
      <Card>
        <CardHeader>
          <CardTitle>All Parcel Slot Risk Scores (Morning / Afternoon / Evening)</CardTitle>
        </CardHeader>
        <CardContent className="p-0">
          <div className="overflow-x-auto max-h-96">
            <table className="w-full text-xs">
              <thead className="bg-slate-50 border-b border-slate-200 text-slate-600 sticky top-0">
                <tr>
                  <th className="px-3 py-2 text-left">Order</th>
                  <th className="px-3 py-2 text-left">Payment / Type</th>
                  <th className="px-3 py-2 text-left">ETA (Slot)</th>
                  <th className="px-3 py-2 text-right">Current P(fail)</th>
                  <th className="px-3 py-2 text-right">Morning</th>
                  <th className="px-3 py-2 text-right">Afternoon</th>
                  <th className="px-3 py-2 text-right">Evening</th>
                  <th className="px-3 py-2 text-left">Top Factors</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {(risk?.parcel_scores ?? []).map((p) => (
                  <tr key={p.order_id} className="hover:bg-slate-50">
                    <td className="px-3 py-1.5 font-medium">{p.order_id}</td>
                    <td className="px-3 py-1.5 text-slate-600">
                      {p.payment} · {p.address_type}
                    </td>
                    <td className="px-3 py-1.5">
                      {p.eta_ist} ({p.slot})
                    </td>
                    <td className="px-3 py-1.5 text-right font-semibold tabular-nums">
                      <Badge variant={p.high_risk ? "amber" : "neutral"}>
                        {(p.failure_prob * 100).toFixed(1)}%
                      </Badge>
                    </td>
                    <td className="px-3 py-1.5 text-right tabular-nums">
                      {((p.slot_probs.morning ?? 0) * 100).toFixed(1)}%
                    </td>
                    <td className="px-3 py-1.5 text-right tabular-nums">
                      {((p.slot_probs.afternoon ?? 0) * 100).toFixed(1)}%
                    </td>
                    <td className="px-3 py-1.5 text-right tabular-nums">
                      {((p.slot_probs.evening ?? 0) * 100).toFixed(1)}%
                    </td>
                    <td className="px-3 py-1.5 text-slate-600">{p.top_factors.join("; ")}</td>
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
