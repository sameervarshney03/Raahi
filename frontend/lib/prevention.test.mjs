import test from "node:test";
import assert from "node:assert/strict";
import { preventionAction, parseWindow, windowError } from "./prevention.ts";

const row = {confirmed:false, fit_status:"fits_route", suggested_window_ist:"16:00–18:00", current_prob:0.7, suggested_prob:0.4};
test("planner windows load with either separator", () => {
  for (const text of ["16:00–18:00", "16:00-18:00"])
    assert.deepEqual(parseWindow(text), ["16:00","18:00"]);
  for (const text of ["—","16:60–18:00","16:00–16:00","20:00–18:00"])
    assert.equal(parseWindow(text), null);
});
test("only feasible improvements prompt a new confirmation", () => {
  assert.equal(preventionAction(row),"Confirm availability");
  assert.equal(preventionAction({...row,confirmed:true}),"Confirmed");
  for (const change of [{fit_status:"blocked_by_group_window"},{fit_status:"route_conflict"},
    {fit_status:"no_better_slot"},{suggested_prob:0.7},{suggested_window_ist:"—"}])
    assert.equal(preventionAction({...row,...change}),"Manual review");
});
test("touching windows do not overlap", () => {
  assert.ok(windowError("14:00","16:00","16:00-18:00"));
  assert.ok(windowError("18:00","19:00","16:00-18:00"));
  assert.equal(windowError("15:00","17:00","16:00-18:00"),"");
});
