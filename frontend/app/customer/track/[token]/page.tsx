"use client";

import React, { use, useRef, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import {
  CheckCircle2,
  Clock,
  MapPin,
  Package,
  ShieldCheck,
  Bell,
  AlertCircle,
} from "lucide-react";
import { api, ApiError } from "@/lib/api";
import { newestSimulationSnapshot } from "@/lib/simSnapshot";
import type { CustomerPortalView } from "@/types/raahi";
import { Badge, Button, Card, CardContent, CardHeader, CardTitle } from "@/components/ui/primitives";

export default function CustomerTrackPage({
  params,
}: {
  params: Promise<{ token: string }>;
}) {
  const { token } = use(params);
  const qc = useQueryClient();

  const { data: view, isLoading, isError, error, refetch } = useQuery({
    queryKey: ["customerTrack", token],
    queryFn: ({ signal }) => api.customerTrack(token, signal),
    refetchInterval: 3_000,
    retry: 1,
    structuralSharing: (oldData, newData) => newestSimulationSnapshot(
      oldData as CustomerPortalView | undefined, newData as CustomerPortalView
    ),
  });

  const [busy, setBusy] = useState(false);
  const [feedback, setFeedback] = useState<{ kind: "ok" | "err"; text: string } | null>(null);
  const [landmarkInput, setLandmarkInput] = useState("");
  const [selectedSlotKey, setSelectedSlotKey] = useState("");
  const actionInFlight = useRef(false);
  const slotKey = (slot: { start_ist: string; end_ist: string }) => slot.start_ist + "|" + slot.end_ist;

  const submitAction = async (payload: Parameters<typeof api.customerAction>[1]) => {
    if (actionInFlight.current) return;
    actionInFlight.current = true;
    setBusy(true);
    setFeedback(null);
    try {
      const res = await api.customerAction(token, payload);
      qc.setQueryData<CustomerPortalView>(["customerTrack", token],
        (previous) => newestSimulationSnapshot(previous, res.customer_view));
      setFeedback({ kind: "ok", text: res.message });
    } catch (err) {
      setFeedback({
        kind: "err",
        text: err instanceof ApiError ? err.message : "Could not update delivery preferences.",
      });
      void refetch();
    } finally {
      actionInFlight.current = false;
      setBusy(false);
    }
  };

  if (isLoading) {
    return (
      <div className="min-h-screen bg-slate-50 flex items-center justify-center p-6 text-sm text-slate-600">
        Loading your parcel tracking details...
      </div>
    );
  }

  const invalidLink = isError && error instanceof ApiError && [403, 404, 410].includes(error.status);
  if (!view || invalidLink) {
    return (
      <div className="min-h-screen bg-slate-50 flex items-center justify-center p-4">
        <Card className={`max-w-md w-full ${invalidLink ? "border-red-200" : "border-amber-200"}`}>
          <CardHeader>
            <CardTitle className={`${invalidLink ? "text-red-800" : "text-amber-800"} flex items-center gap-2`}>
              <AlertCircle className="h-4 w-4" /> {invalidLink ? "Tracking Link Unavailable" : "Tracking Temporarily Unavailable"}
            </CardTitle>
          </CardHeader>
          <CardContent className="text-sm text-slate-600 space-y-3">
            <p>{invalidLink
              ? (error as Error)?.message || "Invalid or expired tracking token."
              : "We could not reach the delivery service. Your tracking link may still be valid; please retry shortly."}</p>
            {!invalidLink && <Button size="sm" variant="outline" onClick={() => void refetch()}>Retry connection</Button>}
          </CardContent>
        </Card>
      </div>
    );
  }

  const chosenSlot = view.feasible_slots.find((slot) => slotKey(slot) === selectedSlotKey);

  return (
    <div className="min-h-screen bg-slate-50 text-slate-900">
      {/* Clean standalone customer header */}
      <header className="bg-[#0B1F3A] text-white py-4 px-4 sm:px-6 border-b border-slate-800">
        <div className="max-w-2xl mx-auto flex items-center justify-between gap-3">
          <div className="flex items-center gap-2.5">
            <div className="h-8 w-8 rounded-md bg-teal-600 flex items-center justify-center font-bold text-white">
              R
            </div>
            <div>
              <div className="text-sm font-semibold">Raahi Parcel Delivery Tracking</div>
              <div className="text-[11px] text-slate-300">
                Single-order tracking portal · {view.customer_alias}
              </div>
            </div>
          </div>
          <Badge variant="teal">{view.dataset_kind === "custom" ? "CUSTOM DATA DEMO" : view.dataset_kind === "amazon_augmented" ? "AMAZON AUGMENTED SIMULATION" : "SYNTHETIC DEMO"}</Badge>
        </div>
      </header>

      <main className="max-w-2xl mx-auto p-4 sm:p-6 space-y-4">
        {view.region && <p className="text-xs text-slate-600">{view.region.city} · Local schedule: {view.region.timezone}. {view.region.notice}</p>}
        {isError && <div role="alert" className="text-xs text-amber-800 bg-amber-50 rounded p-2 flex items-center justify-between gap-2">
          <span>Live tracking updates interrupted; showing the last confirmed status.</span>
          <Button size="sm" variant="outline" onClick={() => void refetch()}>Retry connection</Button>
        </div>}
        {feedback && (
          <div
            className={`rounded-md border px-4 py-3 text-xs flex items-center gap-2 ${
              feedback.kind === "ok"
                ? "border-teal-200 bg-teal-50 text-teal-900"
                : "border-red-200 bg-red-50 text-red-900"
            }`}
          >
            <CheckCircle2 className="h-4 w-4 shrink-0" />
            <span>{feedback.text}</span>
          </div>
        )}

        {/* Order Status Summary Card */}
        <Card>
          <CardHeader className="flex flex-row items-center justify-between gap-2">
            <div>
              <CardTitle className="flex items-center gap-2">
                <Package className="h-4 w-4 text-teal-700" /> Order {view.order_id}
              </CardTitle>
              <p className="text-xs text-slate-500 mt-0.5">
                Gate {view.entrance_id} · {view.weight_g.toLocaleString("en-IN")} g · {view.payment}
              </p>
            </div>
            <Badge
              variant={
                view.delivery_status === "delivered"
                  ? "teal"
                  : view.delivery_status === "failed" || view.delivery_status === "cancelled"
                  ? "red"
                  : "amber"
              }
            >
              {view.delivery_status.toUpperCase()}
            </Badge>
          </CardHeader>
          <CardContent className="grid grid-cols-1 sm:grid-cols-2 gap-3 text-xs">
            <div className="rounded-md bg-slate-50 border border-slate-200 p-3">
              <div className="text-slate-500 flex items-center gap-1">
                <Clock className="h-3.5 w-3.5" /> Expected Delivery ETA Window
              </div>
              <div className="text-base font-semibold text-slate-900 mt-1">{view.eta_window_ist}</div>
              <div className="text-[11px] text-slate-500 mt-0.5">
                Scheduled arrival: {view.exact_eta_ist}
              </div>
            </div>

            <div className="rounded-md bg-slate-50 border border-slate-200 p-3">
              <div className="text-slate-500">Customer Availability Window</div>
              <div className="text-sm font-semibold text-slate-900 mt-1">
                {view.confirmed_window_ist ?? view.promised_window_ist}
              </div>
              <div className="text-[11px] text-slate-500 mt-0.5">
                {view.availability_source === "dispatcher_verified" ? "Verified by simulated dispatcher" :
                  view.availability_source === "dispatcher_simulation" ? "Updated in simulation" :
                  view.availability_source === "original" ? "Confirmed in original dataset" :
                  view.availability_confirmed ? "Confirmed by customer" : "Original promised window"}
              </div>
            </div>
          </CardContent>
        </Card>

        {/* Customer Actions */}
        {view.delivery_status === "pending" && (
          <Card>
            <CardHeader>
              <CardTitle>Manage Delivery Preferences</CardTitle>
            </CardHeader>
            <CardContent className="space-y-4 text-xs">
              {/* Confirm Current Window */}
              <div className="flex flex-wrap items-center justify-between gap-2 pb-3 border-b border-slate-100">
                <div>
                  <div className="font-semibold text-slate-800">Confirm I Will Be Available</div>
                  <div className="text-slate-500">Confirms your current delivery availability window.</div>
                </div>
                <Button
                  size="sm"
                  variant="primary"
                  disabled={busy || isError}
                  onClick={() => submitAction({ action: "confirm_availability" })}
                >
                  <CheckCircle2 className="h-3.5 w-3.5" />
                  {view.availability_source === "dispatcher_verified" || view.availability_source === "dispatcher_simulation" ? "Confirm Availability Yourself" :
                    view.availability_confirmed ? "Availability Confirmed" : "Confirm Availability"}
                </Button>
              </div>

              {/* Request Feasible Alternative Slot */}
              {view.feasible_slots.length > 0 && (
                <div className="space-y-2 pb-3 border-b border-slate-100">
                  <div className="font-semibold text-slate-800">Request Another Feasible Delivery Slot</div>
                  <div className="flex flex-col sm:flex-row gap-2">
                    <select
                      aria-label="Select feasible delivery slot"
                      value={chosenSlot ? selectedSlotKey : ""}
                      onChange={(e) => setSelectedSlotKey(e.target.value)}
                      className="flex-1 h-9 rounded-md border border-slate-300 bg-white px-2.5 text-xs"
                    >
                      <option value="" disabled>Select an available delivery window</option>
                      {view.feasible_slots.map((sl) => (
                        <option key={slotKey(sl)} value={slotKey(sl)}>
                          {sl.label} ({sl.start_ist}–{sl.end_ist} local time)
                        </option>
                      ))}
                    </select>
                    <Button
                      size="sm"
                      variant="outline"
                      disabled={busy || isError || !chosenSlot}
                      onClick={() =>
                        chosenSlot &&
                        submitAction({
                          action: "request_slot",
                          start_ist: chosenSlot.start_ist,
                          end_ist: chosenSlot.end_ist,
                        })
                      }
                    >
                      Request Slot Change
                    </Button>
                  </div>
                </div>
              )}

              {/* Address Landmark */}
              <div className="space-y-2 pb-3 border-b border-slate-100">
                <div className="font-semibold text-slate-800 flex items-center gap-1">
                  <MapPin className="h-3.5 w-3.5 text-slate-500" /> Add Gate / Building Landmark
                </div>
                {view.landmark_note && (
                  <div className="text-[11px] text-teal-800 bg-teal-50 border border-teal-200 rounded px-2 py-1">
                    Saved landmark: {view.landmark_note}
                  </div>
                )}
                <div className="flex flex-col sm:flex-row gap-2">
                  <input
                    type="text"
                    value={landmarkInput}
                    onChange={(e) => setLandmarkInput(e.target.value)}
                    placeholder="e.g. Opposite HSR Club Main Gate"
                    className="flex-1 h-9 rounded-md border border-slate-300 bg-white px-3 text-xs"
                  />
                  <Button
                    size="sm"
                    variant="outline"
                    disabled={busy || isError || !landmarkInput.trim()}
                    onClick={() => submitAction({ action: "add_landmark", landmark: landmarkInput })}
                  >
                    Save Landmark
                  </Button>
                </div>
              </div>

              {/* Security-Desk Authorization */}
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div>
                  <div className="font-semibold text-slate-800 flex items-center gap-1">
                    <ShieldCheck className="h-3.5 w-3.5 text-teal-700" /> Authorize Security-Desk Drop-Off
                  </div>
                  <div className="text-slate-500">
                    Allows rider to hand over parcel to building security desk if unreachable.
                  </div>
                </div>
                <Button
                  size="sm"
                  variant={view.security_desk_authorized ? "secondary" : "outline"}
                  disabled={busy || isError}
                  onClick={() =>
                    submitAction({
                      action: "authorize_security_desk",
                      authorized: !view.security_desk_authorized,
                    })
                  }
                >
                  {view.security_desk_authorized ? "Security-Desk Authorized" : "Authorize Security Desk"}
                </Button>
              </div>
            </CardContent>
          </Card>
        )}

        {/* Simulated Notifications Feed */}
        <Card>
          <CardHeader>
            <CardTitle className="flex items-center gap-2">
              <Bell className="h-4 w-4 text-slate-600" /> Simulated Notifications &amp; Confirmations
            </CardTitle>
          </CardHeader>
          <CardContent className="space-y-2 text-xs">
            {view.notifications.map((n) => (
              <div key={n.id} className="rounded border border-slate-200 bg-slate-50 p-2.5">
                <div className="flex items-center justify-between text-[11px] text-slate-500">
                  <span className="font-medium text-teal-800">{n.channel}</span>
                  <span>{n.timestamp_ist}</span>
                </div>
                <div className="text-slate-800 mt-1">{n.message}</div>
              </div>
            ))}
            <p className="text-[11px] text-slate-500 pt-1">{view.simulated_notice}</p>
          </CardContent>
        </Card>
      </main>
    </div>
  );
}
