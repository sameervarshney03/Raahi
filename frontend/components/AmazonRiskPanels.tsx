"use client";

import { useState } from "react";
import { useAmazonEvidence } from "@/hooks/useRaahi";
import { Badge, Card, CardContent, CardHeader, CardTitle } from "@/components/ui/primitives";
import { BarChart, Bar, CartesianGrid, XAxis, YAxis, Tooltip, Legend, ResponsiveContainer } from "recharts";

const pct = (n: number | null | undefined, places = 2) => n == null ? "—" : (100*n).toFixed(places)+"%";
const fmt = (n: number | null | undefined, places=4) => n == null ? "—" : n.toFixed(places);
const count = (n: number) => n.toLocaleString("en-US");

export function AmazonEvaluationPanel() {
  const {data, isLoading, isError} = useAmazonEvidence();
  const evaluation = data?.evaluation;
  if (isLoading) return <p className="text-xs text-slate-500">Loading Amazon evaluation…</p>;
  if (isError) return <Card className="p-3"><p className="text-xs text-red-700">Amazon evaluation could not be loaded.</p></Card>;
  if (!evaluation?.test?.selected_model) return <Card className="p-3"><p className="text-xs text-slate-500">Amazon research evaluation is not configured in this workspace. Synthetic benchmarks below are independent.</p></Card>;
  const t = evaluation.test;
  const review = t.selected_model.review;
  const models = [
    {name:"Constant risk", metrics:t.global_prior},
    {name:"City risk prior", metrics:t.city_prior},
    {name:"Observed-feature model", metrics:t.selected_model},
  ];
  return <Card className="border-teal-200">
    <CardHeader>
      <div className="flex flex-wrap items-center justify-between gap-2">
        <CardTitle>Amazon historical risk research — untouched time-based holdout</CardTitle>
        <Badge variant={evaluation.screening_eligible?"teal":"amber"}>{evaluation.screening_eligible?"Research screening":"Benchmark only"}</Badge>
      </div>
      <p className="text-xs text-slate-500">Separate from the synthetic slot model below. First observed failure within a recorded route, not lifetime first attempt. No synthetic predictors.</p>
    </CardHeader>
    <CardContent className="space-y-4">
      <div className="grid grid-cols-2 md:grid-cols-4 gap-3">
        {[
          ["Eligible historical parcels",count(evaluation.source_candidate_count)],
          ["Held-out parcels",count(t.selected_model.n)],
          ["Held-out failure prevalence",pct(t.selected_model.prevalence)],
          ["Model ROC-AUC",fmt(t.selected_model.roc_auc,3)]
        ].map(([label,value])=><div key={label} className="rounded-md bg-slate-50 border p-3">
          <div className="text-xs text-slate-500">{label}</div><div className="text-xl font-semibold tabular-nums">{value}</div>
        </div>)}
      </div>
      <p className="text-xs text-slate-600">Model: {evaluation.selected_model.replaceAll("_"," ")}. Dates and entire routes were separated for training, selection, calibration and testing.</p>
      <div className="overflow-x-auto">
        <table className="w-full text-xs">
          <thead className="bg-slate-50 text-slate-600"><tr>{["Split","Dates","Parcels","Failures","Routes"].map(v=><th key={v} className="text-left p-2">{v}</th>)}</tr></thead>
          <tbody>{Object.entries(evaluation.split_counts).map(([name,s])=><tr key={name} className="border-t">
            <td className="capitalize p-2 font-medium">{name}</td><td className="p-2 whitespace-nowrap">{s.start} – {s.end}</td>
            <td className="p-2 tabular-nums">{count(s.n)}</td><td className="p-2 tabular-nums">{count(s.failures)}</td><td className="p-2 tabular-nums">{count(s.routes)}</td>
          </tr>)}</tbody>
        </table>
      </div>
      <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
        <div className="space-y-2">
          <h3 className="text-sm font-medium">Same-cohort model comparison</h3>
          <p className="text-xs text-slate-500">Average precision (higher is better). Constant risk equals failure prevalence; unlike overall accuracy this measures rare-failure ranking.</p>
          <div className="h-[200px]">
            <ResponsiveContainer width="100%" height="100%"><BarChart data={models.map(m=>({name:m.name,AP:(m.metrics.average_precision??0)*100}))} layout="vertical" margin={{left:10,right:15}}>
              <CartesianGrid strokeDasharray="3 3"/><XAxis type="number" unit="%"/><YAxis type="category" dataKey="name" width={135} tick={{fontSize:10}}/>
              <Tooltip formatter={(v:number)=>v.toFixed(2)+"%"}/><Bar dataKey="AP" fill="#0D7A6F" isAnimationActive={false}/>
            </BarChart></ResponsiveContainer>
          </div>
          <table className="w-full text-xs"><thead><tr className="text-left bg-slate-50"><th className="p-2">Model</th><th>AP</th><th>Brier ↓</th><th>ROC-AUC</th></tr></thead>
            <tbody>{models.map(m=><tr key={m.name} className="border-t"><td className="p-2">{m.name}</td><td>{pct(m.metrics.average_precision)}</td><td>{fmt(m.metrics.brier,6)}</td><td>{fmt(m.metrics.roc_auc,3)}</td></tr>)}</tbody>
          </table>
        </div>
        <div className="space-y-2">
          <h3 className="text-sm font-medium">Review policy on held-out parcels</h3>
          {review && <div className="grid grid-cols-2 gap-2">
            {[["Parcels flagged",count(review.reviewed)+" ("+pct(review.review_pct)+")"],
              ["Recorded failures captured",count(review.true_positives)+" ("+pct(review.recall)+")"],
              ["Flagged parcels actually failed",pct(review.precision)],
              ["Lift vs random review",(review.lift??0).toFixed(2)+"×"]].map(([k,v])=><div key={k} className="border rounded p-2">
                <div className="text-xs text-slate-500">{k}</div><div className="text-lg tabular-nums font-semibold">{v}</div></div>)}
          </div>}
          {review && <p className="text-xs text-amber-900 bg-amber-50 rounded p-2">{count(review.false_positives)} flagged parcels did not fail. Threshold {pct(review.threshold)} was chosen on calibration dates; review is advisory, not automatic. Most failures were not captured.</p>}
          <h3 className="text-sm font-medium">Calibration by score group</h3>
          <div className="h-[150px]"><ResponsiveContainer width="100%" height="100%"><BarChart data={evaluation.calibration_bands.map(b=>({band:b.band,Predicted:b.mean_predicted*100,Observed:b.observed_rate*100}))}>
            <XAxis dataKey="band" tick={{fontSize:10}}/><YAxis unit="%" tick={{fontSize:10}}/><Tooltip formatter={(v:number)=>v.toFixed(2)+"%"}/><Legend wrapperStyle={{fontSize:10}}/>
            <Bar dataKey="Predicted" fill="#0F4C81" isAnimationActive={false}/><Bar dataKey="Observed" fill="#0D7A6F" isAnimationActive={false}/>
          </BarChart></ResponsiveContainer></div>
        </div>
      </div>
      <div className="overflow-x-auto">
        <h3 className="text-sm font-medium mb-2">Held-out performance by city</h3>
        <table className="w-full text-xs"><thead className="bg-slate-50"><tr className="text-left">{["City","Parcels","Failures","Prevalence","AP","ROC-AUC","Review recall"].map(c=><th key={c} className="p-2">{c}</th>)}</tr></thead>
          <tbody>{Object.entries(evaluation.by_city).map(([city,row])=><tr key={city} className="border-t"><td className="p-2">{city}</td><td className="p-2">{count(row.model.n)}</td><td className="p-2">{count(row.model.failures)}</td><td className="p-2">{pct(row.model.prevalence)}</td><td className="p-2">{pct(row.model.average_precision)}</td><td className="p-2">{fmt(row.model.roc_auc,3)}</td><td className="p-2">{pct(row.model.review?.recall)}</td></tr>)}</tbody>
        </table>
      </div>
      <p className="text-xs text-slate-600">Adding {count(evaluation.sensitivity.holdout_conflicts)} excluded metadata-conflicting labelled holdout retries changes failure prevalence to {pct(evaluation.sensitivity.holdout_with_conflicts.prevalence)} and AP to {pct(evaluation.sensitivity.holdout_with_conflicts.average_precision)}. These ambiguous records were not fitted.</p>
      {evaluation.without_planned_service_sensitivity && <p className="text-xs text-slate-600">Without planned-service duration, held-out AP is {pct(evaluation.without_planned_service_sensitivity.average_precision)} (robustness audit, not used to select the model).</p>}
      <details className="text-xs text-slate-600"><summary className="cursor-pointer font-medium">Methodology and limitations</summary>
        <ul className="list-disc pl-4 mt-2 space-y-1">{evaluation.notes.map(n=><li key={n}>{n}</li>)}</ul>
      </details>
    </CardContent>
  </Card>;
}

