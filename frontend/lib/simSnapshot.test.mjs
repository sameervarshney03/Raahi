import test from "node:test";
import assert from "node:assert/strict";
import { newestSimulationSnapshot, simulationPollInterval, isSimulationSnapshot } from "./simSnapshot.ts";

const view = (revision, status = "running", id = "sim-before", time = 36000) => ({
  snapshot_revision: revision, status, sim_id: id, batch_id: "batch",
  sim_time_s: time, metrics: {}, riders: [], timeline: [],
});

test("late polling and stream frames cannot overwrite an acknowledged mutation", () => {
  const accepted = view("1800000000000000102", "paused");
  const stale = view("1800000000000000101");
  assert.equal(newestSimulationSnapshot(accepted, stale), accepted);
  assert.equal(newestSimulationSnapshot(stale, accepted), accepted);
});

test("same simulated time can have multiple distinct revisions", () => {
  const pending = { ...view("1800000000000000101"), pending_proposal: { proposal_id: "P" } };
  const decided = { ...view("1800000000000000102"), pending_proposal: null };
  assert.equal(newestSimulationSnapshot(pending, decided), decided);
  assert.equal(newestSimulationSnapshot(decided, pending), decided);
});

test("reset can move time backward but old-session frames cannot undo reset", () => {
  const before = view("1800000000000000102", "running", "sim-before", 40000);
  const reset = view("1800000000000000103", "idle", "sim-after", 32400);
  assert.equal(newestSimulationSnapshot(before, reset), reset);
  assert.equal(newestSimulationSnapshot(reset, before), reset);
});

test("invalid or legacy snapshots cannot overwrite revisioned state", () => {
  const current = view("1800000000000000102");
  for (const revision of [undefined, "", "not-a-number"]) {
    assert.equal(newestSimulationSnapshot(current, view(revision)), current);
  }
  assert.equal(newestSimulationSnapshot(undefined, current), current);
  assert.equal(newestSimulationSnapshot(view(undefined), current), current);
});

test("paused, idle and completed simulations still poll for customer changes", () => {
  for (const state of ["paused", "idle", "completed", undefined]) {
    assert.equal(simulationPollInterval(state, false), 3000);
    assert.equal(simulationPollInterval(state, true), 3000);
  }
  assert.equal(simulationPollInterval("running", false), 1500);
  assert.equal(simulationPollInterval("running", true), false);
});

test("malformed SSE frames cannot be treated as simulation snapshots", () => {
  for (const bad of [null, {}, [], { sim_id: "x" }, view("bad"), view("1", "unknown")]) {
    assert.equal(isSimulationSnapshot(bad), false);
  }
  assert.equal(isSimulationSnapshot(view("1800000000000000102")), true);
});

test("customer tracking response uses the same revision ordering", () => {
  const delivered = { snapshot_revision: "1800000000000000102", delivery_status: "delivered" };
  const old = { snapshot_revision: "1800000000000000101", delivery_status: "pending" };
  assert.equal(newestSimulationSnapshot(delivered, old), delivered);
});
