"use client";

import React, { useState } from "react";
import Link from "next/link";
import { CheckCircle2, XCircle, Clock, MapPin } from "lucide-react";
import {
  useInvalidateAllRaahi,
  useRiderAssignments,
  useRiderOutcomes,
  useHealth,
} from "@/hooks/useRaahi";
import { api, ApiError } from "@/lib/api";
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
  const [selectedReason, setSelectedReason] = useState<Record<string, string>>({});
  const [busyOid, setBusyOid] = useState<string | null>(null);
  const [feedback, setFeedback] = useState<{ type: "ok" | "err"; text: string } | null>(null);

  const { data: assignments } = useRiderAssignments("D", "all");
  const { data: outcomes } = useRiderOutcomes();
  const { data: health } = useHealth();
  const realGpsBatch = Boolean(health?.gps_available && health?.dataset_kind === "custom");
  const invalidate = useInvalidateAllRaahi();

  const riders = assignments?.riders ?? [];
  const activeRider = riders.find((r) => r.rider_id === selectedRiderId) ?? riders[0];

  const handleRecord = async (
    orderId: string,
    riderId: string,
    status: "delivered" | "failed"
  ) => {
    if (realGpsBatch) {
      setFeedback({ type: "err", text: "Use the authenticated real GPS rider view for this batch." });
      return;
    }
    setBusyOid(orderId);
    setFeedback(null);
    try {
      const reason = status === "failed" ? selectedReason[orderId] || FAILURE_REASONS[0] : "";
      const res = await api.recordRiderOutcome({
        order_id: orderId,
        rider_id: riderId,
        status,
        failure_reason: reason,
      });
      setFeedback({ type: "ok", text: res.message });
      await invalidate();
    } catch (err) {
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

  return (
    <div className="space-y-4 max-w-2xl mx-auto">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <h1 className="text-xl font-semibold text-slate-900">Rider Handover Manifest</h1>
          <p className="text-xs text-slate-500 mt-0.5">
            Mobile-first delivery list · Isolated per-parcel outcomes · Maximum 1 retry per failed parcel.
          </p>
        </div>
        {health?.gps_available && <Link href="/rider/gps" className="text-sm font-medium text-teal-700 underline">
          Open authenticated real GPS rider view
        </Link>}
        <select
          value={activeRider?.rider_id ?? selectedRiderId}
          onChange={(e) => setSelectedRiderId(e.target.value)}
          className="h-9 rounded-md border border-slate-300 bg-white px-3 text-sm font-medium"
          aria-label="Select Rider"
        >
          {riders.map((r) => (
            <option key={r.rider_id} value={r.rider_id}>
              {r.rider_id} ({r.stops.length} stops · {r.distance_km} km)
            </option>
          ))}
        </select>
      </div>
      {realGpsBatch && <p className="rounded border border-amber-200 bg-amber-50 p-3 text-xs text-amber-900">
        This legacy manifest is read-only for a real GPS batch. Use the authenticated rider view to report outcomes.
      </p>}

      {/* Actuals Summary (strictly separate from predicted savings) */}
      <Card className="p-3 bg-slate-50">
        <div className="grid grid-cols-2 sm:grid-cols-4 gap-3 text-xs">
          <div>
            <div className="text-slate-500">Completed</div>
            <div className="text-base font-semibold text-slate-900">
              {outcomes?.actuals.completed_orders ?? 0} / {outcomes?.actuals.total_orders ?? 0}
            </div>
          </div>
          <div>
            <div className="text-slate-500">Outstanding</div>
            <div className="text-base font-semibold text-slate-900">
              {outcomes?.actuals.outstanding_orders ?? 0}
            </div>
          </div>
          <div>
            <div className="text-slate-500">1st Attempt Fails</div>
            <div className="text-base font-semibold text-amber-700">
              {outcomes?.actuals.failed_first_attempts ?? 0}
            </div>
          </div>
          <div>
            <div className="text-slate-500">Closed Actual / Order</div>
            <div className="text-base font-semibold text-teal-700">
              {outcomes?.actuals.is_closed_batch
                ? formatInr(outcomes.actuals.actual_cost_per_completed_order_rs)
                : "Batch Open"}
            </div>
          </div>
        </div>
      </Card>

      {feedback && (
        <div
          className={`rounded-md border px-3 py-2 text-xs font-medium ${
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
        <Card className="p-3 border-teal-200 bg-teal-50/40">
          <div className="text-[11px] font-semibold uppercase tracking-wide text-teal-800">
            Current Stop
          </div>
          {currentStop ? (
            <div className="mt-1">
              <div className="text-sm font-semibold text-slate-900">
                #{currentStop.sequence} · Gate {currentStop.entrance_id}
              </div>
              <div className="text-xs text-slate-600">
                ETA {currentStop.service_start_ist}–{currentStop.service_end_ist} IST ·{" "}
                {currentStop.order_ids.length} parcel(s)
              </div>
            </div>
          ) : (
            <div className="mt-1 text-xs text-slate-600">All stops closed for {activeRider?.rider_id}.</div>
          )}
        </Card>

        <Card className="p-3">
          <div className="text-[11px] font-semibold uppercase tracking-wide text-slate-500">
            Next Stop ({remainingStops.length} remaining)
          </div>
          {nextStop ? (
            <div className="mt-1">
              <div className="text-sm font-semibold text-slate-900">
                #{nextStop.sequence} · Gate {nextStop.entrance_id}
              </div>
              <div className="text-xs text-slate-600">
                ETA {nextStop.service_start_ist}–{nextStop.service_end_ist} IST ·{" "}
                {nextStop.order_ids.length} parcel(s)
              </div>
            </div>
          ) : (
            <div className="mt-1 text-xs text-slate-500">
              Return to depot by {activeRider?.return_ist ?? "18:00"} IST.
            </div>
          )}
        </Card>
      </div>

      {/* Ordered Delivery Sequence */}
      <div className="space-y-3">
        {stops.map((stop) => (
          <Card key={stop.visit_id}>
            <CardHeader className="py-2.5 px-3.5 flex flex-row items-center justify-between">
              <div className="flex items-center gap-2">
                <Badge variant="navy">Stop {stop.sequence}</Badge>
                <span className="text-sm font-semibold text-slate-900 flex items-center gap-1">
                  <MapPin className="h-3.5 w-3.5 text-slate-400" />
                  Gate {stop.entrance_id}
                </span>
              </div>
              <span className="text-xs text-slate-600 flex items-center gap-1">
                <Clock className="h-3.5 w-3.5 text-slate-400" />
                {stop.service_start_ist}–{stop.service_end_ist} IST
              </span>
            </CardHeader>
            <CardContent className="p-3 space-y-2.5">
              {stop.parcels.length > 1 && (
                <div className="text-[11px] text-teal-800 bg-teal-50 rounded px-2 py-1">
                  Shared entrance ({stop.parcels.length} parcels · {stop.visit_weight_g} g). Handover statuses are recorded individually.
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
                    className="rounded-md border border-slate-200 p-2.5 space-y-2"
                  >
                    <div className="flex items-center justify-between gap-2">
                      <div>
                        <span className="text-sm font-semibold text-slate-900">{parcel.order_id}</span>
                        <span className="ml-2 text-xs text-slate-500">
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
                          ? "Closed Failed"
                          : isRetry
                          ? "1st Failed (1 Retry Left)"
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
                      <div className="flex flex-col sm:flex-row gap-2 pt-1">
                        <Button
                          size="sm"
                          variant="primary"
                          disabled={realGpsBatch || busyOid === parcel.order_id}
                          onClick={() =>
                            handleRecord(parcel.order_id, activeRider.rider_id, "delivered")
                          }
                          className="flex-1"
                        >
                          <CheckCircle2 className="h-3.5 w-3.5" />
                          {isRetry ? "Mark Retry Delivered" : "Mark Delivered"}
                        </Button>
                        <select
                          value={selectedReason[parcel.order_id] || FAILURE_REASONS[0]}
                          onChange={(e) =>
                            setSelectedReason((prev) => ({
                              ...prev,
                              [parcel.order_id]: e.target.value,
                            }))
                          }
                          className="h-8 rounded-md border border-slate-300 bg-white px-2 text-xs flex-1"
                        >
                          {FAILURE_REASONS.map((r) => (
                            <option key={r} value={r}>
                              {r}
                            </option>
                          ))}
                        </select>
                        <Button
                          size="sm"
                          variant="danger"
                          disabled={realGpsBatch || busyOid === parcel.order_id}
                          onClick={() =>
                            handleRecord(parcel.order_id, activeRider.rider_id, "failed")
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
