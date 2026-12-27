import test from "node:test";
import assert from "node:assert/strict";
import { reviewWorkload } from "./workload.ts";

const route = (rider_id, paid_min, parcel_count, stop_count, peak_load_g) => ({
  rider_id, paid_min, parcel_count, stop_count, peak_load_g, capacity_g: 1000, distance_km: 2,
});

test("rank by planned route time rather than parcel count, including idle riders", () => {
  const input = [route("R1", 10, 5, 1, 800), route("R2", 40, 2, 2, 1000), route("R3", 0, 0, 0, 0)];
  const review = reviewWorkload(input);
  assert.equal(review.busiest, "R2");
  assert.equal(review.spreadMin, 40);
  assert.equal(review.averageMin, 50 / 3);
  assert.equal(review.idleCount, 1);
  assert.deepEqual(review.rows.map(r => r.loadPct), [100, 80, 0]);
  assert.equal(input[0].rider_id, "R1");
});

test("empty and idle-only plans do not invent a busiest rider", () => {
  assert.equal(reviewWorkload([]), null);
  const review = reviewWorkload([{...route("R1", 0, 0, 0, 0), capacity_g: 0}]);
  assert.equal(review.busiest, null);
  assert.equal(review.rows[0].loadPct, null);
  assert.equal(review.spreadMin, 0);
});
