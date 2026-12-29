"use client";

import { useEffect, useState } from "react";
import { GpsPositionMap } from "@/components/GpsPositionMap";
import { GpsApiError, gpsRequest, type GpsPosition } from "@/lib/gpsApi";

interface PositionResponse {
  batch_id: string;
  snapshot_id: string;
  source: "real_gps";
  positions: GpsPosition[];
  offline_riders: string[];
}
interface ProblemResponse {
  problems: Array<{ rider_id: string; category: string; reported_at: string }>;
}

export default function GpsDispatcherPage() {
  const [entry, setEntry] = useState("");
  const [token, setToken] = useState("");
  const [view, setView] = useState<PositionResponse | null>(null);
  const [problems, setProblems] = useState<ProblemResponse["problems"]>([]);
  const [message, setMessage] = useState("Enter the dispatcher GPS token to view real rider positions.");

  useEffect(() => {
    if (!token) return;
    let cancelled = false;
    let newestRequest = 0;
    const refresh = async () => {
      const requestVersion = ++newestRequest;
      try {
        const [result, reports] = await Promise.all([
          gpsRequest<PositionResponse>("dispatcher/locations", token),
          gpsRequest<ProblemResponse>("dispatcher/problems", token),
        ]);
        if (!cancelled && requestVersion === newestRequest) {
          setView(result);
          setProblems(reports.problems);
          setMessage("Real GPS only. Positions are polled every 10 seconds.");
        }
      } catch (error) {
        if (!cancelled && requestVersion === newestRequest) {
          setView(null);
          setProblems([]);
          setMessage(error instanceof Error ? error.message : "Could not load positions.");
          if (error instanceof GpsApiError && [401, 403, 404].includes(error.status)) setToken("");
        }
      }
    };
    void refresh();
    const interval = window.setInterval(() => void refresh(), 10000);
    return () => { cancelled = true; window.clearInterval(interval); };
  }, [token]);

  const signIn = () => {
    setToken(entry.trim());
    setEntry("");
  };
  return <main className="mx-auto max-w-4xl space-y-5 p-4 sm:p-6">
    <h1 className="text-2xl font-bold">Authorized Rider GPS</h1>
    <p className="text-sm text-slate-600">These are opt-in real location fixes, separate from the simulated Live Operations map.</p>
    {!token ? <div className="space-y-2 rounded border bg-white p-4">
      <label htmlFor="dispatcher-token" className="block text-sm">Dispatcher GPS token</label>
      <input id="dispatcher-token" type="password" autoComplete="off" value={entry}
        onChange={(event) => setEntry(event.target.value)} className="w-full max-w-sm rounded border p-2" />
      <button disabled={entry.trim().length < 32} onClick={signIn}
        className="block rounded bg-teal-700 px-4 py-2 text-white disabled:opacity-50">View real GPS</button>
    </div> : <button className="text-sm text-slate-600 underline" onClick={() => {
      setToken(""); setView(null); setProblems([]);
    }}>Close GPS view and forget token</button>}
    <p role="status" className="rounded bg-slate-100 p-3 text-sm">{message}</p>
    {view && <div className="space-y-3">
      <p className="text-xs text-slate-600">Batch {view.batch_id} · Plan {view.snapshot_id} · {view.positions.length} recent rider positions</p>
      <GpsPositionMap positions={view.positions} />
      <ul className="space-y-2">
        {view.positions.map((point) => <li key={point.rider_id} className="rounded border bg-white p-3 text-sm">
          <b>{point.rider_id}</b> · {point.status.toUpperCase()} · REAL GPS · {point.age_seconds}s ago<br />
          Last known {point.lat.toFixed(5)}, {point.lon.toFixed(5)} · accuracy {Math.round(point.accuracy_m)} m
        </li>)}
      </ul>
      {view.offline_riders.map((riderId) => <p key={riderId} className="rounded border bg-white p-3 text-sm">
        <b>{riderId}</b> · OFFLINE · no last known real GPS point for this plan
      </p>)}
      {view.positions.length === 0 && <p>No riders are sharing a recent real location for this plan.</p>}
      <section className="rounded border bg-white p-3">
        <h2 className="font-semibold">Recent rider problem reports</h2>
        {problems.length === 0 ? <p className="text-sm text-slate-600">No reports for this plan.</p> :
          <ul className="mt-2 space-y-1 text-sm">{problems.map((problem, index) =>
            <li key={`${problem.rider_id}-${problem.reported_at}-${index}`}>
              {problem.rider_id}: {problem.category.replaceAll("_", " ")} · {problem.reported_at}
            </li>)}</ul>}
      </section>
    </div>}
  </main>;
}
