"use client";

import { useEffect, useRef, useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { useIncidents, useSimState } from "@/hooks/useRaahi";
import { api } from "@/lib/api";
import { categories, findRoadSegment, incidentSubmissionAttempt, reportableRoadSegments, roadSegmentKey, type Category, type Report, type SubmissionAttempt } from "@/lib/incidents";
import { Button } from "@/components/ui/primitives";

const field = "block w-full rounded border border-slate-300 bg-white p-2 text-sm";

export function RiderIncidents({ riderId, reasons }: { riderId: string; reasons: string[] }) {
  const { data: sim, isError } = useSimState();
  const { data: incidents } = useIncidents(sim?.sim_id);
  const rider = sim?.riders.find(r => r.rider_id === riderId);
  if (!sim || !rider) return <p role="status">{isError ? "Simulation unavailable." : "Loading simulated route…"}</p>;
  const stops = (sim.current_stops ?? []).filter(s => s.rider_id === riderId);
  const edges = reportableRoadSegments(stops);
  const eligible = rider.available && stops.length > 0;
  const latest = incidents?.find(i => i.rider_id === riderId);
  return (
    <section className="space-y-3 rounded-xl border border-slate-200 bg-white p-4 text-sm">
      <h2 className="font-semibold">Simulated current route · {riderId}</h2>
      <RouteChanges key={sim.sim_id + riderId} orders={stops.flatMap(s => s.order_ids)} revision={sim.disruption_count} pending={!!sim.pending_proposal} />
      {latest && <p role="status">{categories[latest.category]} · {latest.status.replaceAll("_", " ")}
        {(latest.current_exceptions ?? []).length > 0 && " · Recovery still required"}</p>}
      <p className="text-slate-600">{rider.available ? `Next: ${rider.next_destination} · ${rider.next_eta_ist} local time` : "Rider offline"}</p>
      <ol className="space-y-1 text-xs">
        {stops.map(s => <li key={s.sequence}>#{s.sequence} · {s.entrance_id} · {s.eta} · {s.order_ids.join(", ")}</li>)}
      </ol>
      {eligible && !sim.pending_proposal ? (
        <details>
          <summary className="cursor-pointer font-semibold text-teal-800">Report an operational issue</summary>
          <ReportForm key={sim.sim_id + riderId} reasons={reasons} riderId={riderId}
            batch={sim.batch_id} simulation={sim.sim_id} orders={stops.flatMap(s => s.order_ids)} edges={edges} />
        </details>
      ) : <p role="status">{sim.pending_proposal ? "Dispatcher review in progress." : "No eligible simulated stops."}</p>}
    </section>
  );
}

function RouteChanges({ orders, revision, pending }: { orders: string[]; revision?: number; pending: boolean }) {
  const previous = useRef({ orders, revision, pending });
  const [message, setMessage] = useState("");
  useEffect(() => {
    const old = previous.current;
    if (pending) {
      setMessage("");
      previous.current = { ...old, pending };
      return;
    }
    if (revision !== old.revision || old.pending) {
      const added = orders.filter(id => !old.orders.includes(id));
      const removed = old.orders.filter(id => !orders.includes(id));
      setMessage(["Simulated route updated", added.length && "Added " + added.join(", "),
        removed.length && "Removed or transferred " + removed.join(", ")].filter(Boolean).join(" · "));
    }
    previous.current = { orders, revision, pending };
  }, [orders, revision, pending]);
  return <p role="status" className="text-teal-800">{message}</p>;
}

function ReportForm({ riderId, reasons, batch, simulation, orders, edges }: {
  riderId: string; reasons: string[]; batch: string; simulation: string; orders: string[];
  edges: { from_loc: string | null; entrance_id: string }[];
}) {
  const client = useQueryClient();
  const [category, setCategory] = useState<Category>("vehicle_breakdown");
  const [busy, setBusy] = useState(false);
  const [selectedEdge, setSelectedEdge] = useState("");
  const [message, setMessage] = useState("");
  const attempt = useRef<SubmissionAttempt | null>(null);
  const needsOrder = category === "customer_unavailable" || category === "failed_delivery";
  return (
    <form className="mt-3 grid gap-3" onSubmit={async event => {
      event.preventDefault();
      if (busy) return;
      const form = new FormData(event.currentTarget);
      const data = Object.fromEntries([...form].filter(([, value]) => value !== ""));
      const edge = findRoadSegment(edges, String(form.get("edge") ?? ""));
      if (category === "road_closure" && !edge) {
        setMessage("This route segment is no longer available. Select an active segment.");
        return;
      }
      delete data.edge;
      const payload = {
        ...data, category, rider_id: riderId, batch_id: batch, simulation_id: simulation,
        description: String(data.description ?? ""),
        ...(category === "road_closure" && edge ? { from_loc: edge.from_loc!, to_loc: edge.entrance_id } : {}),
      };
      const signature = JSON.stringify(payload);
      attempt.current = incidentSubmissionAttempt(attempt.current, signature);
      setBusy(true);
      setMessage("");
      try {
        const incident = await api.reportIncident({ ...payload, idempotency_key: attempt.current.key } satisfies Report);
        attempt.current = null;
        setMessage(`Reported to dispatch · ${incident.incident_id} · ${incident.status.replaceAll("_", " ")}`);
        void client.invalidateQueries({ queryKey: ["incidents"] });
      } catch (error) {
        setMessage(error instanceof Error ? error.message : "Unable to report issue.");
      } finally {
        setBusy(false);
      }
    }}>
      <fieldset disabled={busy} className="grid gap-3">
        <label>Incident category
          <select className={field} value={category} onChange={event => {
            setCategory(event.target.value as Category);
            setMessage("");
          }}>
            {Object.entries(categories).map(([key, label]) => <option key={key} value={key} disabled={key === "road_closure" && !edges.length}>{label}</option>)}
          </select>
        </label>
        {needsOrder && <label>Assigned order
          <select name="order_id" required className={field} defaultValue="">
            <option value="">Select an order</option>
            {orders.map(id => <option key={id}>{id}</option>)}
          </select>
        </label>}
        {category === "failed_delivery" && <label>Failure reason
          <select name="failure_reason" required className={field} defaultValue="">
            <option value="">Select a reason</option>
            {reasons.map(reason => <option key={reason}>{reason}</option>)}
          </select>
        </label>}
        {category === "road_closure" && <label>Simulated road segment
          <select name="edge" required className={field} value={findRoadSegment(edges, selectedEdge) ? selectedEdge : ""}
            onChange={event => setSelectedEdge(event.target.value)}>
            <option value="">Select a segment</option>
            {edges.map(edge => <option key={roadSegmentKey(edge)} value={roadSegmentKey(edge)}>{edge.from_loc} → {edge.entrance_id}</option>)}
          </select>
          <span className="text-xs text-slate-600">Only known road-graph segments are reportable; temporary rider and handover anchors are excluded.</span>
        </label>}
        {category === "customer_unavailable" && <>
          <p className="text-xs text-slate-600">Suggested local window, if known. Dispatch must verify availability before planning.</p>
          <div className="grid grid-cols-2 gap-2">
            <label>Start<input className={field} type="time" name="new_start_ist" /></label>
            <label>End<input className={field} type="time" name="new_end_ist" /></label>
          </div>
        </>}
        <label>Optional note (no personal information)
          <input name="description" maxLength={160} className={field} />
        </label>
        <Button type="submit" variant="primary" disabled={busy}>{busy ? "Sending…" : "Submit incident"}</Button>
      </fieldset>
      <p role="status" className="text-teal-800">{message}</p>
    </form>
  );
}
