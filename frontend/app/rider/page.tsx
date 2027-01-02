"use client";

import React, { useState } from "react";
import Link from "next/link";
import { CheckCircle2, XCircle, Clock, MapPin } from "lucide-react";
import {
  useInvalidateAllRaahi,
  useRiderAssignments,
  useRiderOutcomes,
  useHealth,
  useSimState,
} from "@/hooks/useRaahi";
import { api, ApiError } from "@/lib/api";
import { RiderIncidents } from "@/components/RiderIncidents";
import { formatInr } from "@/lib/utils";
import {
  Badge,
  Button,
  Card,
  CardContent,
  CardHeader,
} from "@/components/ui/primitives";

const FAILURE_REASONS = [
  "Customer not available",
  "Phone unreachable / no response",
  "COD cash unavailable",
  "Gate / security entry denied",
  "Customer requested later slot",
  "Incomplete or unclear address",
];

export default function RiderViewPage() {
  const [selectedRiderId, setSelectedRiderId] = useState("R1");
  const [showAllStops, setShowAllStops] = useState(false);
  const [selectedReason, setSelectedReason] = useState<Record<string, string>>({});
  const [busyOid, setBusyOid] = useState<string | null>(null);
  const [feedback, setFeedback] = useState<{ type: "ok" | "err"; text: string } | null>(null);

  const { data: assignments } = useRiderAssignments("D", "all");
  const { data: outcomes } = useRiderOutcomes();
  const { data: health } = useHealth();
  const realGpsBatch = Boolean(health?.gps_available && health?.dataset_kind === "custom");
  const simulatedBatch = Boolean(health && health.dataset_kind !== "custom");
  const { data: sim } = useSimState(true, simulatedBatch);
  const planningReadOnly = simulatedBatch && (!sim || sim.planning_manifest_read_only !== false);
  const invalidate = useInvalidateAllRaahi();

  const riders = assignments?.riders ?? [];
  const activeRider = riders.find((r) => r.rider_id === selectedRiderId) ?? riders[0];

  const handleRecord = async (
    orderId: string,
    riderId: string,
    status: "delivered" | "failed",
    expectedAttempts: number
  ) => {
    if (busyOid || !assignments || assignments.stale_plans || planningReadOnly) return;
    if (realGpsBatch) {
      setFeedback({ type: "err", text: "Use the authenticated real GPS rider view for this batch." });
      return;
    }
    setBusyOid(orderId);
    setFeedback(null);
    try {
      const reason = status === "failed" ? selectedReason[orderId] || "" : "";
      const res = await api.recordRiderOutcome({
        batch_id: assignments.batch_id,
        snapshot_id: assignments.snapshot_id,
        expected_attempts: expectedAttempts,
        order_id: orderId,
        rider_id: riderId,
        status,
        failure_reason: reason,
      });
      setFeedback({ type: "ok", text: res.message });
      setSelectedReason(prev => ({...prev, [orderId]: ""}));
      await invalidate();
    } catch (err) {
      if (err instanceof ApiError && err.status === 409) await invalidate();
      setFeedback({
        type: "err",
        text: err instanceof ApiError ? err.message : "Could not record handover outcome.",
      });
    } finally {
      setBusyOid(null);
    }
  };

  // Identify current & next stops based on remaining pending parcels
  const stops = activeRider?.stops ?? [];
  const remainingStops = stops.filter((st) =>
    st.parcels.some(
      (p) =>
        p.delivery_status === "pending" ||
        (p.delivery_status === "failed" && p.attempts.length < 2)
    )
  );
  const currentStop = remainingStops[0];
  const nextStop = remainingStops[1];
  const allParcels = stops.flatMap(stop => stop.parcels);
  const delivered = allParcels.filter(p => p.delivery_status === "delivered").length;
  const closedFailed = allParcels.filter(p => p.delivery_status === "failed" && p.attempts.length >= 2).length;
  const outstanding = allParcels.length - delivered - closedFailed;
  const progress = allParcels.length ? Math.round((delivered + closedFailed) / allParcels.length * 100) : 0;
  const displayedStops = showAllStops ? stops : remainingStops;

  return (
    <div className="space-y-4 max-w-2xl mx-auto">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <h1 className="text-xl font-semibold text-slate-900">My deliveries</h1>
          <p className="text-xs text-slate-500 mt-0.5">
            Your delivery stops in order. One retry is available for each failed parcel.
          </p>
        </div>
        {health?.gps_available && <Link href="/rider/gps" className="text-sm font-medium text-teal-700 underline">
          Open authenticated real GPS rider view
        </Link>}
        <select
          value={activeRider?.rider_id ?? selectedRiderId}
          onChange={(e) => setSelectedRiderId(e.target.value)}
          className="min-h-11 w-full sm:w-auto rounded-lg border border-slate-300 bg-white px-3 text-sm font-medium"
          aria-label="Select Rider"
        >
          {riders.map((r) => (
            <option key={r.rider_id} value={r.rider_id}>
              {r.rider_id} ({r.stops.length} stops · {r.distance_km} km)
            </option>
          ))}
        </select>
      </div>
      {assignments?.stale_plans && <p role="status" className="rounded border border-amber-200 bg-amber-50 p-3 text-sm text-amber-900">The delivery plan needs refreshing. Wait for the dispatcher to optimise routes before recording outcomes.</p>}
      {realGpsBatch && <p className="rounded border border-amber-200 bg-amber-50 p-3 text-xs text-amber-900">
        This legacy manifest is read-only for a real GPS batch. Use the authenticated rider view to report outcomes.
      </p>}

      {activeRider && health?.dataset_kind !== "custom" && <RiderIncidents riderId={activeRider.rider_id} reasons={FAILURE_REASONS} />}
      {simulatedBatch && <div className="rounded-lg border bg-slate-50 p-3 text-sm">
        <h2 className="font-semibold">Original Plan D manifest · separate planning ledger</h2>
        <p>{planningReadOnly ? "Read-only during simulated execution. For updated routes and outcomes use the simulated current route and Live Operations. Reset the simulation to return to planning outcomes." : "Pre-dispatch planning outcomes only; not the live simulation ledger."}</p>
      </div>}
      {activeRider && <section aria-label="Selected rider progress" className="rounded-xl bg-slate-900 p-4 text-white">
        <div className="flex items-center justify-between gap-2">
          <div><p className="text-xs text-slate-300">Rider {activeRider.rider_id}</p><h2 className="text-lg font-semibold">Delivery progress</h2></div>
          <span className="text-lg font-semibold tabular-nums">{progress}%</span>
        </div>
        <div role="progressbar" aria-label="Parcels closed" aria-valuemin={0} aria-valuemax={100} aria-valuenow={progress} className="mt-3 h-2 rounded-full bg-slate-700 overflow-hidden">
          <div className="h-full rounded-full bg-teal-400" style={{width: progress + "%"}}/>
        </div>
        <div className="mt-4 grid grid-cols-3 gap-2 text-sm">
          <div><strong className="block text-xl">{delivered}<span className="text-sm text-slate-300">/{allParcels.length}</span></strong><span className="text-slate-300">Delivered</span></div>
          <div><strong className="block text-xl">{outstanding}</strong><span className="text-slate-300">Remaining</span></div>
          <div><strong className="block text-xl">{closedFailed}</strong><span className="text-slate-300">Failed</span></div>
        </div>
      </section>}
      <details className="rounded-lg border bg-white p-3 text-xs text-slate-600">
        <summary className="cursor-pointer font-medium">All riders: batch summary</summary>
        <div className="mt-3 grid grid-cols-2 gap-3 sm:grid-cols-4">
          <div>Completed <strong className="block">{outcomes?.actuals.completed_orders ?? "-"} / {outcomes?.actuals.total_orders ?? "-"}</strong></div>
          <div>Outstanding <strong className="block">{outcomes?.actuals.outstanding_orders ?? "-"}</strong></div>
          <div>First attempt failures <strong className="block">{outcomes?.actuals.failed_first_attempts ?? "-"}</strong></div>
          <div>Actual cost per completed order <strong className="block">{outcomes?.actuals.is_closed_batch ? formatInr(outcomes.actuals.actual_cost_per_completed_order_rs) : "Batch open"}</strong></div>
        </div>
      </details>

      {feedback && (
        <div
          role="status" aria-live="polite"
          className={`rounded-md border px-3 py-2 text-sm font-medium ${
            feedback.type === "ok"
              ? "border-teal-200 bg-teal-50 text-teal-900"
              : "border-red-200 bg-red-50 text-red-800"
          }`}
        >
          {feedback.text}
        </div>
      )}

      {/* Current & Next Stop Highlight */}
      <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
        <Card className="p-4 border-teal-300 bg-teal-50">
          <div className="text-[11px] font-semibold uppercase tracking-wide text-teal-800">
            Planned current stop
          </div>
          {currentStop ? (
            <div className="mt-1">
              <div className="text-sm font-semibold text-slate-900">
                #{currentStop.sequence} · Gate {currentStop.entrance_id}
              </div>
              <div className="text-xs text-slate-600">
                ETA {currentStop.service_start_ist}–{currentStop.service_end_ist} local time ·{" "}
                {currentStop.order_ids.length} parcel(s)
              </div>
            </div>
          ) : (
            <div className="mt-1 text-xs text-slate-600">All stops closed for {activeRider?.rider_id}.</div>
          )}
        </Card>

        <Card className="p-3">
          <div className="text-[11px] font-semibold uppercase tracking-wide text-slate-500">
            Planned next stop ({Math.max(0, remainingStops.length - 1)} after current)
          </div>
          {nextStop ? (
            <div className="mt-1">
              <div className="text-sm font-semibold text-slate-900">
                #{nextStop.sequence} · Gate {nextStop.entrance_id}
              </div>
              <div className="text-xs text-slate-600">
                ETA {nextStop.service_start_ist}–{nextStop.service_end_ist} local time ·{" "}
                {nextStop.order_ids.length} parcel(s)
              </div>
            </div>
          ) : (
            <div className="mt-1 text-xs text-slate-500">
              Return to depot by {activeRider?.return_ist ?? "18:00"} local time.
            </div>
          )}
        </Card>
      </div>

      <div className="flex flex-wrap items-center justify-between gap-2">
        <h2 className="font-semibold text-slate-900">Original delivery stops</h2>
        <div className="flex gap-1 rounded-lg border bg-white p-1">
          <button type="button" aria-pressed={!showAllStops} onClick={() => setShowAllStops(false)} className="rounded px-3 py-2 text-sm aria-pressed:bg-teal-700 aria-pressed:text-white">Remaining ({remainingStops.length})</button>
          <button type="button" aria-pressed={showAllStops} onClick={() => setShowAllStops(true)} className="rounded px-3 py-2 text-sm aria-pressed:bg-teal-700 aria-pressed:text-white">All ({stops.length})</button>
        </div>
      </div>
      {!displayedStops.length && <p className="rounded-lg border bg-white p-4 text-sm text-slate-600">{activeRider ? "No remaining stops for this rider." : "No rider assignments available yet."}</p>}
      <div className="space-y-3">
        {displayedStops.map((stop) => (
          <Card key={stop.visit_id} className={currentStop?.visit_id === stop.visit_id ? "border-teal-400 ring-1 ring-teal-200" : ""}>
            <CardHeader className="py-3 px-4 flex flex-row flex-wrap items-center justify-between gap-2">
              <div className="flex items-center gap-2">
                <Badge variant="navy">Stop {stop.sequence}</Badge>
                <span className="text-sm font-semibold text-slate-900 flex items-center gap-1">
                  <MapPin className="h-3.5 w-3.5 text-slate-400" />
                  Gate {stop.entrance_id}
                </span>
              </div>
              <span className="text-xs text-slate-600 flex items-center gap-1">
                <Clock className="h-3.5 w-3.5 text-slate-400" />
                {stop.service_start_ist}–{stop.service_end_ist} local time
              </span>
            </CardHeader>
            <CardContent className="p-3 space-y-2.5">
              {stop.parcels.length > 1 && (
                <div className="text-[11px] text-teal-800 bg-teal-50 rounded px-2 py-1">
                  Shared entrance ({stop.parcels.length} parcels · {stop.visit_weight_g} g). Mark each parcel separately.
                </div>
              )}

              {stop.parcels.map((parcel) => {
                const canAct =
                  parcel.delivery_status === "pending" ||
                  (parcel.delivery_status === "failed" && parcel.attempts.length < 2);
                const isRetry = parcel.attempts.length === 1 && parcel.delivery_status === "failed";

                return (
                  <div
                    key={parcel.order_id}
                    className="rounded-lg border border-slate-200 p-3 space-y-3"
                  >
                    <div className="flex items-center justify-between gap-2">
                      <div>
                        <span className="text-sm font-semibold text-slate-900">{parcel.order_id}</span>
                        <span className="block text-xs text-slate-500">
                          {parcel.weight_g} g · {parcel.payment} · {parcel.address_type}
                        </span>
                      </div>
                      <Badge
                        variant={
                          parcel.delivery_status === "delivered"
                            ? "teal"
                            : parcel.delivery_status === "failed"
                            ? "red"
                            : "neutral"
                        }
                      >
                        {parcel.delivery_status === "delivered"
                          ? "Delivered"
                          : parcel.attempts.length >= 2 && parcel.delivery_status === "failed"
                          ? "Failed - no retries"
                          : isRetry
                          ? "Retry available"
                          : "Pending"}
                      </Badge>
                    </div>

                    {parcel.attempts.length > 0 && (
                      <div className="text-[11px] text-slate-600 space-y-0.5 bg-slate-50 rounded p-1.5">
                        {parcel.attempts.map((att) => (
                          <div key={att.attempt_id}>
                            Attempt #{att.attempt_number}: <b>{att.status}</b>
                            {att.failure_reason ? ` — ${att.failure_reason}` : ""} ({att.recorded_at_ist})
                          </div>
                        ))}
                      </div>
                    )}

                    {canAct && (
                      <div className="grid grid-cols-1 gap-2 pt-1 sm:grid-cols-2">
                        <Button
                          size="sm"
                          variant="primary"
                          disabled={realGpsBatch || planningReadOnly || assignments?.stale_plans || busyOid !== null}
                          onClick={() =>
                            handleRecord(parcel.order_id, activeRider.rider_id, "delivered", parcel.attempts.length)
                          }
                          className="min-h-11 text-sm w-full sm:col-span-2"
                        >
                          <CheckCircle2 className="h-3.5 w-3.5" />
                          {isRetry ? "Mark Retry Delivered" : "Mark Delivered"}
                        </Button>
                        <select
                          value={selectedReason[parcel.order_id] || ""}
                          onChange={(e) =>
                            setSelectedReason((prev) => ({
                              ...prev,
                              [parcel.order_id]: e.target.value,
                            }))
                          }
                          aria-label={`Failure reason for ${parcel.order_id}`}
                          className="min-h-11 rounded-md border border-slate-300 bg-white px-2 text-sm w-full"
                        >
                          <option value="" disabled>Select failure reason</option>
                          {FAILURE_REASONS.map((r) => (
                            <option key={r} value={r}>
                              {r}
                            </option>
                          ))}
                        </select>
                        <Button
                          size="sm"
                          variant="danger"
                          className="min-h-11 text-sm w-full"
                          disabled={realGpsBatch || planningReadOnly || assignments?.stale_plans || busyOid !== null || !selectedReason[parcel.order_id]}
                          onClick={() =>
                            handleRecord(parcel.order_id, activeRider.rider_id, "failed", parcel.attempts.length)
                          }
                        >
                          <XCircle className="h-3.5 w-3.5" />
                          {isRetry ? "Mark Retry Failed" : "Mark Failed"}
                        </Button>
                      </div>
                    )}
                  </div>
                );
              })}
            </CardContent>
          </Card>
        ))}
      </div>
    </div>
  );
}
