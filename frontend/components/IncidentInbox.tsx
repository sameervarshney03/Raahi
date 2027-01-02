"use client";

import { useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { useIncidents } from "@/hooks/useRaahi";
import { api } from "@/lib/api";
import { categories, type Incident, type IncidentAction } from "@/lib/incidents";
import type { SimulationStateResponse } from "@/types/raahi";
import { Button, Card, CardHeader, CardTitle, CardContent } from "@/components/ui/primitives";

const filters = {
  All: () => true,
  New: (item: Incident) => item.status === "reported",
  "Awaiting action": (item: Incident) => ["reported", "acknowledged", "proposal_pending"].includes(item.status) || (item.current_exceptions ?? []).length > 0,
  "Recovery accepted": (item: Incident) => item.status === "recovery_accepted",
  "Dismissed or rejected": (item: Incident) => ["dismissed", "recovery_rejected"].includes(item.status),
};

type Props = {
  sim: SimulationStateResponse;
  apply: (sim: SimulationStateResponse) => void;
  busy: boolean;
  begin: () => boolean;
  end: () => void;
};

export function IncidentInbox({ sim, apply, busy, begin, end }: Props) {
  const client = useQueryClient();
  const { data, isError } = useIncidents(sim.sim_id);
  const [filter, setFilter] = useState<keyof typeof filters>("All");
  const [working, setWorking] = useState("");
  const [error, setError] = useState("");
  const items = data ?? [];
  const incoming = items.filter(filters.New).length;
  const unresolved = items.filter(filters["Awaiting action"]).length;
  const review = () => document.querySelector('[data-testid="pending-proposal-card"]')?.scrollIntoView({ block: "start" });

  async function act(item: Incident, action: IncidentAction, decision = {}) {
    if (!begin()) return;
    setWorking(item.incident_id);
    setError("");
    try {
      const result = await api.incidentAction(item.incident_id, action, decision);
      if (result.simulation) {
        apply(result.simulation);
        requestAnimationFrame(review);
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "Unable to update incident.");
    } finally {
      void client.invalidateQueries({ queryKey: ["incidents"] });
      setWorking("");
      end();
    }
  }

  return (
    <Card>
      <CardHeader className="py-3">
        <CardTitle>Simulated rider incidents</CardTitle>
        <p role="status" className="text-xs text-teal-800">{unresolved} unresolved · {incoming} new</p>
      </CardHeader>
      <CardContent className="space-y-3 text-xs">
        <label>Filter incidents
          <select className="ml-2 rounded border p-1" value={filter}
            onChange={e => setFilter(e.target.value as keyof typeof filters)}>
            {Object.keys(filters).map(name => <option key={name}>{name}</option>)}
          </select>
        </label>
        {(error || isError) && <p role="alert" className="text-red-800">{error || "Unable to refresh incidents."}</p>}
        {!data && !isError && <p>Loading incidents…</p>}
        {data && !items.some(filters[filter]) && <p>No matching incidents.</p>}
        {items.filter(filters[filter]).map(item => {
          const actionable = ["reported", "acknowledged"].includes(item.status);
          const customer = item.category === "customer_unavailable";
          const pending = !!sim.pending_proposal && sim.pending_proposal.proposal_id === item.proposal_id;
          return (
            <article key={item.incident_id} className="space-y-2 rounded border border-slate-200 p-3">
              <h3 className="font-semibold">{item.rider_id} · {categories[item.category]} · {item.order_id}</h3>
              <p>{item.priority.toUpperCase()} · {item.status.replaceAll("_", " ")} · {new Date(item.created_at).toLocaleTimeString()}</p>
              {item.proposal_id && <p>Proposal {item.proposal_id}</p>}
              {(item.current_exceptions ?? []).length > 0 && <p className="text-red-800">Recovery required now · {item.current_exceptions?.join(", ")}</p>}
              <details>
                <summary className="cursor-pointer text-teal-800">View details</summary>
                <p className="break-words">{item.incident_id} · {item.description}</p>
                {item.from_loc && <p>{item.from_loc} → {item.to_loc}</p>}
                {item.failure_reason && <p>{item.failure_reason}</p>}
                {item.new_start_ist && <p>Window {item.new_start_ist}–{item.new_end_ist} local time</p>}
                <p>Affected ({item.affected.length}) · {item.affected.join(", ")}</p>
                {item.exceptions.length > 0 && <p>Exceptions at decision time · {item.exceptions.join(", ")}</p>}
                <ol className="mt-2 space-y-1">
                  {item.history.map((entry, index) => <li key={index}>{new Date(entry.at).toLocaleTimeString()} · {entry.message}</li>)}
                </ol>
              </details>
              {pending && <Button size="sm" onClick={review}>Review proposal</Button>}
              {actionable && <form onSubmit={event => {
                event.preventDefault();
                const form = new FormData(event.currentTarget);
                void act(item, "propose-recovery", customer ? {
                  confirmed: form.has("confirmed"), new_start_ist: form.get("start"), new_end_ist: form.get("end"),
                } : {});
              }}>
                <fieldset disabled={busy} className="space-y-2">
                  {customer && <div className="space-y-2">
                    <p>Suggested window · simulation local time</p>
                    <label>Start <input type="time" name="start" required defaultValue={item.new_start_ist} /></label>
                    <label>End <input type="time" name="end" required defaultValue={item.new_end_ist} /></label>
                    <label className="block"><input type="checkbox" name="confirmed" required /> I verified this simulated customer window</label>
                  </div>}
                  <div className="flex flex-wrap gap-2">
                    {item.status === "reported" && <Button type="button" size="sm" onClick={() => act(item, "acknowledge")}>Acknowledge</Button>}
                    <Button size="sm" type="submit" variant="primary" disabled={busy || !!sim.pending_proposal}>Calculate recovery</Button>
                    <Button type="button" size="sm" variant="outline" onClick={() => act(item, "dismiss")}>Dismiss</Button>
                  </div>
                </fieldset>
              </form>}
              {working === item.incident_id && <p role="status">Updating incident…</p>}
            </article>
          );
        })}
      </CardContent>
    </Card>
  );
}
