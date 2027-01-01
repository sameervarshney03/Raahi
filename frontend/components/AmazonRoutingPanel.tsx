"use client";

import {useState} from "react";
import {useAmazonRouting} from "@/hooks/useRaahi";
import {Badge,Card,CardContent,CardHeader,CardTitle} from "@/components/ui/primitives";
import {BarChart,Bar,CartesianGrid,XAxis,YAxis,Tooltip,ResponsiveContainer} from "recharts";
import type {AmazonRoutingMethod} from "@/types/raahi";

const methods: AmazonRoutingMethod[] = ["recorded","nearest","raahi"];
const labels = {recorded:"Recorded order",nearest:"Nearest neighbour",raahi:"Raahi optimizer"};
const pct = (v:number|null) => v===null?"Not comparable":v.toFixed(2)+"%";
const hours = (v:number) => (v/3600).toFixed(2)+" h";

export function AmazonRoutingPanel() {
  const {data,isLoading,isError}=useAmazonRouting();
  const [detour,setDetour]=useState(1.3);
  const [efficiency,setEfficiency]=useState(8);
  const [carbon,setCarbon]=useState(2.3);
  const [hourly,setHourly]=useState(20);
  const ev=data?.evaluation;
  if(isLoading) return <p className="text-xs text-slate-500">Loading historical routing benchmark.</p>;
  if(isError || !ev) return <Card className="p-3"><p className="text-xs text-slate-500">Historical routing benchmark {isError?"could not be loaded":"is not configured"}. Synthetic benchmarks remain independent.</p></Card>;
  const o=ev.overall;
  const base=o.totals.recorded, optimized=o.totals.raahi;
  const deltaKm=(base.geodesic_km-optimized.geodesic_km)*detour;
  const fuel=deltaKm/efficiency;
  const time=(base.travel_s-optimized.travel_s)/3600;
  return <Card className="border-teal-200">
    <CardHeader>
      <div className="flex flex-wrap justify-between items-center gap-2"><CardTitle>Amazon historical route benchmark</CardTitle><Badge variant="amber">Retrospective · travel-only</Badge></div>
      <p className="text-xs text-slate-500">Identical stops, one vehicle, station return, same Amazon-provided directed travel-time estimates. Not measured journey times or live operational savings.</p>
    </CardHeader>
    <CardContent className="space-y-4">
      <div className="grid grid-cols-2 md:grid-cols-4 gap-3">
        {[[ "Routes",ev.route_count],["Dropoff stops",ev.stops],["Travel-time reduction vs recorded",pct(o.travel_reduction_vs_recorded_pct)],["Travel-time reduction vs nearest",pct(o.travel_reduction_vs_nearest_pct)]].map(([k,v])=><div key={k} className="rounded-md bg-slate-50 border p-3"><p className="text-xs text-slate-500">{k}</p><p className="text-xl font-semibold tabular-nums">{typeof v==="number"?v.toLocaleString():v}</p></div>)}
      </div>
      <p className="text-xs text-slate-600">{ev.parcels.toLocaleString()} source parcel entries. {o.paired_routes}/{ev.route_count} fully matched routes ({o.paired_stops.toLocaleString()} stops, {o.paired_parcel_entries.toLocaleString()} parcel entries). {ev.duplicate_parcel_routes} routes excluded due to duplicate source parcel identifiers. Travel-only test relaxes service, time windows and capacity; the stricter sensitivity below is separate.</p>
      <div className="h-[190px]"><ResponsiveContainer width="100%" height="100%"><BarChart data={methods.map(m=>({name:labels[m],Hours:Number((o.totals[m].travel_s/3600).toFixed(2))}))} margin={{top:5,right:10,left:0,bottom:5}}><CartesianGrid strokeDasharray="3 3"/><XAxis dataKey="name" tick={{fontSize:10}}/><YAxis unit=" h" tick={{fontSize:10}}/><Tooltip/><Bar dataKey="Hours" fill="#0f766e"/></BarChart></ResponsiveContainer></div>
      <div className="overflow-x-auto"><table className="w-full text-xs"><thead className="bg-slate-50 text-slate-600"><tr>{["Method","Complete / feasible","Estimated travel","Geodesic km"].map(k=><th key={k} className="p-2 text-left">{k}</th>)}</tr></thead><tbody>{methods.map(m=><tr key={m} className="border-t"><td className="p-2 font-medium">{labels[m]}</td><td className="p-2">{o.feasible_routes[m]}/{o.routes}</td><td className="p-2">{hours(o.totals[m].travel_s)}</td><td className="p-2">{o.totals[m].geodesic_km.toFixed(1)}</td></tr>)}</tbody></table></div>
      <h3 className="text-sm font-medium">City breakdown</h3>
      <div className="overflow-x-auto"><table className="w-full text-xs"><thead className="bg-slate-50"><tr>{["City","Matched routes","vs recorded","vs nearest"].map(k=><th key={k} className="text-left p-2">{k}</th>)}</tr></thead><tbody>{Object.entries(ev.by_city).map(([city,s])=><tr key={city} className="border-t"><td className="p-2">{city}</td><td className="p-2">{s.paired_routes}/{s.routes}</td><td className="p-2">{pct(s.travel_reduction_vs_recorded_pct)}</td><td className="p-2">{pct(s.travel_reduction_vs_nearest_pct)}</td></tr>)}</tbody></table></div>
      <div className="border rounded-md p-3 space-y-2">
        <h3 className="text-sm font-medium">Service and delivery-window sensitivity</h3>
        <p className="text-xs text-slate-500">Uses source planned service times, conservative window intersections and fixed historical departure. No actual shift or capacity validation. {ev.constrained_unavailable} routes could not be evaluated under these rules.</p>
        <p className="text-xs">Complete &amp; replay-feasible: {methods.map(m=>labels[m]+": "+ev.constrained.feasible_routes[m]+"/"+ev.constrained.routes).join(" · ")}</p>
        <p className="text-xs">Raahi vs recorded, paired feasible routes: {ev.constrained_pairwise.recorded.routes}; travel-time reduction {pct(ev.constrained_pairwise.recorded.travel_reduction_pct)}; planned elapsed reduction {pct(ev.constrained_pairwise.recorded.elapsed_reduction_pct)}.</p>
      </div>
      <div className="border rounded-md p-3 space-y-2">
        <h3 className="text-sm font-medium">Illustrative business-impact calculator</h3>
        <p className="text-xs text-slate-500">Travel-only comparison. Assumed distance multiplier, fuel economy, emissions factor and hourly rate; no actual Amazon mileage, fuel, payroll or carbon data. Values may be negative.</p>
        <div className="grid grid-cols-2 lg:grid-cols-4 gap-2">
          {([{label:"Geodesic multiplier",value:detour,set:setDetour,min:1,max:5,step:.1},{label:"Fuel economy (km/L)",value:efficiency,set:setEfficiency,min:1,max:100,step:.5},{label:"Assumed kg CO2/L",value:carbon,set:setCarbon,min:0,max:10,step:.1},{label:"Assumed USD/hour",value:hourly,set:setHourly,min:0,max:500,step:1}]).map(f=><label key={f.label} className="text-xs text-slate-600">{f.label}<input className="w-full border rounded p-1.5 mt-1" type="number" min={f.min} max={f.max} step={f.step} value={f.value} onChange={e=>{const v=e.target.valueAsNumber;if(Number.isFinite(v))f.set(Math.max(f.min,Math.min(f.max,v)));}}/></label>)}
        </div>
        <div className="grid grid-cols-2 lg:grid-cols-4 gap-2">{[["Modeled distance difference",deltaKm.toFixed(1)+" km"],["Modeled fuel difference",fuel.toFixed(1)+" L"],["Modeled CO2 difference",(fuel*carbon).toFixed(1)+" kg"],["Travel-time value (not payroll savings)","$"+(time*hourly).toFixed(2)]].map(([k,v])=><div key={k} className="rounded bg-slate-50 p-2"><p className="text-xs text-slate-600">{k}</p><p className="font-semibold">{o.paired_routes?v:"N/A"}</p></div>)}</div>
      </div>
      <h3 className="text-sm font-medium">Scalability — nested stops from largest available route</h3>
      <div className="overflow-x-auto"><table className="w-full text-xs"><thead className="bg-slate-50"><tr>{["Stops","Median solver time","Min–max","Complete replays"].map(k=><th key={k} className="p-2 text-left">{k}</th>)}</tr></thead><tbody>{ev.scaling.map(s=><tr key={s.stops} className="border-t"><td className="p-2">{s.stops}</td><td className="p-2">{(s.median_runtime_ms/1000).toFixed(2)} s</td><td className="p-2">{(s.min_runtime_ms/1000).toFixed(2)}–{(s.max_runtime_ms/1000).toFixed(2)} s</td><td className="p-2">{s.complete_runs}/{s.runs}</td></tr>)}</tbody></table></div>
      <p className="text-xs text-slate-500">Fixed seed and {ev.solver_iterations} iterations; runtime is machine-specific. Only {ev.route_count} available routes, not representative of all Amazon or Indian operations.</p>
    </CardContent>
  </Card>;
}
