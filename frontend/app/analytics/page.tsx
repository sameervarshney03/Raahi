"use client";

import { useState } from "react";
import Link from "next/link";
import { ArrowRight, ChartNoAxesCombined, Database, Download, ShieldCheck } from "lucide-react";
import { useAmazonEvidence, useAmazonRouting, useHealth, usePlansCompare, useScenarios } from "@/hooks/useRaahi";
import { Card, CardContent, CardHeader, CardTitle, Badge, Button } from "@/components/ui/primitives";
import { aggregateResearchReport, compareHistoricalCost, DEFAULT_ASSUMPTIONS, ASSUMPTION_LIMITS, validResearchAssumptions, selectResearchCohort, type ResearchAssumptions } from "@/lib/researchAnalytics";

const count = (v?: number | null) => v == null ? "—" : v.toLocaleString("en-IN");
const pct = (v?: number | null, fraction = true) => v == null ? "—" : (v * (fraction ? 100 : 1)).toFixed(2) + "%";
const fixed = (v?: number | null, d = 2) => v == null ? "—" : v.toFixed(d);
const cities = ["Austin","Boston","Chicago","Los Angeles","Seattle"];
const methodNames = {recorded:"Recorded sequence",nearest:"Nearest neighbour",raahi:"Raahi optimized"};
const methods = ["recorded","nearest","raahi"] as const;

function Metric({label,value,detail}:{label:string;value:string;detail?:string}) {
  return <div className="min-w-0 rounded-lg border border-slate-200 bg-white p-3">
    <p className="text-xs font-medium text-slate-500">{label}</p>
    <p className="mt-1 text-2xl font-semibold text-slate-900 tabular-nums break-words">{value}</p>
    {detail && <p className="mt-1 text-xs text-slate-500">{detail}</p>}
  </div>;
}
function Unavailable({children}:{children:React.ReactNode}) {
  return <div role="status" className="rounded-md border border-amber-200 bg-amber-50 p-3 text-sm text-amber-900">{children}</div>;
}
function ResearchBars({rows,unit}:{rows:{label:string;value:number|null|undefined;highlight?:boolean}[];unit:string}) {
  const max=Math.max(0,...rows.map(r=>r.value??0));
  return <div className="space-y-3" role="group" aria-label={unit}>
    {rows.map(r=><div key={r.label}>
      <div className="flex justify-between gap-2 mb-1 text-xs"><span className="font-medium">{r.label}</span><span className="tabular-nums">{r.value==null?"Unavailable":fixed(r.value)+" "+unit}</span></div>
      <div className="h-3 rounded bg-slate-100 overflow-hidden" aria-hidden="true">
        <div className={r.highlight?"h-full bg-teal-600 rounded":"h-full bg-slate-400 rounded"} style={{width:max&&r.value!=null?100*r.value/max+"%":"0%"}}/>
      </div>
    </div>)}
  </div>;
}

