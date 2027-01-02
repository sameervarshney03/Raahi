"use client";

import React, { useEffect, useRef, useState } from "react";
import Link from "next/link";
import {
  Play,
  Pause,
  RotateCcw,
  StepForward,
  AlertTriangle,
  CheckCircle2,
  XCircle,
  Clock,
  Sparkles,
  ExternalLink,
  Undo2,
  ShieldAlert,
} from "lucide-react";
import { useQueryClient } from "@tanstack/react-query";
import {
  useCustomerTokens,
  useDemoMode,
  useInvalidateAllRaahi,
  useRefreshBatchRaahi,
  useHealth,
  useSimState,
} from "@/hooks/useRaahi";
import { api, ApiError } from "@/lib/api";
import { isSimulationSnapshot, newestSimulationSnapshot } from "@/lib/simSnapshot";
import { IncidentInbox } from "@/components/IncidentInbox";
import { formatInr, getRiderColor } from "@/lib/utils";
import type { SimulationStateResponse } from "@/types/raahi";
import { RouteMap } from "@/components/RouteMap";
import {
  Badge,
  Button,
  Card,
  CardContent,
  CardHeader,
  CardTitle,
  KpiCard,
} from "@/components/ui/primitives";

type DisruptionType =
  | "customer_unavailable"
  | "traffic_congestion"
  | "rider_breakdown"
  | "road_closure"
  | "urgent_order"
  | "order_cancellation"
  | "failed_delivery";

const SPEEDS: Array<1 | 2 | 5 | 10 | 60> = [1, 2, 5, 10, 60];

