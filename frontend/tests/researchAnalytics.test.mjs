import { test } from "node:test";
import assert from "node:assert/strict";
import { aggregateResearchReport, compareHistoricalCost, DEFAULT_ASSUMPTIONS, selectResearchCohort, validResearchAssumptions } from "../lib/researchAnalytics.ts";

const total = (travel_s, geodesic_km) => ({travel_s,geodesic_km,planned_elapsed_s:travel_s});
const summary = { routes:2, paired_routes:1, paired_stops:10, paired_parcel_entries:15,
  totals:{recorded:total(7200,60),nearest:total(7000,55),raahi:total(3600,40)},
  feasible_routes:{recorded:1,nearest:1,raahi:1},travel_reduction_vs_recorded_pct:50,
  travel_reduction_vs_nearest_pct:48.6,wins_vs_recorded:1,wins_vs_nearest:1 };
const metric = { n:100, failures:2, prevalence:.02, average_precision:.2, roc_auc:.7, brier:.01,
  secret_order_id:"do-not-export" };
const routing = {dataset:"demo historical route",overall:summary,by_city:{Austin:summary},raw_coordinates:[1,2]};
const risk = {dataset:"demo historical risk", selected_model:"test",test:{selected_model:metric,city_prior:metric,global_prior:metric},
  by_city:{Austin:{model:metric,city_prior:metric},Seattle:{model:metric,city_prior:metric}}, private_rows:["do-not-export"]};

test("independent city availability and no fallbacks",()=>{
  assert.equal(selectResearchCohort("",risk,routing).routing,summary);
  assert.equal(selectResearchCohort("Austin",risk,routing).globalPrior,undefined);
  assert.equal(selectResearchCohort("Seattle",risk,routing).routing,undefined);
  assert.equal(selectResearchCohort("Seattle",risk,routing).risk,metric);
  assert.equal(selectResearchCohort("Bengaluru",risk,routing).risk,undefined);
});
test("cost assumptions are unit-consistent, signed and bounded",()=>{
  assert.deepEqual(compareHistoricalCost(summary,{distanceMultiplier:1.5,kmPerLitre:10,kgCo2PerLitre:2,usdPerHour:25}),
    {hours:1,km:30,litres:3,kgCo2:6,usdTimeValue:25});
  assert.equal(compareHistoricalCost({...summary,totals:{...summary.totals,raahi:total(9000,70)}},DEFAULT_ASSUMPTIONS).hours,-.5);
  assert.equal(compareHistoricalCost({...summary,paired_routes:0},DEFAULT_ASSUMPTIONS),null);
  assert.equal(compareHistoricalCost(summary,{...DEFAULT_ASSUMPTIONS,kmPerLitre:0}),null);
  assert.equal(validResearchAssumptions({...DEFAULT_ASSUMPTIONS,usdPerHour:NaN}),false);
  assert.equal(compareHistoricalCost(undefined,DEFAULT_ASSUMPTIONS),null);
});
test("export contains only allowlisted aggregate fields and correct missing cohorts",()=>{
  const result=aggregateResearchReport("Austin",risk,routing,DEFAULT_ASSUMPTIONS);
  assert.equal(result.routing.matched_routes,1);
  assert.equal(result.risk.selected_model.n,100);
  assert.doesNotMatch(JSON.stringify(result),/do-not-export|raw_coordinates|private_rows|secret_order_id/);
  const seattle=aggregateResearchReport("Seattle",risk,routing,DEFAULT_ASSUMPTIONS);
  assert.equal(seattle.routing.methods,null);
  assert.equal(seattle.illustrative_difference,null);
  assert.equal(seattle.risk.selected_model.n,100);
  const zero=aggregateResearchReport("",risk,{...routing,overall:{...summary,paired_routes:0}},DEFAULT_ASSUMPTIONS);
  assert.equal(zero.routing.methods,null);
  assert.equal(zero.routing.reduction_vs_recorded_pct,null);
});


test("malformed legacy risk response does not crash the cohort selector",()=>{
  assert.equal(selectResearchCohort("",{test:null,by_city:null},undefined).risk,undefined);
  assert.equal(selectResearchCohort("Austin",{test:null,by_city:null},undefined).risk,undefined);
});
