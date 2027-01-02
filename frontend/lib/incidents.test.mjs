import test from "node:test";
import assert from "node:assert/strict";
import { findRoadSegment, roadSegmentKey, reportableRoadSegments, incidentSubmissionAttempt } from "./incidents.ts";

const a = {from_loc: "A", entrance_id: "B"};
const b = {from_loc: "B", entrance_id: "C"};
const c = {from_loc: "C", entrance_id: "D"};

test("road selection survives index shifts and refuses a disappeared segment", () => {
  const key = roadSegmentKey(b);
  assert.deepEqual(findRoadSegment([a, b, c], key), b);
  assert.deepEqual(findRoadSegment([b, c], key), b);
  assert.equal(findRoadSegment([a, c], key), undefined);
  assert.deepEqual(reportableRoadSegments([a, b, b, {from_loc: null, entrance_id:"E"}]), [a,b]);
});

test("use the same key for a retry, but a new key after a successful report", () => {
  let counter = 0;
  const next = () => `key-${++counter}`;
  const first = incidentSubmissionAttempt(null, "same-payload", next);
  assert.equal(incidentSubmissionAttempt(first, "same-payload", next), first);
  assert.notEqual(incidentSubmissionAttempt(null, "same-payload", next).key, first.key);
  assert.notEqual(incidentSubmissionAttempt(first, "changed-payload", next).key, first.key);
});