export default function LiveOperationsPage() {
  const qc = useQueryClient();
  const invalidate = useInvalidateAllRaahi();
  const refreshBatch = useRefreshBatchRaahi();
  const health = useHealth().data;
  const batchId = health?.active_batch_id;
  const [sseConnected, setSseConnected] = useState(false);
  const { data: sim, isLoading, isError: simError, refetch: refetchSim } = useSimState(!sseConnected);
  const { data: demoMode } = useDemoMode(true);
  const { data: custTokens } = useCustomerTokens(true);

  const [busy, setBusy] = useState(false);
  const actionInFlight = useRef(false);
  const disruptionAttempt = useRef<{ signature: string; key: string } | null>(null);
  const beginAction = () => {
    if (actionInFlight.current) return false;
    actionInFlight.current = true;
    setBusy(true);
    return true;
  };
  const endAction = () => {
    actionInFlight.current = false;
    setBusy(false);
  };
  const [banner, setBanner] = useState<{ kind: "ok" | "err"; text: string } | null>(null);
  const [selectedRider, setSelectedRider] = useState<string>("all");
  const [showDemoPanel, setShowDemoPanel] = useState<boolean>(false);
  const [customerOrder, setCustomerOrder] = useState("");
  const [customerSearch, setCustomerSearch] = useState("");
  const previousSimId = useRef<string | undefined>(undefined);

  useEffect(() => {
    if (!sim?.sim_id) return;
    if (previousSimId.current && previousSimId.current !== sim.sim_id) {
      setBanner(null);
      disruptionAttempt.current = null;
      setSelectedRider("all");
      setCustomerOrder("");
      setCustomerSearch("");
    }
    previousSimId.current = sim.sim_id;
  }, [sim?.sim_id]);

  // Disruption Form State
  const [disruptionType, setDisruptionType] = useState<DisruptionType>("rider_breakdown");
  const [targetOrderId, setTargetOrderId] = useState<string>("A108");
  const [newStartIst, setNewStartIst] = useState<string>("16:30");
  const [newEndIst, setNewEndIst] = useState<string>("18:00");
  const [trafficArea, setTrafficArea] = useState<string>("HSR");
  const [trafficMult, setTrafficMult] = useState<string>("1.8");
  const [trafficDurMin, setTrafficDurMin] = useState<string>("45");
  const [breakdownRider, setBreakdownRider] = useState<string>("R2");
  const [closureFrom, setClosureFrom] = useState<string>("HUB_HSR");
  const [closureTo, setClosureTo] = useState<string>("E01");
  const [urgOrderId, setUrgOrderId] = useState<string>("URG901");
  const [urgEntranceId, setUrgEntranceId] = useState<string>("E_URG901");
  const [urgLat, setUrgLat] = useState<string>("12.9155");
  const [urgLon, setUrgLon] = useState<string>("77.6412");
  const regional = health?.region?.id !== undefined && health.region.id !== "bengaluru";
  const depotLat = sim?.depot?.lat;
  const depotLon = sim?.depot?.lon;
  const depotId = sim?.depot?.depot_id;
  const firstStop = sim?.stop_markers?.[0];
  const nodes = [...new Set([depotId, ...(sim?.stop_markers ?? []).map(s => s.entrance_id)].filter((id): id is string => Boolean(id)))];
  const fromNode = nodes.includes(closureFrom) ? closureFrom : nodes[0] ?? "";
  const toNode = nodes.includes(closureTo) && closureTo !== fromNode ? closureTo : nodes.find(id => id !== fromNode) ?? "";
  const availableRiders = (sim?.riders ?? []).filter(r => r.available);
  const activeBreakdownRider = availableRiders.some(r => r.rider_id === breakdownRider) ? breakdownRider : availableRiders[0]?.rider_id ?? "";
  const activeTrafficArea = regional && trafficArea !== "ALL" && !nodes.includes(trafficArea) ? "ALL" : trafficArea;
  useEffect(() => {
    if (depotLat == null || depotLon == null || !depotId) return;
    setUrgLat(String(regional ? firstStop?.lat ?? depotLat : 12.9155));
    setUrgLon(String(regional ? firstStop?.lon ?? depotLon : 77.6412));
    setTrafficArea(regional ? "ALL" : "HSR");
    setClosureFrom(depotId);
    setClosureTo(firstStop?.entrance_id ?? "");
  // Reset inputs only when the active simulation changes, not on telemetry updates.
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [sim?.sim_id, depotId, regional]);
  const [urgWeightG, setUrgWeightG] = useState<string>("950");
  const [urgWinStart, setUrgWinStart] = useState<string>("14:00");
  const [urgWinEnd, setUrgWinEnd] = useState<string>("17:30");
  const [urgPayment, setUrgPayment] = useState<"COD" | "prepaid">("COD");
  const [failReason, setFailReason] = useState<string>("Customer not available");
  const [unresolvedFutureCost, setUnresolvedFutureCost] = useState<string>("60");

  // Treat the stream as connected only after a valid snapshot. Polling stays
  // active during startup, disconnects, pauses and retries.
  useEffect(() => {
    if (sim?.status !== "running" || typeof EventSource === "undefined") return;
    let stopped = false;
    let activeSource: EventSource | undefined;
    let stallTimer: ReturnType<typeof setTimeout> | undefined;
    let retryTimer: ReturnType<typeof setTimeout> | undefined;
    const connect = () => {
      if (stopped) return;
      const source = new EventSource(api.simStreamUrl(700), { withCredentials: true });
      activeSource = source;
      const fallback = () => {
        if (stopped || activeSource !== source) return;
        activeSource = undefined;
        if (stallTimer) clearTimeout(stallTimer);
        source.close();
        setSseConnected(false);
        retryTimer = setTimeout(connect, 5_000);
      };
      const watchdog = () => {
        if (stallTimer) clearTimeout(stallTimer);
        stallTimer = setTimeout(fallback, 10_000);
      };
      watchdog();
      source.onerror = fallback;
      source.onmessage = (ev) => {
        if (stopped || activeSource !== source) return;
        try {
          const parsed: unknown = JSON.parse(ev.data);
          if (!isSimulationSnapshot(parsed) || parsed.batch_id !== batchId) return;
          watchdog();
          qc.setQueryData<SimulationStateResponse>(["simState", batchId],
            (previous) => newestSimulationSnapshot(previous, parsed));
          setSseConnected(true);
        } catch {
          // A malformed chunk cannot replace the last known state or keep the
          // watchdog alive indefinitely.
        }
      };
    };
    connect();
    return () => {
      stopped = true;
      if (stallTimer) clearTimeout(stallTimer);
      if (retryTimer) clearTimeout(retryTimer);
      activeSource?.close();
      setSseConnected(false);
    };
  }, [sim?.status, batchId, qc]);

  const applySimResponse = (nextSim: SimulationStateResponse) => {
    void qc.invalidateQueries({ queryKey: ["incidents"] });
    qc.setQueryData<SimulationStateResponse>(["simState", nextSim.batch_id],
      (previous) => newestSimulationSnapshot(previous, nextSim));
  };

  const hubWaitingIds = sim?.hub_waiting_order_ids ?? [];
  const currentTokens = custTokens?.batch_id === sim?.batch_id ? (custTokens?.tokens ?? []) : [];
  const matchingTokens = currentTokens.filter(t => t.order_id.toLowerCase().includes(customerSearch.trim().toLowerCase()));
  const selectedCustomer = matchingTokens.find(t => t.order_id === customerOrder) ?? matchingTokens[0];
  const pendingOrderOptions = currentTokens.filter((t) => {
    const status = sim?.order_statuses?.[t.order_id] ?? t.status;
    return status === "pending" || (disruptionType === "order_cancellation"
      && status === "unassigned" && hubWaitingIds.includes(t.order_id));
  });
  const targetRequired = ["customer_unavailable", "order_cancellation", "failed_delivery"].includes(disruptionType);
  const validTargetOrderId = pendingOrderOptions.some((o) => o.order_id === targetOrderId) ? targetOrderId : "";

  const runControl = async (
    action: "start" | "pause" | "resume" | "reset" | "next_event" | "set_speed",
    speed?: 1 | 2 | 5 | 10 | 60
  ) => {
    if (action === "reset" && !window.confirm("Restart this simulation? Simulated delivery progress and disruptions will be cleared; the order batch stays active.")) return;
    if (!beginAction()) return;
    setBanner(null);
    try {
      const res = await api.simControl({ action, speed });
      applySimResponse(res);
      await qc.invalidateQueries({ queryKey: ["demoMode"] });
    } catch (err) {
      setBanner({
        kind: "err",
        text: err instanceof ApiError ? err.message : "Simulation control failed.",
      });
      void refetchSim();
    } finally {
      endAction();
    }
  };

  const handleTriggerDisruption = async (e: React.FormEvent) => {
    e.preventDefault();
    if (targetRequired && !validTargetOrderId) {
      setBanner({ kind: "err", text: "Select a currently eligible order." });
      return;
    }
    if (!beginAction()) return;
    setBanner(null);
    try {
      let params: Record<string, unknown> = {};
      if (disruptionType === "customer_unavailable") {
        params = { order_id: validTargetOrderId, new_start_ist: newStartIst, new_end_ist: newEndIst };
      } else if (disruptionType === "traffic_congestion") {
        params = {
          area: activeTrafficArea,
          multiplier: Number(trafficMult),
          duration_min: Number(trafficDurMin),
        };
      } else if (disruptionType === "rider_breakdown") {
        params = { rider_id: activeBreakdownRider };
      } else if (disruptionType === "road_closure") {
        params = { from_loc: fromNode, to_loc: toNode, bidirectional: true };
      } else if (disruptionType === "urgent_order") {
        params = {
          order_id: urgOrderId,
          entrance_id: urgEntranceId,
          lat: Number(urgLat),
          lon: Number(urgLon),
          weight_g: Number(urgWeightG),
          window_start_ist: urgWinStart,
          window_end_ist: urgWinEnd,
          payment: urgPayment,
        };
      } else if (disruptionType === "order_cancellation") {
        params = { order_id: validTargetOrderId };
      } else if (disruptionType === "failed_delivery") {
        params = {
          order_id: validTargetOrderId,
          failure_reason: failReason,
          evaluate_same_day_reattempt: true,
        };
      }

      const signature = JSON.stringify([sim?.sim_id, disruptionType, params]);
      if (disruptionAttempt.current?.signature !== signature) {
        disruptionAttempt.current = { signature, key: crypto.randomUUID() };
      }
      const res = await api.triggerDisruption({
        event_type: disruptionType, params, idempotency_key: disruptionAttempt.current.key,
      });
      disruptionAttempt.current = null;
      applySimResponse(res.simulation);
      setBanner({ kind: "ok", text: res.message });
      await invalidate();
    } catch (err) {
      setBanner({
        kind: "err",
        text: err instanceof ApiError ? err.message : "Failed to apply disruption.",
      });
      // Keep the same key only if the server outcome was uncertain.
      if (!(err instanceof ApiError) || err.status !== 0) disruptionAttempt.current = null;
      void refetchSim();
    } finally {
      endAction();
    }
  };

  const handleProposalAction = async (mode: "accept" | "reject" | "restore") => {
    if (!beginAction()) return;
    setBanner(null);
    try {
      if (mode === "accept" && sim?.pending_proposal) {
        const r = await api.acceptProposal(sim.pending_proposal.proposal_id);
        applySimResponse(r.simulation);
        setBanner({ kind: "ok", text: `Accepted dynamic reoptimisation ${r.proposal_id}.` });
      } else if (mode === "reject" && sim?.pending_proposal) {
        const r = await api.rejectProposal(sim.pending_proposal.proposal_id);
        applySimResponse(r.simulation);
        const stranded = r.simulation.metrics.stranded_orders ?? 0;
        setBanner(stranded > 0
          ? { kind: "err", text: `Proposal rejected. ${stranded} parcels still require recovery.` }
          : { kind: "ok", text: `Rejected proposal ${r.proposal_id}; continuing existing plan.` });
      } else if (mode === "restore") {
        const r = await api.restoreDisruptionPlan();
        applySimResponse(r.simulation);
        setBanner({ kind: "ok", text: `Restored plan snapshot ${r.restored_tag} (completed deliveries preserved).` });
      }
      await invalidate();
    } catch (err) {
      setBanner({
        kind: "err",
        text: err instanceof ApiError ? err.message : "Action failed.",
      });
      void refetchSim();
    } finally {
      endAction();
    }
  };

  const handleDemoStep = async (stepNum: number) => {
    if (stepNum === 1 && !window.confirm("Start the guided 60-order demo? This replaces the current active batch.")) return;
    if (!beginAction()) return;
    setBanner(null);
    try {
      const res = await api.demoModeStep(stepNum);
      if (stepNum === 1) {
        await refreshBatch();
      } else {
        applySimResponse(res.simulation);
        qc.setQueryData(["demoMode", res.simulation.batch_id], res.demo_mode);
        await invalidate();
      }
      setBanner({ kind: "ok", text: `Demo Step ${res.step_executed}: ${res.note}` });
    } catch (err) {
      setBanner({
        kind: "err",
        text: err instanceof ApiError ? err.message : "Demo step failed.",
      });
      void refetchSim();
    } finally {
      endAction();
    }
  };

  const handleDemoReset = async () => {
    if (!window.confirm("Reset to the original 60-order demo? Current session orders, saved plans and simulation progress will be cleared.")) return;
    if (!beginAction()) return;
    setBanner(null);
    try {
      await api.demoModeReset();
      await refreshBatch();
      setBanner({ kind: "ok", text: "Demo Mode reset to clean Seed-42 Bengaluru initial state." });
    } catch (err) {
      setBanner({
        kind: "err",
        text: err instanceof ApiError ? err.message : "Demo reset failed.",
      });
      void refetchSim();
    } finally {
      endAction();
    }
  };

  const prop = sim?.pending_proposal ?? null;
  const recoveryCost = prop?.service_recovery?.unresolved_future_cost_rs;
  useEffect(() => {
    if (recoveryCost !== undefined) setUnresolvedFutureCost(String(recoveryCost));
  }, [prop?.proposal_id, recoveryCost]);
  const clockHeld = prop !== null;
  const staleProposal = !!prop && (prop.created_at_s !== sim?.sim_time_s || prop.created_disruption_count == null
    || (sim?.disruption_count != null && prop.created_disruption_count !== sim.disruption_count));
  const latestDecision =
    prop?.explanation ??
    (sim?.timeline.find((ev) => ev.details && "explanation" in ev.details)?.details
      ?.explanation as SimulationStateResponse["pending_proposal"] extends infer T
      ? T extends { explanation: infer E }
        ? E
        : never
      : never) ??
    null;

  if (isLoading && !sim) {
    return <div className="text-sm text-slate-600 p-6">Loading authoritative simulation state...</div>;
  }

  if (!sim) {
    return <div className="p-6 text-sm text-slate-600" role="status">
      {simError ? "Simulation state unavailable." : "Waiting for simulation state."}{" "}
      <Button size="sm" onClick={() => void refetchSim()}>Retry</Button>
    </div>;
  }

  return (
    <div className="space-y-4">
      {simError && !sseConnected && <div role="alert" className="text-xs text-amber-800 bg-amber-50 border border-amber-200 rounded p-2">
        Live updates interrupted. Showing the last confirmed state; trying to reconnect.
      </div>}
      {/* Header & Clock Controls */}
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <div className="flex flex-wrap items-center gap-2">
            <h1 className="text-xl font-semibold text-slate-900">Live Operations &amp; Simulation</h1>
            <Badge variant={clockHeld ? "amber" : sim?.status === "running" ? "teal" : sim?.status === "completed" ? "neutral" : "amber"}>
              <Clock className="h-3 w-3" /> {sim?.sim_time_ist ?? "--:--"} local time · {clockHeld ? "AWAITING DECISION" : (sim?.status?.toUpperCase() ?? "IDLE")}
            </Badge>
            <Badge variant="neutral">ID: {sim?.sim_id ?? "—"}</Badge>
          </div>
          <p className="text-xs text-slate-500 mt-0.5">
            Demo of rider movement, delivery events and route recovery. This is a simulation, not live GPS tracking.
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-1.5">
          {sim?.status === "idle" && (
            <Button size="sm" variant="primary" onClick={() => runControl("start")} disabled={busy || clockHeld}>
              <Play className="h-3.5 w-3.5" /> Start
            </Button>
          )}
          {sim?.status === "running" && (
            <Button size="sm" variant="secondary" onClick={() => runControl("pause")} disabled={busy}>
              <Pause className="h-3.5 w-3.5" /> Pause
            </Button>
          )}
          {sim?.status === "paused" && (
            <Button size="sm" variant="primary" onClick={() => runControl("resume")} disabled={busy || clockHeld}>
              <Play className="h-3.5 w-3.5" /> Resume
            </Button>
          )}
          <Button size="sm" variant="outline" onClick={() => runControl("next_event")} disabled={busy || clockHeld || sim.status === "running" || sim.status === "completed"} title="Pause first to advance one event">
            <StepForward className="h-3.5 w-3.5" /> Next Event
          </Button>
          <Button size="sm" variant="outline" onClick={() => runControl("reset")} disabled={busy}>
            <RotateCcw className="h-3.5 w-3.5" /> Restart simulation
          </Button>
          <span className="text-xs text-slate-500">Speed</span>
          <div role="group" aria-label="Simulation speed" className="inline-flex rounded-md border border-slate-300 bg-white overflow-hidden">
            {SPEEDS.map((sp) => (
              <button
                key={sp}
                type="button"
                onClick={() => runControl("set_speed", sp)}
                aria-pressed={sim.speed === sp}
                title={sp + " simulated seconds per real second"}
                disabled={busy || sim.status === "completed"}
                className={`px-2 py-1.5 text-xs font-medium cursor-pointer border-r last:border-r-0 border-slate-200 ${
                  sim?.speed === sp
                    ? "bg-[#0B1F3A] text-white"
                    : "text-slate-700 hover:bg-slate-50"
                }`}
              >
                {sp}x
              </button>
            ))}
          </div>
          <Button
            size="sm"
            variant={showDemoPanel ? "primary" : "outline"}
            onClick={() => setShowDemoPanel((v) => !v)}
            disabled={health?.region?.id !== "bengaluru"} title={health?.region?.id !== "bengaluru" ? "Guided demo is Bengaluru-only" : undefined}
          >
            <Sparkles className="h-3.5 w-3.5" /> Guided demo
          </Button>
        </div>
      </div>

      {sim.status === "completed" && <p role="status" className="rounded-md bg-teal-50 p-3 text-sm text-teal-900">Simulation complete. Restart to run the same batch again.</p>}
      {sim.status === "running" && <p className="text-xs text-slate-600">Pause to step through individual delivery events.</p>}
      {banner && (
        <div
          className={`rounded-md border px-4 py-2.5 text-xs flex items-center justify-between gap-2 ${
            banner.kind === "ok"
              ? "border-teal-200 bg-teal-50 text-teal-900"
              : "border-red-200 bg-red-50 text-red-900"
          }`}
        >
          <span>{banner.text}</span>
          <button type="button" onClick={() => setBanner(null)} className="font-semibold">
            ✕
          </button>
        </div>
      )}

      {/* 12-Step Interactive Hackathon Demo Mode */}
      {health?.region?.id === "bengaluru" && showDemoPanel && demoMode && (
        <Card className="border-teal-200 bg-teal-50/40">
          <CardHeader className="flex flex-row items-center justify-between gap-2 border-teal-200/70">
            <div>
              <CardTitle>Hackathon Demo Mode (12-Step Interactive Walkthrough)</CardTitle>
              <p className="text-[11px] text-slate-600 mt-0.5">Uses the original 60-order demo. Step 1 replaces the active batch. Follow the steps in order.</p>
            </div>
            <Button size="sm" variant="outline" onClick={handleDemoReset} disabled={busy}>
              <RotateCcw className="h-3.5 w-3.5" /> Reset Demo State
            </Button>
          </CardHeader>
          <CardContent className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-2">
            {demoMode.steps.map((s) => {
              const done = demoMode.current_step >= s.step;
              return (
                <button
                  key={s.step}
                  type="button"
                  onClick={() => handleDemoStep(s.step)}
                  disabled={busy || s.step !== demoMode.current_step + 1 || (clockHeld && (s.step === 6 || s.step === 12))}
                  className={`text-left rounded-md border p-2 text-xs transition-colors cursor-pointer ${
                    demoMode.current_step === s.step
                      ? "border-teal-600 bg-white shadow-xs ring-1 ring-teal-500"
                      : done
                      ? "border-teal-200 bg-teal-50/70 text-teal-900"
                      : "border-slate-200 bg-white hover:bg-slate-50"
                  }`}
                >
                  <div className="font-semibold text-slate-900">{s.title}</div>
                  <div className="text-[11px] text-slate-500 mt-0.5 line-clamp-2">{s.description}</div>
                </button>
              );
            })}
          </CardContent>
        </Card>
      )}

      {clockHeld && (
        <p className="rounded-md border border-amber-200 bg-amber-50 px-3 py-2 text-xs text-amber-900" role="status">
          {staleProposal
            ? "This proposal is stale or cannot be verified. Reject it before computing a fresh proposal."
            : "Simulation time is held while this proposal is reviewed. Accept or reject it to continue."}
        </p>
      )}

      {/* KPI Metrics Strip */}
      <div className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-6 gap-3">
        <KpiCard
          label="Delivery Progress"
          value={`${sim?.metrics.completed_deliveries ?? 0} / ${sim?.metrics.total_orders ?? 0}`}
          sub={`${sim?.metrics.pending_parcels ?? 0} pending · ${sim?.metrics.stranded_orders ?? 0} stranded`}
          tone="teal"
        />
        <KpiCard
          label="Active Riders"
          value={`${sim?.metrics.active_riders ?? 0} / ${sim?.metrics.total_riders ?? 0}`}
          sub={
            sim?.active_disruptions.broken_riders.length
              ? `Offline: ${sim.active_disruptions.broken_riders.join(", ")}`
              : "All riders operational"
          }
          tone={sim?.active_disruptions.broken_riders.length ? "amber" : "default"}
        />
        <KpiCard
          label="Currently Failed"
          value={`${sim?.metrics.failed_deliveries ?? 0}`}
          sub={`Retry cost ₹${(sim?.metrics.incurred_retry_rs ?? 0).toFixed(0)}`}
          tone={(sim?.metrics.failed_deliveries ?? 0) > 0 ? "amber" : "default"}
        />
        <KpiCard
          label="Delayed Orders"
          value={`${sim?.metrics.delayed_deliveries ?? 0}`}
          sub={`${sim?.metrics.cancelled_orders ?? 0} cancelled · ${sim?.metrics.unassigned_orders ?? 0} unassigned`}
          tone={(sim?.metrics.delayed_deliveries ?? 0) > 0 ? "amber" : "default"}
        />
        <KpiCard
          label="Incurred Op. Cost"
          value={formatInr(sim?.metrics.incurred_operating_cost_rs)}
          sub={`Transfer ₹${(sim?.metrics.transfer_cost_rs ?? 0).toFixed(0)} · ${sim?.payment_model === "fixed_shift" ? "Fixed Shift" : "Active Route"}`}
          tone="default"
        />
        <KpiCard
          label="Projected Total"
          value={formatInr(sim?.metrics.projected_operating_cost_rs)}
          sub={(sim?.metrics.stranded_orders ?? 0) > 0 ? `Includes ${formatInr(sim?.metrics.stranded_retry_exposure_rs)} stranded retry exposure` : "Incurred + remaining expected"}
          tone="teal"
        />
      </div>

      {(sim?.metrics.stranded_orders ?? 0) > 0 && (
        <div role="alert" className="flex gap-2 rounded-md border border-amber-300 bg-amber-50 p-3 text-sm text-amber-900">
          <AlertTriangle className="mt-0.5 h-5 w-5 shrink-0" />
          <div>
            <p className="font-semibold">{sim?.metrics.stranded_orders} parcels require recovery</p>
            <p>Unavailable riders still hold these pending parcels. Their delivery ETAs are suspended until a recovery plan is accepted.</p>
            <p className="mt-1 text-xs break-words">{sim?.stranded_order_ids?.join(", ")}</p>
          </div>
        </div>
      )}

      {/* Main Workspace: Live Animated Map + Disruption Control Centre */}
      {hubWaitingIds.length > 0 && (
        <div role="alert" className="flex gap-2 rounded-md border border-amber-300 bg-amber-50 p-3 text-sm text-amber-900">
          <AlertTriangle className="mt-0.5 h-5 w-5 shrink-0" />
          <div>
            <p className="font-semibold">{hubWaitingIds.length} urgent parcel(s) awaiting hub pickup</p>
            <p>These orders remain unassigned until a route is approved for a rider who can load them at the hub.</p>
            <p className="mt-1 text-xs break-words">{hubWaitingIds.join(", ")}</p>
          </div>
        </div>
      )}
      <div className="grid grid-cols-1 xl:grid-cols-12 gap-4">
        {/* Map + Active Rider Strip */}
        <div className="xl:col-span-7 space-y-3">
          <Card className="overflow-hidden">
            <CardHeader className="flex flex-row flex-wrap items-center justify-between gap-2 py-2.5">
              <div>
                <CardTitle>Simulated rider locations</CardTitle>
                <p className="text-[11px] text-slate-500 mt-0.5">
                  Click any moving rider pill (`R1`–`R4`) to inspect position, load capacity, next ETA, and operating cost.
                </p>
              </div>
              <select
                aria-label="Filter live rider"
                value={selectedRider}
                onChange={(e) => setSelectedRider(e.target.value)}
                className="h-8 rounded-md border border-slate-300 bg-white px-2 text-xs"
              >
                <option value="all">All Riders</option>
                {(sim?.riders ?? []).map((r) => (
                  <option key={r.rider_id} value={r.rider_id}>
                    {r.rider_id} ({r.status.replace(/_/g, " ")})
                  </option>
                ))}
              </select>
            </CardHeader>
            <CardContent className="p-3">
              <RouteMap
                liveSim={sim}
                selectedRider={selectedRider}
                heightClass="h-[460px]"
              />
            </CardContent>
          </Card>

          {/* Compact Fleet Status Table */}
          <Card>
            <CardHeader className="py-2.5">
              <CardTitle>Rider status</CardTitle>
            </CardHeader>
            <CardContent className="p-0 overflow-x-auto">
              <table className="w-full text-xs">
                <thead className="bg-slate-50 border-b border-slate-200 text-slate-600">
                  <tr>
                    <th className="px-3 py-2 text-left">Rider</th>
                    <th className="px-3 py-2 text-left">Status</th>
                    <th className="px-3 py-2 text-left">Next Destination</th>
                    <th className="px-3 py-2 text-right">Done / Total</th>
                    <th className="px-3 py-2 text-right">Rem. Cap</th>
                    <th className="px-3 py-2 text-right">Rem. km</th>
                    <th className="px-3 py-2 text-right">Op. Cost</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-100">
                  {(sim?.riders ?? []).map((r) => (
                    <tr key={r.rider_id} className="hover:bg-slate-50">
                      <td className="px-3 py-2 font-semibold flex items-center gap-1.5">
                        <span
                          className="h-2.5 w-2.5 rounded-full inline-block"
                          style={{ backgroundColor: r.available ? getRiderColor(r.rider_id) : "#DC2626" }}
                        />
                        {r.rider_id}
                      </td>
                      <td className="px-3 py-2">
                        <Badge variant={!r.available ? "red" : r.status === "en_route" ? "teal" : "neutral"}>
                          {r.status.replace(/_/g, " ")}
                        </Badge>
                      </td>
                      <td className="px-3 py-2 text-slate-700">
                        {r.next_destination} <span className="text-slate-400">({r.next_eta_ist})</span>
                      </td>
                      <td className="px-3 py-2 text-right tabular-nums">
                        {r.completed_orders.length} / {r.assigned_orders.length}
                      </td>
                      <td className="px-3 py-2 text-right tabular-nums">
                        {r.remaining_capacity_g.toLocaleString("en-IN")} g
                      </td>
                      <td className="px-3 py-2 text-right tabular-nums">{r.remaining_distance_km}</td>
                      <td className="px-3 py-2 text-right font-medium tabular-nums">
                        {formatInr(r.operating_cost_rs)}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </CardContent>
          </Card>
        </div>

        {/* Right Column: Disruption Control Centre + Proposed Plan A/B/C Preview */}
        <div className="xl:col-span-5 space-y-4">
          {sim && health?.dataset_kind !== "custom" && <IncidentInbox key={sim.sim_id} sim={sim}
            apply={applySimResponse} busy={busy} begin={beginAction} end={endAction} />}
          <Card>
            <CardHeader className="py-2.5">
              <CardTitle className="flex items-center gap-2">
                <ShieldAlert className="h-4 w-4 text-amber-600" /> Simulate a disruption
              </CardTitle>
            </CardHeader>
            <CardContent>
              <p className="mb-3 text-xs text-slate-600">Test how Raahi responds to an incident. These controls create simulated events, not real-world reports.</p>
              <div className="mb-3 rounded-md border border-amber-200 bg-amber-50 p-3 text-xs text-amber-950">
                <div className="font-semibold">Temporary traffic assumptions</div>
                <p className="mt-1">Dispatcher-entered simulation, not a live traffic feed. Overlapping areas use the highest multiplier. Cleared conditions affect future route calculations.</p>
                {sim.active_disruptions.traffic_multipliers.length === 0 ? (
                  <p className="mt-2 text-amber-800">No active traffic assumptions.</p>
                ) : (
                  <ul className="mt-2 space-y-1">
                    {sim.active_disruptions.traffic_multipliers.map((zone, index) => (
                      <li key={`${String(zone.area)}-${String(zone.expires_at_s)}-${index}`} className="flex flex-wrap justify-between gap-2">
                        <span>{String(zone.area)} · {Number(zone.multiplier).toFixed(2)}× travel time</span>
                        <span>Until {String(zone.expires_at_ist)} local time · {Math.max(0, Math.ceil((Number(zone.expires_at_s) - sim.sim_time_s) / 60))} min left</span>
                      </li>
                    ))}
                  </ul>
                )}
              </div>
              <form onSubmit={handleTriggerDisruption} className="space-y-3 text-xs">
                <div>
                  <label className="block font-medium text-slate-700 mb-1">Disruption Event Type</label>
                  <select
                    aria-label="Disruption event type"
                    value={disruptionType}
                    onChange={(e) => setDisruptionType(e.target.value as DisruptionType)}
                    className="w-full h-9 rounded-md border border-slate-300 bg-white px-2.5 text-sm"
                  >
                    <option value="rider_breakdown">1. Rider Breakdown (Physical Handover)</option>
                    <option value="customer_unavailable">2. Customer Unavailable (Window Shift)</option>
                    <option value="traffic_congestion">3. Traffic Congestion (Corridor Multiplier)</option>
                    <option value="road_closure">4. Road Closure (Simulated Graph Exclusion)</option>
                    <option value="urgent_order">5. Urgent Order Insertion</option>
                    <option value="order_cancellation">6. Order Cancellation (Ballast Tracking)</option>
                    <option value="failed_delivery">7. Failed Delivery Attempt</option>
                  </select>
                </div>

                {(disruptionType === "customer_unavailable" ||
                  disruptionType === "order_cancellation" ||
                  disruptionType === "failed_delivery") && (
                  <div>
                    <label className="block font-medium text-slate-700 mb-1">{disruptionType === "order_cancellation" ? "Order to cancel" : "Pending Order"}</label>
                    <select
                      aria-label="Target order"
                      value={validTargetOrderId}
                      onChange={(e) => setTargetOrderId(e.target.value)}
                      className="w-full h-9 rounded-md border border-slate-300 bg-white px-2 text-xs"
                    >
                      <option value="" disabled>{pendingOrderOptions.length ? "Select an eligible order" : "No eligible orders"}</option>
                      {pendingOrderOptions.map((o) => (
                        <option key={o.order_id} value={o.order_id}>
                          {o.order_id} ({o.entrance_id})
                        </option>
                      ))}
                    </select>
                  </div>
                )}

                {disruptionType === "customer_unavailable" && (
                  <div className="grid grid-cols-2 gap-2">
                    <div>
                      <label className="block font-medium text-slate-700 mb-1">New Start (local time)</label>
                      <input
                        type="text"
                        value={newStartIst}
                        onChange={(e) => setNewStartIst(e.target.value)}
                        className="w-full h-8 rounded-md border border-slate-300 px-2"
                      />
                    </div>
                    <div>
                      <label className="block font-medium text-slate-700 mb-1">New End (local time)</label>
                      <input
                        type="text"
                        value={newEndIst}
                        onChange={(e) => setNewEndIst(e.target.value)}
                        className="w-full h-8 rounded-md border border-slate-300 px-2"
                      />
                    </div>
                  </div>
                )}

                {disruptionType === "traffic_congestion" && (
                  <div className="grid grid-cols-3 gap-2">
                    <div>
                      <label className="block font-medium text-slate-700 mb-1">Corridor / Area</label>
                      <select
                        value={activeTrafficArea}
                        onChange={(e) => setTrafficArea(e.target.value)}
                        className="w-full h-8 rounded-md border border-slate-300 bg-white px-2"
                      >
                        {!regional && <><option value="HSR">HSR Layout</option>
                        <option value="Koramangala">Koramangala</option>
                        <option value="BTM">BTM Layout</option></>}
                        <option value="ALL">Entire Hub</option>
                        {regional && nodes.map(id => <option key={id} value={id}>{id}</option>)}
                      </select>
                    </div>
                    <div>
                      <label className="block font-medium text-slate-700 mb-1">Multiplier (×)</label>
                      <input
                        type="number"
                        step="0.1"
                        min="1.1"
                        max="4.0"
                        value={trafficMult}
                        onChange={(e) => setTrafficMult(e.target.value)}
                        className="w-full h-8 rounded-md border border-slate-300 px-2"
                      />
                    </div>
                    <div>
                      <label className="block font-medium text-slate-700 mb-1">Duration (min)</label>
                      <input
                        type="number"
                        min="5"
                        max="480"
                        value={trafficDurMin}
                        onChange={(e) => setTrafficDurMin(e.target.value)}
                        className="w-full h-8 rounded-md border border-slate-300 px-2"
                      />
                    </div>
                  </div>
                )}

                {disruptionType === "rider_breakdown" && (
                  <div>
                    <label className="block font-medium text-slate-700 mb-1">Rider to Mark Unavailable</label>
                    <select
                      aria-label="Breakdown rider"
                      value={activeBreakdownRider}
                      onChange={(e) => setBreakdownRider(e.target.value)}
                      className="w-full h-9 rounded-md border border-slate-300 bg-white px-2 text-xs"
                    >
                      {(sim?.riders ?? [])
                        .filter((r) => r.available)
                        .map((r) => (
                          <option key={r.rider_id} value={r.rider_id}>
                            {r.rider_id} ({r.pending_orders.length} pending parcel(s))
                          </option>
                        ))}
                    </select>
                  </div>
                )}

                {disruptionType === "road_closure" && (
                  <div className="grid grid-cols-2 gap-2">
                    <div>
                      <label className="block font-medium text-slate-700 mb-1">From Node</label>
                      <select value={fromNode} aria-label="From node" onChange={(e) => setClosureFrom(e.target.value)} className="w-full h-8 rounded-md border border-slate-300 px-2">
                        {nodes.map(id => <option key={id} value={id}>{id}</option>)}
                      </select>
                    </div>
                    <div>
                      <label className="block font-medium text-slate-700 mb-1">To Node</label>
                      <select value={toNode} aria-label="To node" onChange={(e) => setClosureTo(e.target.value)} className="w-full h-8 rounded-md border border-slate-300 px-2">
                        {nodes.filter(id => id !== fromNode).map(id => <option key={id} value={id}>{id}</option>)}
                      </select>
                    </div>
                  </div>
                )}

                {disruptionType === "urgent_order" && (
                  <div className="grid grid-cols-2 gap-2">
                    <input
                      type="text"
                      value={urgOrderId}
                      onChange={(e) => setUrgOrderId(e.target.value)}
                      placeholder="Order ID"
                      className="h-8 rounded-md border border-slate-300 px-2"
                    />
                    <input
                      type="text"
                      value={urgEntranceId}
                      onChange={(e) => setUrgEntranceId(e.target.value)}
                      placeholder="Entrance ID"
                      className="h-8 rounded-md border border-slate-300 px-2"
                    />
                    <input
                      type="text"
                      value={urgLat}
                      onChange={(e) => setUrgLat(e.target.value)}
                      placeholder="Lat"
                      className="h-8 rounded-md border border-slate-300 px-2"
                    />
                    <input
                      type="text"
                      value={urgLon}
                      onChange={(e) => setUrgLon(e.target.value)}
                      placeholder="Lon"
                      className="h-8 rounded-md border border-slate-300 px-2"
                    />
                    <input
                      type="number"
                      value={urgWeightG}
                      onChange={(e) => setUrgWeightG(e.target.value)}
                      placeholder="Weight g"
                      className="h-8 rounded-md border border-slate-300 px-2"
                    />
                    <select
                      value={urgPayment}
                      onChange={(e) => setUrgPayment(e.target.value as "COD" | "prepaid")}
                      className="h-8 rounded-md border border-slate-300 bg-white px-2"
                    >
                      <option value="COD">COD</option>
                      <option value="prepaid">Prepaid</option>
                    </select>
                    <input
                      type="text"
                      value={urgWinStart}
                      onChange={(e) => setUrgWinStart(e.target.value)}
                      placeholder="Start local time"
                      className="h-8 rounded-md border border-slate-300 px-2"
                    />
                    <input
                      type="text"
                      value={urgWinEnd}
                      onChange={(e) => setUrgWinEnd(e.target.value)}
                      placeholder="End local time"
                      className="h-8 rounded-md border border-slate-300 px-2"
                    />
                  </div>
                )}

                {disruptionType === "failed_delivery" && (
                  <div>
                    <label className="block font-medium text-slate-700 mb-1">Failure Reason</label>
                    <input
                      type="text"
                      value={failReason}
                      onChange={(e) => setFailReason(e.target.value)}
                      className="w-full h-8 rounded-md border border-slate-300 px-2"
                    />
                  </div>
                )}

                <div className="flex flex-wrap items-center gap-2 pt-1">
                  <Button type="submit" size="sm" variant="primary" disabled={busy || !sim || (targetRequired && !validTargetOrderId) || (disruptionType === "road_closure" && (!fromNode || !toNode)) || (disruptionType === "rider_breakdown" && !activeBreakdownRider)}>
                    Trigger Disruption &amp; Compute Proposal
                  </Button>
                  {(sim?.can_restore_previous || sim?.restore_block_reason) && (
                    <Button
                      type="button"
                      size="sm"
                      variant="outline"
                      onClick={() => handleProposalAction("restore")}
                      disabled={busy || !sim?.can_restore_previous}
                      title={sim?.restore_block_reason ?? undefined}
                    >
                      <Undo2 className="h-3.5 w-3.5" /> Restore Previous Plan
                    </Button>
                  )}
                </div>
                {sim?.restore_block_reason && (
                  <p className="text-xs text-amber-700" role="status">{sim.restore_block_reason}</p>
                )}
              </form>
            </CardContent>
          </Card>

          {/* Pending Rolling-Horizon Proposal & Scenario A/B/C Financial Analysis */}
          {prop && (
            <Card className="border-amber-300 bg-amber-50/40" data-testid="pending-proposal-card">
              <CardHeader className="py-2.5 border-amber-200 flex flex-row items-center justify-between gap-2">
                <div>
                  <CardTitle className="text-amber-950">Proposed Route Reoptimisation</CardTitle>
                  <p className="text-[11px] text-amber-800">{prop.trigger_event}</p>
                </div>
                <Badge variant="amber">Pending Dispatcher Review</Badge>
              </CardHeader>
              <CardContent className="space-y-3 text-xs">
                {prop.incident_changes && <div className="space-y-2">
                  <p className="font-semibold">{prop.incident_affected?.length} affected · {prop.service_recovery?.rescued_orders ?? 0} recovered · {prop.scenario_c.unassigned_orders} unassigned</p>
                  <p>{prop.scenario_c.unassigned_orders ? "Partial recovery" : "All outstanding parcels covered"} · {prop.explanation.reason}</p>
                  <p>{prop.explanation.constraints_considered.join(" · ")}</p>
                  {prop.handover_orders.length > 0 && <p className="text-amber-900">Physical handover required · {prop.handover_orders.join(", ")}. Approval records a simulated transfer only.</p>}
                  <div className="max-h-52 overflow-auto rounded border bg-white p-2">
                    <table className="w-full">
                      <thead><tr className="text-left"><th>Parcel</th><th>Before</th><th>Proposed</th></tr></thead>
                      <tbody>{prop.incident_changes.map(row => <tr key={row.order_id}>
                        <td>{row.order_id}</td><td>{row.before.join(" · ")}</td><td>{row.after?.join(" · ") ?? "Unassigned"}</td>
                      </tr>)}</tbody>
                    </table>
                  </div>
                </div>}
                {prop.operational_exception && (
                  <div className="rounded-md border border-red-300 bg-red-50 p-2.5 text-red-900">
                    <div className="font-semibold flex items-center gap-1">
                      <AlertTriangle className="h-3.5 w-3.5" /> Operational Exception (
                      {prop.operational_exception.unassigned_count} unassigned)
                    </div>
                    <p className="mt-0.5 text-[11px]">{prop.operational_exception.recommended_action}</p>
                  </div>
                )}

                {prop.cost_analysis.savings_suppressed && (
                  <div className="rounded-md border border-slate-300 bg-white px-2.5 py-1.5 text-[11px] text-slate-700">
                    {prop.cost_analysis.suppression_reason}
                  </div>
                )}

                <div className="overflow-x-auto bg-white rounded-md border border-slate-200">
                  <table className="w-full text-xs">
                    <thead className="bg-slate-50 border-b border-slate-200 text-slate-600">
                      <tr>
                        <th className="px-2.5 py-1.5 text-left">Metric</th>
                        <th className="px-2.5 py-1.5 text-right">A (Pre)</th>
                        <th className="px-2.5 py-1.5 text-right">B (Fallback)</th>
                        <th className="px-2.5 py-1.5 text-right">C (Optimised)</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-slate-100 tabular-nums">
                      <tr>
                        <td className="px-2.5 py-1.5 font-medium">Distance (km)</td>
                        <td className="px-2.5 py-1.5 text-right">{prop.scenario_a.distance_km}</td>
                        <td className="px-2.5 py-1.5 text-right">{prop.scenario_b.distance_km}</td>
                        <td className="px-2.5 py-1.5 text-right font-semibold">{prop.scenario_c.distance_km}</td>
                      </tr>
                      <tr>
                        <td className="px-2.5 py-1.5 font-medium">Rider Time (min)</td>
                        <td className="px-2.5 py-1.5 text-right">{prop.scenario_a.rider_min}</td>
                        <td className="px-2.5 py-1.5 text-right">{prop.scenario_b.rider_min}</td>
                        <td className="px-2.5 py-1.5 text-right font-semibold">{prop.scenario_c.rider_min}</td>
                      </tr>
                      <tr>
                        <td className="px-2.5 py-1.5 font-medium">Transfer Cost</td>
                        <td className="px-2.5 py-1.5 text-right">{formatInr(prop.scenario_a.transfer_cost_rs)}</td>
                        <td className="px-2.5 py-1.5 text-right">{formatInr(prop.scenario_b.transfer_cost_rs)}</td>
                        <td className="px-2.5 py-1.5 text-right">{formatInr(prop.scenario_c.transfer_cost_rs)}</td>
                      </tr>
                      <tr>
                        <td className="px-2.5 py-1.5 font-medium">Unassigned / Late</td>
                        <td className="px-2.5 py-1.5 text-right">
                          {prop.scenario_a.unassigned_orders} / {prop.scenario_a.delayed_deliveries}
                        </td>
                        <td className="px-2.5 py-1.5 text-right text-red-700 font-semibold">
                          {prop.scenario_b.unassigned_orders} / {prop.scenario_b.delayed_deliveries}
                        </td>
                        <td className="px-2.5 py-1.5 text-right text-teal-700 font-semibold">
                          {prop.scenario_c.unassigned_orders} / {prop.scenario_c.delayed_deliveries}
                        </td>
                      </tr>
                      <tr className="bg-slate-50 font-semibold">
                        <td className="px-2.5 py-1.5">Total Cost</td>
                        <td className="px-2.5 py-1.5 text-right">{formatInr(prop.scenario_a.total_cost_rs)}</td>
                        <td className="px-2.5 py-1.5 text-right text-red-700">{formatInr(prop.scenario_b.total_cost_rs)}</td>
                        <td className="px-2.5 py-1.5 text-right text-teal-700">{formatInr(prop.scenario_c.total_cost_rs)}</td>
                      </tr>
                    </tbody>
                  </table>
                </div>

                <div className="grid grid-cols-3 gap-2 text-center bg-white rounded-md border border-slate-200 p-2">
                  <div>
                    <div className="text-[10px] text-slate-500">Impact (B − A)</div>
                    <div className="font-semibold text-red-700">{formatInr(prop.cost_analysis.disruption_impact_rs)}</div>
                  </div>
                  <div>
                    <div className="text-[10px] text-slate-500">{prop.cost_analysis.savings_suppressed ? "Projected Difference (B - C)" : "Estimated Loss Avoided (B - C)"}</div>
                    <div className={"font-semibold " + (prop.cost_analysis.savings_suppressed ? "text-slate-900" : prop.cost_analysis.estimated_loss_avoided_rs >= 0 ? "text-teal-700" : "text-red-700")}>{formatInr(prop.cost_analysis.estimated_loss_avoided_rs)}</div>
                  </div>
                  <div>
                    <div className="text-[10px] text-slate-500">Residual (C − A)</div>
                    <div className="font-semibold text-slate-900">{formatInr(prop.cost_analysis.residual_disruption_cost_rs)}</div>
                  </div>
                </div>

                {/* Service Recovery Economics (Phase 5) */}
                {prop.service_recovery && (
                  <div
                    data-testid="service-recovery-card"
                    className="rounded-md border border-slate-200 bg-white p-2.5 space-y-2 text-[11px]"
                  >
                    <div className="flex flex-wrap items-center justify-between gap-2 font-semibold text-slate-900">
                      <span>Service Recovery Economics</span>
                      <Badge variant={prop.service_recovery.rescued_orders > 0 ? "teal" : "neutral"}>
                        {prop.service_recovery.rescued_orders} / {prop.service_recovery.unassigned_before_recovery} rescued ({prop.service_recovery.recovery_pct}%)
                      </Badge>
                    </div>
                    <div className="grid grid-cols-2 gap-x-3 gap-y-1 text-slate-600 tabular-nums">
                      <div>
                        Orig. Outstanding: <b>{prop.service_recovery.original_outstanding_orders}</b>
                      </div>
                      <div>
                        Remaining Unassigned: <b>{prop.service_recovery.remaining_unassigned_orders}</b>
                      </div>
                      <div>
                        Immediate Op. Spend (B → C):{" "}
                        <b>{formatInr(prop.service_recovery.additional_recovery_expenditure_rs)}</b>
                      </div>
                      <div>
                        Add&apos;l Cost / Rescued Parcel:{" "}
                        <b>
                          {prop.service_recovery.additional_cost_per_rescued_parcel_rs !== null
                            ? formatInr(prop.service_recovery.additional_cost_per_rescued_parcel_rs)
                            : "—"}
                        </b>
                      </div>
                      <div>
                        Future Retry Exp. (B vs C):{" "}
                        <b>
                          {formatInr(prop.service_recovery.estimated_future_retry_expenditure_b_rs)} vs{" "}
                          {formatInr(prop.service_recovery.estimated_future_retry_expenditure_c_rs)}
                        </b>
                      </div>
                      <div>
                        Handover Transfer Spend:{" "}
                        <b>{formatInr(prop.service_recovery.additional_handover_expenditure_rs)}</b>
                      </div>
                    </div>
                    <div className="flex flex-wrap items-center gap-2 pt-1 border-t border-slate-100">
                      <label className="text-slate-600">Unresolved future cost (₹/parcel):</label>
                      <input
                        aria-label="Unresolved future cost"
                        type="number"
                        min="0"
                        step="5"
                        value={unresolvedFutureCost}
                        onChange={(e) => setUnresolvedFutureCost(e.target.value)}
                        className="w-20 h-7 rounded border border-slate-300 px-2 text-xs"
                      />
                      <Button
                        type="button"
                        size="sm"
                        variant="outline"
                        disabled={busy}
                        onClick={async () => {
                          const cost = Number(unresolvedFutureCost);
                          if (!unresolvedFutureCost.trim() || !Number.isFinite(cost) || cost < 0) {
                            setBanner({ kind: "err", text: "Enter a finite, non-negative unresolved parcel cost." });
                            return;
                          }
                          if (!beginAction()) return;
                          setBanner(null);
                          try {
                            const r = await api.recalculateProposalRecovery(prop.proposal_id, cost);
                            applySimResponse(r.simulation);
                          } catch (err) {
                            setBanner({ kind: "err", text: err instanceof ApiError ? err.message : "Recovery cost update failed." });
                            void refetchSim();
                          } finally {
                            endAction();
                          }
                        }}
                      >
                        Update Recovery View
                      </Button>
                    </div>
                    <div className="text-[10px] text-slate-500">{prop.service_recovery.policy_note}</div>
                  </div>
                )}

                <div className="flex flex-wrap items-center gap-2">
                  <Button
                    size="sm"
                    variant="primary"
                    onClick={() => handleProposalAction("accept")}
                    disabled={busy || staleProposal}
                  >
                    <CheckCircle2 className="h-3.5 w-3.5" /> {busy ? "Working…" : "Accept Revised Plan"}
                  </Button>
                  <Button
                    size="sm"
                    variant="outline"
                    onClick={() => handleProposalAction("reject")}
                    disabled={busy}
                  >
                    <XCircle className="h-3.5 w-3.5" /> Reject Proposal
                  </Button>
                </div>
              </CardContent>
            </Card>
          )}

          {/* Explainable Decision Panel */}
          {latestDecision && (
            <Card>
              <CardHeader className="py-2.5">
                <CardTitle>Decision Explanation ({latestDecision.decision_id})</CardTitle>
              </CardHeader>
              <CardContent className="text-xs space-y-2">
                <div className="grid grid-cols-2 gap-x-3 gap-y-1">
                  <div>Trigger: <b>{latestDecision.triggering_event}</b></div>
                  <div>Target: <b>{latestDecision.affected_entity}</b></div>
                  <div>Before: <b>{latestDecision.previous_assignment}</b></div>
                  <div>After: <b>{latestDecision.new_assignment}</b></div>
                  <div>ETA: <b>{latestDecision.previous_eta_ist} → {latestDecision.updated_eta_ist}</b></div>
                  <div>
                    Fail Risk:{" "}
                    <b>
                      {(latestDecision.previous_failure_prob * 100).toFixed(1)}% →{" "}
                      {(latestDecision.updated_failure_prob * 100).toFixed(1)}%
                    </b>
                  </div>
                  <div>Δ Dist / Cost: <b>{latestDecision.additional_distance_km} km / {formatInr(latestDecision.additional_operating_cost_rs)}</b></div>
                  <div>Retry Avoided / Net: <b>{formatInr(latestDecision.expected_retry_cost_avoided_rs)} / {formatInr(latestDecision.net_expected_benefit_rs)}</b></div>
                </div>
                <div className="rounded bg-slate-50 p-2 text-[11px] text-slate-700">
                  <div><b>Reason:</b> {latestDecision.reason}</div>
                  <div className="mt-1 text-slate-500">
                    <b>Constraints:</b> {latestDecision.constraints_considered.join(" · ")}
                  </div>
                </div>
              </CardContent>
            </Card>
          )}
        </div>
      </div>

      {/* Bottom Grid: Customer Portal Links & Inbox + Event Timeline */}
      <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
        <Card>
          <CardHeader className="py-2.5 flex flex-row items-center justify-between gap-2">
            <CardTitle>Customer requests and tracking links</CardTitle>
            <Badge variant="neutral">{currentTokens.length} orders</Badge>
          </CardHeader>
          <CardContent className="space-y-3 text-xs">
            <div className="flex flex-wrap items-end gap-2">
              <label className="flex-1 min-w-32">Search order ID
                <input type="search" value={customerSearch} onChange={e => setCustomerSearch(e.target.value)}
                  placeholder="e.g. A120" className="mt-1 block w-full h-9 rounded-md border border-slate-300 px-2 text-sm" />
              </label>
              <label className="flex-1 min-w-40">Choose order
                <select value={selectedCustomer?.order_id ?? ""} onChange={e => setCustomerOrder(e.target.value)}
                  disabled={!matchingTokens.length} className="mt-1 block w-full h-9 rounded-md border border-slate-300 bg-white px-2 text-sm">
                  {!matchingTokens.length && <option value="">No matching orders</option>}
                  {matchingTokens.map(t => <option key={t.token} value={t.order_id}>{t.order_id} - {sim.order_statuses?.[t.order_id] ?? t.status}</option>)}
                </select>
              </label>
              {selectedCustomer && <Link href={`/customer/track/${selectedCustomer.token}`} target="_blank" rel="noopener noreferrer"
                className="inline-flex h-9 items-center gap-1 rounded-md bg-teal-700 px-3 text-white font-medium hover:bg-teal-800">
                Open tracking <ExternalLink className="h-3 w-3" />
              </Link>}
            </div>
            {!currentTokens.length && <p role="status" className="text-slate-500">Waiting for customer links for the active batch.</p>}
            {(sim?.customer_requests ?? []).length === 0 ? (
              <div className="text-slate-500 py-2">
                No incoming customer portal requests yet. Choose an order above to test confirmation, landmark, or slot change.
              </div>
            ) : (
              <div className="space-y-1.5 max-h-48 overflow-y-auto">
                {sim?.customer_requests.map((cr) => (
                  <div key={cr.request_id} className="rounded border border-slate-200 p-2 bg-slate-50/70">
                    <div className="flex items-center justify-between font-medium text-slate-900">
                      <span>{cr.order_id} · {cr.action}</span>
                      <span className="text-[11px] text-slate-500">{cr.sim_time_ist} local time</span>
                    </div>
                    <div className="text-slate-600 mt-0.5">{cr.summary}</div>
                  </div>
                ))}
              </div>
            )}
          </CardContent>
        </Card>

        <Card>
          <CardHeader className="py-2.5">
            <CardTitle>Delivery event history</CardTitle>
          </CardHeader>
          <CardContent className="max-h-64 overflow-y-auto space-y-1.5 text-xs">
            {(sim?.timeline ?? []).map((ev) => (
              <div key={ev.event_id} className="border-l-2 border-teal-600 pl-2.5 py-1">
                <div className="flex items-center justify-between gap-2 font-medium text-slate-900">
                  <span>{ev.title}</span>
                  <span className="text-[11px] text-slate-500 tabular-nums">{ev.sim_time_ist} local time</span>
                </div>
                <div className="text-slate-600 text-[11px]">{ev.summary}</div>
              </div>
            ))}
          </CardContent>
        </Card>
      </div>
    </div>
  );
}