export function AmazonScreeningPanel() {
  const {data, isLoading} = useAmazonEvidence();
  const [all,setAll] = useState(false);
  if (isLoading || !data || !["austin","boston","chicago","los_angeles","seattle"].includes(data.region)) return null;
  const s = data.screening;
  return <Card className="border-teal-200"><CardHeader>
      <CardTitle>Observed Amazon attributes — retrospective parcel screening</CardTitle>
      <p className="text-xs text-slate-500">Historical risk model scores are separate from the synthetic slot/ETA model below. Screening never changes routes or delivery windows.</p>
    </CardHeader>
    <CardContent className="space-y-3">
      {s ? <>
        <div className="flex flex-wrap items-center gap-2"><Badge variant="teal">{s.split} sample · {s.date}</Badge>
          <Badge variant="neutral">{s.rows.length}/{s.total} scored</Badge><Badge variant="amber">{s.rows.filter(r=>r.review).length} suggested for review</Badge>
          {s.unavailable>0&&<Badge variant="neutral">{s.unavailable} ambiguous / unavailable</Badge>}
        </div>
        <p className="text-xs text-slate-600">These probabilities were calculated by the fitted model on the actual observed package data, not on the generated customer fields. A historical sample is not a new customer prediction. {s.split!=="test"?"This sample was used during development/calibration, not independent testing.":""}</p>
        <div className="max-h-72 overflow-auto"><table className="w-full text-xs">
          <thead className="bg-slate-50 sticky top-0"><tr><th className="text-left p-2">Order</th><th className="text-right p-2">Estimated first-observed failure probability</th><th className="text-right p-2">Review</th></tr></thead>
          <tbody>{(all?s.rows:s.rows.slice(0,10)).map(r=><tr key={r.order_id} className="border-t"><td className="p-2 font-mono break-all">{r.order_id}</td><td className="p-2 text-right tabular-nums">{pct(r.probability)}</td><td className="p-2 text-right">{r.review?"Suggested":"—"}</td></tr>)}</tbody>
        </table></div>
        <button type="button" className="text-xs font-medium text-teal-800 underline" onClick={()=>setAll(!all)}>{all?"Show highest 10":"Show all scored parcels"}</button>
      </> : <p className="text-sm text-slate-600">{data.screening_reason??data.reason??"No exact-sample screening available."}</p>}
    </CardContent></Card>;
}
