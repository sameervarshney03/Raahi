import type { SimulationStateResponse } from "@/types/raahi";

type SnapshotVersion = { snapshot_revision?: string };

function validRevision(value: unknown): value is string {
  return typeof value === "string" && /^[0-9]+$/.test(value);
}

// All channels share this comparison. Simulation time is not a revision:
// actions can change state at the same time, and resets move the clock backward.
export function newestSimulationSnapshot<T extends SnapshotVersion>(
  previous: T | undefined,
  next: T
): T {
  if (!previous) return next;
  if (!validRevision(previous.snapshot_revision)) return next;
  if (!validRevision(next.snapshot_revision)) return previous;
  return BigInt(next.snapshot_revision) > BigInt(previous.snapshot_revision) ? next : previous;
}

export function simulationPollInterval(
  status: SimulationStateResponse["status"] | undefined,
  streamConnected: boolean
): number | false {
  if (streamConnected && status === "running") return false;
  return status === "running" ? 1_500 : 3_000;
}

export function isSimulationSnapshot(value: unknown): value is SimulationStateResponse {
  if (typeof value !== "object" || value === null) return false;
  const v = value as Partial<SimulationStateResponse>;
  return typeof v.sim_id === "string" &&
    typeof v.batch_id === "string" &&
    typeof v.sim_time_s === "number" &&
    ["idle", "running", "paused", "completed"].includes(v.status ?? "") &&
    typeof v.metrics === "object" && v.metrics !== null &&
    Array.isArray(v.riders) && Array.isArray(v.timeline) &&
    (v.snapshot_revision === undefined || validRevision(v.snapshot_revision));
}
