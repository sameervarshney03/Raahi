import test from "node:test";
import assert from "node:assert/strict";
import { explainSavings } from "./savings.ts";

const base = { plan_key:"S1", is_feasible:true, is_complete:true, original_count:10,
  assigned_count:10, total_km:18, expected_failures:2, travel_rs:80, labour_rs:400,
  retry_rs:120, contact_rs:0 };
const plan = {...base, plan_key:"D", travel_rs:60, contact_rs:5, retry_rs:60};
const data = { primary_baseline:"S1", plans:[base, plan],
  headline_savings_primary:{estimated_saving_total_rs:75} };

test("component savings preserve added contact cost and fixed payroll", () => {
  assert.deepEqual(explainSavings(data).rows.map(r=>r.saving), [20,0,60,-5]);
  const loss = {...data, plans:[base,{...plan,travel_rs:150}],
    headline_savings_primary:{estimated_saving_total_rs:-15}};
  assert.equal(explainSavings(loss).total,-15);
});
test("prevent misleading savings for stale, partial or inconsistent plans", () => {
  for (const change of [{stale_plans:true},{plans:[base]}, {plans:[base,{...plan,assigned_count:9}]},
    {plans:[base,{...plan,is_feasible:false}]},{plans:[base,{...plan,travel_rs:99}]},
    {headline_savings_primary:{suppressed:true}}]) assert.ok(explainSavings({...data,...change}).error);
});