export default function ResearchAnalyticsPage() {
  const {data:health}=useHealth();
  const {data:scenarios}=useScenarios();
  const {data:compare}=usePlansCompare("S1");
  const riskQuery=useAmazonEvidence();
  const routingQuery=useAmazonRouting();
  const [city,setCity]=useState("");
  const [inspectBatch,setInspectBatch]=useState("");
  const [inputs,setInputs]=useState(() => Object.fromEntries(Object.entries(DEFAULT_ASSUMPTIONS).map(([k,v])=>[k,String(v)])) as Record<keyof ResearchAssumptions,string>);
  const assumptions=Object.fromEntries(Object.entries(inputs).map(([k,v])=>[k,v.trim()===""?NaN:Number(v)])) as ResearchAssumptions;
  const validAssumptions=validResearchAssumptions(assumptions);
  const current=scenarios?.active_meta;
  const batches=scenarios?.batches??[];
  const inspected=batches.find(b=>b.batch_id===inspectBatch);
  const batchInfo=inspected??batches.find(b=>b.batch_id===current?.batch_id);
  const matching=riskQuery.data?.batch_id===health?.active_batch_id;
  const evidence=matching?riskQuery.data:undefined;
  const risk=evidence?.evaluation;
  const routing=routingQuery.data?.evaluation;
  const cohort=selectResearchCohort(city,risk,routing);
  const r=cohort.risk, t=cohort.routing;
  const validRoute=Boolean(t?.paired_routes);
  const impacts=compareHistoricalCost(t,assumptions);
  const isAugmented=health?.dataset_kind==="amazon_augmented";
  const isInspired=health?.dataset_kind==="synthetic_inspired";
  const origin=isAugmented?"Amazon historical + synthetic inputs":isInspired?"Amazon-informed synthetic":health?.dataset_kind==="custom"?"Uploaded CSV":"Original synthetic";
  const activeCompare=compare?.batch_id===health?.active_batch_id?compare:undefined;
  const plan=activeCompare?.plans.find(p=>p.plan_key==="D");
  const savings=activeCompare?.headline_savings_primary;
  const costValid=Boolean(savings&&!savings.suppressed&&!activeCompare?.stale_plans);
  const screening=evidence?.screening;
  function download() {
    const report=aggregateResearchReport(city,risk,routing,assumptions);
    const url=URL.createObjectURL(new Blob([JSON.stringify(report,null,2)],{type:"application/json"}));
    const link=document.createElement("a");
    link.href=url;link.download="raahi-research-"+(city.toLowerCase().replaceAll(" ","-")||"all-cities")+".json";
    link.click();setTimeout(()=>URL.revokeObjectURL(url),1000);
  }
  return <div className="space-y-5 max-w-7xl mx-auto">
    <div className="flex flex-wrap justify-between items-start gap-3">
      <div>
        <h1 className="text-xl font-semibold text-slate-900 flex items-center gap-2"><ChartNoAxesCombined className="h-5 w-5 text-teal-700"/> Research Analytics</h1>
        <p className="text-sm text-slate-600 mt-1">Operational simulation and historical validation, compared on their own evidence.</p>
      </div>
      <Button variant="outline" onClick={download} disabled={(!risk&&!routing)||!validAssumptions}><Download className="h-4 w-4"/> Export aggregate report</Button>
    </div>

    <Card className="border-slate-200">
      <CardHeader>
        <div className="flex flex-wrap justify-between items-center gap-2">
          <CardTitle>Active planning scenario</CardTitle>
          <Badge variant={isAugmented?"amber":"neutral"}>{origin}</Badge>
        </div>
        <p className="text-xs text-slate-500">Change the planning dataset using the Scenario selector in the header. All figures in this section are simulated, not observed savings.</p>
      </CardHeader>
      <CardContent className="space-y-3">
        <div className="grid grid-cols-2 lg:grid-cols-4 gap-2">
          <Metric label="Active orders" value={count(health?.order_count)} detail={health?.region?.city}/>
          <Metric label="Plan D assigned" value={plan?count(plan.assigned_count)+"/"+count(plan.original_count):"—"} detail={activeCompare?.stale_plans?"Stale — replan required":plan?.is_feasible?"Feasible in simulation":"Check constraints"}/>
          <Metric label="Estimated savings vs S1" value={costValid?pct(savings?.saving_percent,false):"—"} detail={costValid?"Illustrative INR costs":activeCompare?.stale_plans?"Settings changed":savings?.suppression_reason??"Unavailable"}/>
          <Metric label="Historical sample scored" value={screening?count(screening.rows.length)+"/"+count(screening.total):"—"} detail={screening?screening.split+" sample · retrospective":"No exact-sample screening"}/>
        </div>
        <div className="grid sm:grid-cols-3 gap-3 text-xs text-slate-600">
          <div><span className="font-semibold text-slate-900">Current batch</span><p>{current?.batch_name??"Loading…"}</p><p>{current?.planning_date??"—"}</p></div>
          <div><span className="font-semibold text-slate-900">Plan snapshot</span><p>{scenarios?"v"+scenarios.snapshot_version:"—"} · {health?.region?.timezone??"—"}</p><p>{health?.matrix_source??"—"}</p></div>
          <div><span className="font-semibold text-slate-900">Operational risk model</span><p>{health?.risk_model_available?health.risk_model_version:"Unavailable"}</p><p>Synthetic slot/ETA model</p></div>
        </div>
        <div className="flex flex-wrap gap-3 items-center rounded-md bg-slate-50 p-3">
          <label className="text-xs font-medium text-slate-700">Inspect saved batch metadata
            <select aria-label="Inspect saved batch metadata" value={inspected?.batch_id??""} onChange={e=>setInspectBatch(e.target.value)} className="mt-1 block max-w-full rounded border bg-white p-2 text-sm">
              <option value="">Current batch</option>
              {batches.filter(b=>b.batch_id!==current?.batch_id).map(b=><option key={b.batch_id} value={b.batch_id}>{b.batch_name} · {b.planning_date}</option>)}
            </select>
          </label>
          {batchInfo&&<p className="text-xs text-slate-600">{batchInfo.order_count} orders · {batchInfo.planning_date} · {batchInfo.source_label} {inspected?"(metadata only; does not switch active planning data)": "(active)"}</p>}
          <Link href="/routes" className="text-sm font-medium text-teal-700 underline ml-auto">Open route planner <ArrowRight className="inline h-3 w-3"/></Link>
        </div>
      </CardContent>
    </Card>

    <div className="flex flex-wrap justify-between items-end gap-3 border-b border-slate-200 pb-3">
      <div><h2 className="text-lg font-semibold">Historical research</h2><p className="text-xs text-slate-500">Independent study cohorts; city filter does not change the active planning dataset.</p></div>
      <label className="text-xs font-medium text-slate-700">Research city<select aria-label="Research city" value={city} onChange={e=>setCity(e.target.value)} className="mt-1 block w-48 rounded border border-slate-300 bg-white p-2 text-sm">
        <option value="">All available cities</option>{cities.map(c=><option key={c} value={c}>{c}</option>)}
      </select></label>
    </div>

    <div className="grid xl:grid-cols-2 gap-4">
      <Card className="border-teal-200">
        <CardHeader><CardTitle>Route optimization · matched travel estimates</CardTitle><p className="text-xs text-slate-500">Historical travel-only experiment: identical stops, one vehicle, same travel matrix, return to station.</p></CardHeader>
        <CardContent className="space-y-4">
          {routingQuery.isPending?<p role="status" className="text-sm">Loading routing evidence…</p>:!routing?<Unavailable>{routingQuery.isError?"Routing evidence request failed.":routingQuery.data?.reason??"Routing evidence not configured."}</Unavailable>:!validRoute||!t?<Unavailable>No matched routing benchmark for {city||"this cohort"}. No substitute results shown.</Unavailable>:<>
            <div className="grid grid-cols-2 gap-2"><Metric label="Reduction vs recorded" value={pct(t.travel_reduction_vs_recorded_pct,false)} detail={count(t.paired_routes)+" matched of "+count(t.routes)+" routes"}/><Metric label="Reduction vs nearest" value={pct(t.travel_reduction_vs_nearest_pct,false)} detail={count(t.paired_stops)+" matched stops"}/></div>
            <ResearchBars unit="hours" rows={methods.map(m=>({label:methodNames[m],value:t.totals[m].travel_s/3600,highlight:m==="raahi"}))}/>
            <p className="text-xs text-slate-500">Estimated travel time, not measured driving; feasibility under actual shifts/capacity is not established.</p>
          </>}
          <Link href="/benchmarks" className="text-sm font-medium text-teal-700 underline">Full routing methodology and constraints</Link>
        </CardContent>
      </Card>
      <Card className="border-teal-200">
        <CardHeader><CardTitle>Failure-risk model · held-out performance</CardTitle><p className="text-xs text-slate-500">First observed attempt failure; chronological, route-disjoint test. Higher average precision is better.</p></CardHeader>
        <CardContent className="space-y-4">
          {riskQuery.isPending?<p role="status" className="text-sm">Loading risk evidence…</p>:!risk?<Unavailable>{riskQuery.isError?"Risk evidence request failed.":evidence?.reason??"Historical risk evaluation not configured."}</Unavailable>:!r?<Unavailable>No held-out risk evidence for {city||"this cohort"}.</Unavailable>:<>
            <div className="grid grid-cols-2 gap-2"><Metric label="Held-out parcels" value={count(r.n)} detail={count(r.failures)+" recorded failures"}/><Metric label="ROC-AUC" value={fixed(r.roc_auc,3)} detail={"Failure prevalence "+pct(r.prevalence)}/></div>
            <ResearchBars unit="%" rows={[...(cohort.globalPrior?[{label:"Constant risk",value:cohort.globalPrior.average_precision==null?null:cohort.globalPrior.average_precision*100}]:[]),{label:"City risk prior",value:cohort.cityPrior?.average_precision==null?null:cohort.cityPrior.average_precision*100},{label:"Observed-feature model",value:r.average_precision==null?null:r.average_precision*100,highlight:true}]}/>
            {r.review&&<div className="rounded-md bg-slate-50 p-3 text-xs text-slate-600"><strong className="text-slate-800">{pct(r.review.recall)} of recorded failures flagged</strong> · Precision {pct(r.review.precision)} · {count(r.review.false_positives)} false positives. Advisory review, not prevented failures.</div>}
          </>}
          <Link href="/benchmarks" className="text-sm font-medium text-teal-700 underline">Full ML evaluation and calibration</Link>
        </CardContent>
      </Card>
    </div>

    <Card>
      <CardHeader><CardTitle>Illustrative business impact · {city||"all available routing cities"}</CardTitle><p className="text-xs text-slate-500">Edit assumptions to estimate differences from the matched historical route comparison. No claim of actual Amazon spending or emissions.</p></CardHeader>
      <CardContent className="space-y-3">
        <div className="grid grid-cols-2 md:grid-cols-4 gap-3">
          {([{key:"distanceMultiplier",label:"Geodesic multiplier",step:.1},{key:"kmPerLitre",label:"Fuel economy (km/L)",step:.5},{key:"kgCo2PerLitre",label:"CO₂ factor (kg/L)",step:.1},{key:"usdPerHour",label:"Time value (USD/hour)",step:1}] as const).map(f=><label key={f.key} className="text-xs text-slate-700 font-medium">{f.label}
            <input aria-label={f.label} type="number" min={ASSUMPTION_LIMITS[f.key].min} max={ASSUMPTION_LIMITS[f.key].max} step={f.step} value={inputs[f.key]} onChange={e=>setInputs(a=>({...a,[f.key]:e.target.value}))} className="mt-1 w-full rounded border border-slate-300 bg-white p-2 text-sm"/>
          </label>)}
        </div>
        {!impacts&&<Unavailable>{!validAssumptions?"Check assumption ranges before exporting.":"No matched routing cohort; impact cannot be calculated."}</Unavailable>}
        <div className="grid grid-cols-2 lg:grid-cols-4 gap-2">
          <Metric label="Estimated time difference" value={impacts?fixed(impacts.hours)+" h":"—"}/>
          <Metric label="Modeled distance difference" value={impacts?fixed(impacts.km)+" km":"—"}/>
          <Metric label="Modeled CO₂ difference" value={impacts?fixed(impacts.kgCo2)+" kg":"—"}/>
          <Metric label="Time value difference" value={impacts?"$"+fixed(impacts.usdTimeValue):"—"}/>
        </div>
        <p className="text-xs text-slate-500">Negative values mean an increase under Raahi. Time value is not payroll savings; USD assumptions here do not change INR operational simulation costs.</p>
      </CardContent>
    </Card>
    <Card>
      <CardHeader><CardTitle><Database className="h-4 w-4 inline mr-2"/>Data provenance</CardTitle><p className="text-xs text-slate-500">Amazon Last Mile Routing Research Challenge 2021, 2018 US historical data, CC BY-NC 4.0. <a href="https://registry.opendata.aws/amazon-last-mile-challenges/" target="_blank" rel="noreferrer" className="underline">Source and license</a>. Bengaluru scenarios are not observed Indian delivery records.</p></CardHeader>
      <CardContent className="overflow-x-auto">
        <table className="w-full text-xs"><thead><tr className="border-b text-left text-slate-500"><th className="p-2">Data or metric</th><th className="p-2">Source</th><th className="p-2">Interpretation</th></tr></thead><tbody>
          {[
            ["US stop coordinates, packages, recorded sequence, specified windows","Observed / derived","Obfuscated historical sample; local dates and city derived"],
            ["Weight, payment, address type, customer history, missing windows","Synthetic / assumed","Not actual Amazon customer attributes"],
            ["US planning fleet, travel mode, costs, risk intervention","Simulation","Operational assumptions; INR estimates"],
            ["Historical failure model inputs and labels","Observed / derived","Dimensions, service plan, window availability; first observed outcome; no synthetic predictors"],
            ["Historical route comparison","Observed source + computational benchmark","Same source travel-time matrix; geodesic distance, not measured road km"],
            ["Bengaluru original and inspired","Entirely synthetic","Inspired variant uses US structural patterns, not relocated US customers"],
          ].map(([field,source,meaning])=><tr className="border-b last:border-0" key={field}><td className="p-2 font-medium">{field}</td><td className="p-2"><Badge variant={source.includes("Synthetic")||source==="Simulation"?"amber":"neutral"}>{source}</Badge></td><td className="p-2 text-slate-600">{meaning}</td></tr>)}
        </tbody></table>
        <p className="mt-3 text-xs text-slate-600 flex items-start gap-2"><ShieldCheck className="h-4 w-4 shrink-0 text-teal-700"/> No raw addresses, package IDs or tracking tokens in the aggregate export. No claim of Indian field validation.</p>
      </CardContent>
    </Card>
  </div>;
}
