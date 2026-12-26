"use client";

import { useEffect, useRef, useState } from "react";
import { GpsApiError, gpsRequest, type GpsPosition, type RiderGpsAssignment } from "@/lib/gpsApi";

export default function RiderGpsPage() {
  const [entry, setEntry] = useState("");
  const [token, setToken] = useState("");
  const tokenRef = useRef("");
  const watchRef = useRef<number | null>(null);
  const sharingRef = useRef(false);
  const lastSentRef = useRef(0);
  const busyRef = useRef(false);
  const [assignment, setAssignment] = useState<RiderGpsAssignment | null>(null);
  const [assignmentNeedsRefresh, setAssignmentNeedsRefresh] = useState(false);
  const [position, setPosition] = useState<GpsPosition | null>(null);
  const [sharing, setSharing] = useState(false);
  const [busy, setBusy] = useState(false);
  const [outcomeOrder, setOutcomeOrder] = useState("");
  const [failureReason, setFailureReason] = useState("");
  const [reported, setReported] = useState<Record<string, string>>({});
  const [problemCategory, setProblemCategory] = useState("vehicle_breakdown");
  const [message, setMessage] = useState("Real GPS is opt-in. Your token is held only in this page's memory.");

  useEffect(() => {
    tokenRef.current = token;
  }, [token]);
  useEffect(() => () => {
    sharingRef.current = false;
    if (watchRef.current !== null) navigator.geolocation?.clearWatch(watchRef.current);
    if (tokenRef.current) void gpsRequest("rider/stop", tokenRef.current, {}).catch(() => {});
  }, []);

  const login = async () => {
    setBusy(true);
    try {
      const next = await gpsRequest<RiderGpsAssignment>("rider/me", entry.trim());
      // A refreshed page loses its browser watcher; close any prior server sharing state.
      if (next.sharing) await gpsRequest("rider/stop", entry.trim(), {});
      setToken(entry.trim());
      setEntry("");
      setAssignment(next);
      setAssignmentNeedsRefresh(false);
      setReported({});
      setPosition(null);
      setMessage(`Signed in as ${next.rider_id}. Location sharing is off until you start it.`);
    } catch (error) {
      setMessage(error instanceof Error ? error.message : "Could not sign in.");
    } finally {
      setBusy(false);
    }
  };

  const stop = async () => {
    sharingRef.current = false;
    if (watchRef.current !== null) navigator.geolocation?.clearWatch(watchRef.current);
    watchRef.current = null;
    setSharing(false);
    if (token) {
      try {
        await gpsRequest("rider/stop", token, {});
        setMessage("Location sharing stopped. The last point is cleared after about 15 minutes.");
      } catch {
        setMessage("Sharing stopped on this device. The last server point clears after about 15 minutes.");
      }
    }
  };

  const start = () => {
    if (!assignment || !assignment.next_destination || assignmentNeedsRefresh || !token) return;
    if (!navigator.geolocation || !window.isSecureContext) {
      setMessage("Geolocation needs a supported browser on HTTPS or localhost.");
      return;
    }
    if (watchRef.current !== null) return;
    lastSentRef.current = 0;
    watchRef.current = navigator.geolocation.watchPosition(
      async (geo) => {
        if (!sharingRef.current) return;
        if (geo.coords.accuracy > 100) {
          setMessage("Location accuracy is above 100 metres. Waiting for a more precise fix.");
          return;
        }
        if (busyRef.current || Date.now() - lastSentRef.current < 6000) return;
        busyRef.current = true;
        lastSentRef.current = Date.now();
        try {
          const update = await gpsRequest<GpsPosition>("rider/location", token, {
            rider_id: assignment.rider_id, batch_id: assignment.batch_id,
            snapshot_id: assignment.snapshot_id, lat: geo.coords.latitude,
            lon: geo.coords.longitude, accuracy_m: geo.coords.accuracy,
            captured_at: new Date(geo.timestamp).toISOString(),
          });
          setPosition(update);
          if (sharingRef.current) {
            setMessage("Real location shared with the authorized dispatcher.");
          } else {
            void gpsRequest("rider/stop", token, {}).catch(() => {});
          }
        } catch (error) {
          setMessage(error instanceof Error ? error.message : "Location update failed.");
          if (error instanceof GpsApiError && [401, 403, 404, 409].includes(error.status)) {
            void stop().then(() => setMessage(error.message));
          }
        } finally {
          busyRef.current = false;
        }
      },
      (error) => {
        sharingRef.current = false;
        setMessage(`Location permission or GPS failed: ${error.message}`);
        if (watchRef.current !== null) navigator.geolocation.clearWatch(watchRef.current);
        watchRef.current = null;
        setSharing(false);
        void gpsRequest("rider/stop", token, {}).catch(() => {});
      },
      { enableHighAccuracy: true, maximumAge: 0, timeout: 15000 },
    );
    sharingRef.current = true;
    setSharing(true);
    setMessage("Waiting for location permission and an accurate GPS fix...");
  };

  const refreshAssignment = async () => {
    if (!token) return;
    setBusy(true);
    try {
      const next = await gpsRequest<RiderGpsAssignment>("rider/me", token);
      setAssignment(next);
      setAssignmentNeedsRefresh(false);
      if (!next.next_destination && sharingRef.current) await stop();
      setMessage("Assignments refreshed from the current plan.");
    } catch (error) {
      setMessage(error instanceof Error ? error.message : "Could not refresh assignments.");
    } finally {
      setBusy(false);
    }
  };

  const reportOutcome = async (status: "delivered" | "failed") => {
    if (!assignment || !outcomeOrder) return;
    if (status === "failed" && !failureReason.trim()) {
      setMessage("Provide a failure reason before reporting a failed delivery.");
      return;
    }
    setBusy(true);
    try {
      await gpsRequest("rider/outcome", token, {
        batch_id: assignment.batch_id, snapshot_id: assignment.snapshot_id,
        order_id: outcomeOrder, status,
        failure_reason: status === "failed" ? failureReason.trim() : "",
      });
      setAssignmentNeedsRefresh(true);
      setReported((current) => ({ ...current, [outcomeOrder]: status }));
      let refreshed = true;
      try {
        const next = await gpsRequest<RiderGpsAssignment>("rider/me", token);
        setAssignment(next);
        if (!next.next_destination && sharingRef.current) await stop();
      } catch {
        refreshed = false;
        await stop();
      }
      if (refreshed) setAssignmentNeedsRefresh(false);
      setMessage(`${outcomeOrder} reported as ${status}.${refreshed ? "" : " Sharing paused. Refresh assignments before another outcome."}`);
      setOutcomeOrder("");
      setFailureReason("");
    } catch (error) {
      setMessage(error instanceof Error ? error.message : "Outcome report failed.");
    } finally {
      setBusy(false);
    }
  };

  const reportProblem = async () => {
    if (!assignment) return;
    setBusy(true);
    try {
      await gpsRequest("rider/problem", token, {
        batch_id: assignment.batch_id, snapshot_id: assignment.snapshot_id,
        category: problemCategory,
      });
      setMessage("Problem reported to the dispatcher. The delivery plan was not changed.");
    } catch (error) {
      setMessage(error instanceof Error ? error.message : "Problem report failed.");
    } finally {
      setBusy(false);
    }
  };

  return <main className="mx-auto max-w-xl space-y-5 p-4 sm:p-6">
    <h1 className="text-2xl font-bold text-slate-900">Rider GPS</h1>
    <p className="text-sm text-slate-600">Real GPS only. This page never uses simulated rider movement.</p>
    {!assignment ? <div className="space-y-3 rounded-lg border bg-white p-4">
      <label className="block text-sm font-medium" htmlFor="rider-token">Rider access token</label>
      <input id="rider-token" type="password" autoComplete="off" value={entry}
        onChange={(event) => setEntry(event.target.value)} className="w-full rounded border p-2" />
      <button className="rounded bg-teal-700 px-4 py-2 text-white disabled:opacity-50"
        disabled={busy || entry.trim().length < 32} onClick={login}>Sign in</button>
    </div> : <div className="space-y-4 rounded-lg border bg-white p-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <span className="font-semibold">{assignment.rider_id} · {sharing ? "Sharing real GPS" : "Sharing off"}</span>
        <button className="text-sm text-slate-600 underline" onClick={async () => {
          await stop(); setToken(""); setAssignment(null); setPosition(null); setReported({});
          setAssignmentNeedsRefresh(false);
        }}>Sign out</button>
      </div>
      <div className="flex gap-2">
        <button className="rounded bg-teal-700 px-4 py-2 text-white disabled:opacity-50"
          disabled={sharing || busy || assignmentNeedsRefresh || !assignment.next_destination} onClick={start}>Start sharing</button>
        <button className="rounded border px-4 py-2 disabled:opacity-50"
          disabled={!sharing} onClick={() => void stop()}>Stop sharing</button>
      </div>
      {position && <p className="text-xs text-slate-600">Last real fix: {position.captured_at} · accuracy {Math.round(position.accuracy_m)} m</p>}
      <div className="rounded border border-teal-200 bg-teal-50 p-3 text-sm">
        <b>Next destination:</b> {assignment.next_destination
          ? `${assignment.next_destination.entrance_id} · ETA ${assignment.next_destination.eta_ist} · ${assignment.next_destination.remaining_order_ids.join(", ")}`
          : "All assigned delivery outcomes are closed."}
      </div>
      <h2 className="font-semibold">Recommended sequence</h2>
      {assignmentNeedsRefresh && <div className="rounded border border-amber-300 bg-amber-50 p-2 text-sm text-amber-950">
        Assignment details may be out of date after the last outcome. Sharing is paused.
        <button className="ml-2 underline disabled:opacity-50" disabled={busy} onClick={() => void refreshAssignment()}>Retry assignment refresh</button>
      </div>}
      <ol className="space-y-2">
        {assignment.stops.map((stop) => <li key={stop.sequence} className="rounded border p-2 text-sm">
          <b>{stop.sequence}. {stop.entrance_id}</b> · ETA {stop.eta_ist}<br />
          Orders {stop.order_ids.join(", ")} · {stop.lat.toFixed(5)}, {stop.lon.toFixed(5)}
          <span className="block text-xs text-slate-600">Remaining: {stop.remaining_order_ids.join(", ") || "none"}</span>
          {stop.order_ids.map((id) => reported[id] && <span key={id} className="block text-teal-800">{id}: {reported[id]} reported</span>)}
        </li>)}
      </ol>
      <div className="space-y-2 border-t pt-3">
        <h2 className="font-semibold">Report a delivery outcome</h2>
        <select className="w-full rounded border p-2" value={outcomeOrder}
          disabled={assignmentNeedsRefresh || busy}
          onChange={(event) => setOutcomeOrder(event.target.value)} aria-label="Assigned order">
          <option value="">Choose an assigned order</option>
          {assignment.stops.flatMap((stop) => stop.remaining_order_ids).map((id) =>
            <option key={id} value={id}>{id}</option>)}
        </select>
        <input className="w-full rounded border p-2" value={failureReason} maxLength={300}
          onChange={(event) => setFailureReason(event.target.value)} placeholder="Failure reason (required if failed)" />
        <div className="flex gap-2">
          <button className="rounded bg-teal-700 px-3 py-2 text-white disabled:opacity-50"
            disabled={busy || assignmentNeedsRefresh || !outcomeOrder} onClick={() => void reportOutcome("delivered")}>Mark delivered</button>
          <button className="rounded border px-3 py-2 disabled:opacity-50"
            disabled={busy || assignmentNeedsRefresh || !outcomeOrder} onClick={() => void reportOutcome("failed")}>Mark failed</button>
        </div>
      </div>
      <div className="space-y-2 border-t pt-3">
        <h2 className="font-semibold">Report an operational problem</h2>
        <select className="w-full rounded border p-2" value={problemCategory}
          onChange={(event) => setProblemCategory(event.target.value)} aria-label="Problem category">
          <option value="vehicle_breakdown">Vehicle breakdown</option>
          <option value="traffic">Traffic disruption</option>
          <option value="address_issue">Address issue</option>
          <option value="safety">Safety concern</option>
          <option value="other">Other</option>
        </select>
        <button disabled={busy} onClick={() => void reportProblem()}
          className="rounded border px-3 py-2 disabled:opacity-50">Send problem report</button>
        <p className="text-xs text-slate-600">Reports remain visible to the authorized GPS dispatcher for about 15 minutes.</p>
      </div>
    </div>}
    <p role="status" className="rounded bg-slate-100 p-3 text-sm">{message}</p>
  </main>;
}
