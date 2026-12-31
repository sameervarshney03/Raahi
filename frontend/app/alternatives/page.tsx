"use client";

import React, { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { api } from "@/lib/api";
import { useRiderAssignments, useScenarios } from "@/hooks/useRaahi";
import type { BalancePreview, CollectionPreview, OrderItem, RiderAssignment, ScenariosResponse, WalkingPreview } from "@/types/raahi";
import { Badge, Button, Card, CardContent, CardHeader, CardTitle } from "@/components/ui/primitives";
import { formatInr } from "@/lib/utils";

const inputClass = "mt-1 w-full rounded-md border border-slate-300 bg-white px-2 py-2 text-sm";
type Field = {key:string; label:string; min?:number; max?:number; step?:number|"any"; time?:boolean};
function Fields({fields,values,set}: {fields:Field[];values:Record<string,string>;set:(key:string,value:string)=>void}){
  return <div className="grid grid-cols-2 gap-3 md:grid-cols-4">{fields.map(f=><label key={f.key} className="block text-xs font-medium text-slate-600">{f.label}
    <input className={inputClass} type={f.time?"time":"number"} required value={values[f.key]} min={f.min} max={f.max} step={f.step??1} onChange={e=>set(f.key,e.target.value)}/>
  </label>)}</div>;
}
function clockSeconds(value:string){const [h,m]=value.split(":").map(Number);return h*3600+m*60;}
function distance(lat:number,lon:number,o:OrderItem){const rad=Math.PI/180;const a=Math.sin((o.lat-lat)*rad/2)**2+Math.cos(lat*rad)*Math.cos(o.lat*rad)*Math.sin((o.lon-lon)*rad/2)**2;return 6371000*2*Math.asin(Math.sqrt(Math.min(1,a)));}
function ErrorText({message}:{message:string}){return message?<p className="rounded bg-red-50 p-3 text-sm text-red-800" role="alert">{message}</p>:null;}
function usePreview<T>(execute:()=>Promise<T>){
  const [result,setResult]=useState<T|null>(null),[busy,setBusy]=useState(false),[error,setError]=useState("");
  const submit=async(e:React.FormEvent)=>{e.preventDefault();setResult(null);setError("");setBusy(true);try{setResult(await execute());}catch(err){setError(err instanceof Error?err.message:"Preview failed.");}finally{setBusy(false);}};
  return {result,busy,error,submit,clear:()=>setResult(null)};
}
function Collection({scenarios,orders}:{scenarios:ScenariosResponse;orders:OrderItem[]}){
  const [values,setValues]=useState<Record<string,string>>({point_lat:String(scenarios.snapshot_settings.depot_lat),point_lon:String(scenarios.snapshot_settings.depot_lon),open:localClock(scenarios.snapshot_settings.shift_start_s),close:localClock(scenarios.snapshot_settings.shift_end_s),max_distance_m:"700",capacity_parcels:"10",capacity_weight_g:"15000"});
  const [selected,setSelected]=useState<string[]>([]);
  const candidates=orders.filter(o=>o.payment==="prepaid"&&o.delivery_status==="pending").map(o=>({o,d:distance(Number(values.point_lat),Number(values.point_lon),o)})).sort((a,b)=>a.d-b.d);
  const nearby=candidates.filter(c=>c.d<=Number(values.max_distance_m));
  const preview=usePreview<CollectionPreview>(()=>api.collectionPreview({batch_id:scenarios.active_batch_id,snapshot_id:scenarios.snapshot_id,point_lat:Number(values.point_lat),point_lon:Number(values.point_lon),open_start_s:clockSeconds(values.open),open_end_s:clockSeconds(values.close),max_distance_m:Number(values.max_distance_m),capacity_parcels:Number(values.capacity_parcels),capacity_weight_g:Number(values.capacity_weight_g),consented_order_ids:selected}));
  const result=preview.result;
  const set=(key:string,value:string)=>{setValues(p=>({...p,[key]:value}));if(["point_lat","point_lon","max_distance_m"].includes(key))setSelected([]);preview.clear();};
  return <div className="space-y-4">
    <Card><CardHeader><CardTitle>Hypothetical staffed collection point</CardTitle></CardHeader><CardContent>
      <p className="mb-3 text-sm text-slate-600">Select prepaid orders to assume customer consent for a shared receiving site. No customer is notified or rerouted.</p>
      <form onSubmit={preview.submit}><fieldset disabled={preview.busy} className="space-y-3">
        <Fields values={values} set={set} fields={[
          {key:"point_lat",label:"Site latitude",min:-90,max:90,step:"any"},{key:"point_lon",label:"Site longitude",min:-180,max:180,step:"any"},
          {key:"open",label:"Receiving opens",time:true},{key:"close",label:"Receiving closes",time:true},
          {key:"max_distance_m",label:"Maximum straight-line distance (m)",min:50,max:2000},
          {key:"capacity_parcels",label:"Storage parcels",min:1,max:50},{key:"capacity_weight_g",label:"Storage weight (g)",min:100,max:100000}]}/>
        <div className="flex justify-between items-center"><h3 className="text-sm font-semibold">Nearby prepaid orders ({nearby.length})</h3><span className="text-xs text-slate-500">{selected.length} selected</span></div>
        {!nearby.length&&<p className="text-sm text-slate-500">No matching orders. Change the site pin or radius.</p>}
        <div className="max-h-64 overflow-y-auto rounded border border-slate-200 divide-y divide-slate-100">
          {nearby.map(({o,d})=><label key={o.order_id} className="flex items-center justify-between gap-2 p-2 text-xs">
            <span><input type="checkbox" className="mr-2" checked={selected.includes(o.order_id)} onChange={e=>{setSelected(p=>e.target.checked?[...p,o.order_id]:p.filter(id=>id!==o.order_id));preview.clear();}}/>{o.order_id} - {o.entrance_id}</span><span>{Math.round(d)} m - {o.weight_g} g</span>
          </label>)}
        </div>
        <div className="flex flex-wrap gap-2">
          <Button type="submit" disabled={preview.busy||!selected.length||scenarios.stale_plans}>{preview.busy?"Calculating...":"Compare collection plan"}</Button>
          <Button type="button" variant="outline" onClick={()=>{setSelected([]);preview.clear();}}>Clear selection</Button>
          {candidates[0]&&<Button type="button" variant="outline" onClick={()=>{setValues(v=>({...v,point_lat:String(candidates[0].o.lat),point_lon:String(candidates[0].o.lon)}));setSelected([]);preview.clear();}}>Use nearest order pin as hypothetical site</Button>}
        </div>
      </fieldset></form><ErrorText message={preview.error}/>
    </CardContent></Card>
    {result&&<Card><CardHeader><CardTitle>Estimated fleet comparison (same batch and planner)</CardTitle></CardHeader><CardContent>
      <table className="w-full text-sm"><thead><tr className="text-left text-slate-600"><th>Metric</th><th>Door delivery</th><th>Collection scenario</th></tr></thead><tbody className="divide-y divide-slate-100">
        {([["Assigned parcels","assigned"],["Visits","visits"],["Driving km","distance_km"],["Route minutes","route_minutes"],["Travel + labour","operating_cost_rs"]] as const).map(([label,k])=><tr key={k}><td className="py-2">{label}</td><td>{k==="operating_cost_rs"?formatInr(result.before[k]):result.before[k]}</td><td>{k==="operating_cost_rs"?formatInr(result.after[k]):result.after[k]}</td></tr>)}
      </tbody></table>
      {result.comparison_issue?<ErrorText message={result.comparison_issue}/>:<p className="my-3 font-semibold text-teal-800">Estimated operating saving: {formatInr(result.operating_saving_rs??0)}</p>}
      <div className="overflow-x-auto"><table className="w-full text-xs"><thead><tr className="text-left text-slate-600"><th>Order</th><th>Distance to point</th><th>Proposed delivery</th></tr></thead><tbody>{result.orders.map(o=><tr key={o.order_id} className="border-t border-slate-100"><td className="py-2">{o.order_id}</td><td>{o.one_way_straight_line_m} m</td><td>{o.proposed_rider?o.proposed_rider+" / "+o.proposed_ist:"Unassigned"}</td></tr>)}</tbody></table></div>
      <p className="mt-3 text-xs text-slate-500">{result.note} Storage, site staffing and customer travel costs are excluded.</p>
    </CardContent></Card>}
  </div>;
}
function Walking({scenarios,riders}:{scenarios:ScenariosResponse;riders:RiderAssignment[]}){
  const possible=riders.filter(r=>r.stops.length>=2);
  const [riderId,setRiderId]=useState(possible[0]?.rider_id??"");
  const rider=possible.find(r=>r.rider_id===riderId)??possible[0];
  const [values,setValues]=useState<Record<string,string>>({first_stop_index:"0",stop_count:"2",parking_lat:String(rider?.stops[0]?.lat??scenarios.snapshot_settings.depot_lat),parking_lon:String(rider?.stops[0]?.lon??scenarios.snapshot_settings.depot_lon),walk_speed_kmh:"4",walk_detour:"1.3",max_carry_g:"5000",max_walk_m:"1000",direct_search_min:"3",parking_search_min:"3"});
  const [permission,setPermission]=useState(false);
  const preview=usePreview<WalkingPreview>(()=>api.walkingPreview({batch_id:scenarios.active_batch_id,snapshot_id:scenarios.snapshot_id,rider_id:rider?.rider_id,...Object.fromEntries(Object.entries(values).map(([k,v])=>[k,Number(v)])),parking_assumed_permitted:permission}));
  const result=preview.result;
  const set=(key:string,value:string)=>{setValues(p=>({...p,[key]:value}));if(["parking_lat","parking_lon"].includes(key))setPermission(false);preview.clear();};
  return <div className="space-y-4"><Card><CardHeader><CardTitle>Drive to each entrance or park once and walk</CardTitle></CardHeader><CardContent>
    {!rider?<p className="text-sm text-slate-600">No route has two or more visits.</p>:<form onSubmit={preview.submit}><fieldset disabled={preview.busy} className="space-y-3">
      <div className="grid grid-cols-2 gap-3">
        <label className="text-xs font-medium text-slate-600">Rider<select className={inputClass} value={rider.rider_id} onChange={e=>{setRiderId(e.target.value);const first=possible.find(r=>r.rider_id===e.target.value)?.stops[0];setValues(p=>({...p,first_stop_index:"0",stop_count:"2",parking_lat:String(first?.lat??p.parking_lat),parking_lon:String(first?.lon??p.parking_lon)}));setPermission(false);preview.clear();}}>{possible.map(r=><option key={r.rider_id}>{r.rider_id}</option>)}</select></label>
        <label className="text-xs font-medium text-slate-600">First stop<select className={inputClass} value={values.first_stop_index} onChange={e=>{setValues(p=>({...p,first_stop_index:e.target.value,stop_count:"2"}));preview.clear();}}>{rider.stops.slice(0,-1).map((s,i)=><option key={s.visit_id} value={i}>{s.sequence} - {s.entrance_id}</option>)}</select></label>
      </div>
      <Fields values={values} set={set} fields={[
        {key:"stop_count",label:"Consecutive stops",min:2,max:Math.min(8,rider.stops.length-Number(values.first_stop_index))},
        {key:"walk_speed_kmh",label:"Walking speed (km/h)",min:1,max:7,step:.1},
        {key:"parking_lat",label:"Parking latitude",min:-90,max:90,step:"any"},{key:"parking_lon",label:"Parking longitude",min:-180,max:180,step:"any"},
        {key:"walk_detour",label:"Walking detour factor",min:1,max:3,step:.1},{key:"max_carry_g",label:"Carry limit (g)",min:100,max:20000},
        {key:"max_walk_m",label:"Max walking loop (m)",min:50,max:3000},{key:"direct_search_min",label:"Parking search each stop (min)",min:0,max:30,step:.5},{key:"parking_search_min",label:"Search once (min)",min:0,max:30,step:.5}]}/>
      <Button variant="outline" type="button" onClick={()=>{const s=rider.stops[Number(values.first_stop_index)];setValues(p=>({...p,parking_lat:String(s.lat),parking_lon:String(s.lon)}));setPermission(false);preview.clear();}}>Use first entrance as hypothetical parking pin</Button>
      <label className="block text-sm"><input type="checkbox" className="mr-2" checked={permission} onChange={e=>{setPermission(e.target.checked);preview.clear();}}/>Assume legal, safe parking and pedestrian access for this simulation.</label>
      <Button type="submit" disabled={preview.busy||scenarios.stale_plans}>{preview.busy?"Comparing...":"Compare segment"}</Button>
      <ErrorText message={preview.error}/>
    </fieldset></form>}
  </CardContent></Card>
  {result&&<Card><CardHeader><CardTitle>Estimated segment comparison</CardTitle></CardHeader><CardContent className="space-y-3">
    <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">{([["Drive to each entrance",result.direct],["Park and walk",result.park_and_walk]] as const).map(([label,r])=><div key={label} className="rounded border p-3">
      <div className="flex items-center justify-between"><h3 className="font-semibold">{label}</h3><Badge variant={r.feasible?"teal":"red"}>{r.feasible?"Feasible in model":"Not feasible"}</Badge></div>
      <p className="mt-2 text-lg font-semibold">{r.elapsed_min} min</p><p className="text-sm">{r.driving_m} m driving / {r.walking_m} m walking</p><p className="text-xs text-slate-500">Reach next stop or depot at {r.end_ist}</p>
      {r.violations.map(v=><p className="mt-1 text-xs text-red-700" key={v}>{v}</p>)}
      <ul className="mt-2 text-xs">{r.stops.map(s=><li key={s.sequence}>{s.sequence} - {s.entrance_id}: {s.start_ist}-{s.end_ist}</li>)}</ul>
    </div>)}</div>
    {result.time_saving_min!==null&&<p className="font-semibold">Modeled time saved by parking once: {result.time_saving_min} min</p>}
    <p className="text-sm">Combined carried parcel weight: {result.carry_weight_g} g</p><p className="text-xs text-slate-500">{result.note}</p>
  </CardContent></Card>}</div>;
}
function Balance({scenarios}:{scenarios:ScenariosResponse}){
  const [values,setValues]=useState<Record<string,string>>({max_extra_cost_rs:"50",max_moves:"3"});
  const preview=usePreview<BalancePreview>(()=>api.balancePreview({batch_id:scenarios.active_batch_id,snapshot_id:scenarios.snapshot_id,max_extra_cost_rs:Number(values.max_extra_cost_rs),max_moves:Number(values.max_moves)}));
  const result=preview.result;
  return <div className="space-y-4"><Card><CardHeader><CardTitle>Pre-dispatch workload balancing</CardTitle></CardHeader><CardContent>
    <p className="mb-3 text-sm text-slate-600">Automatically trial whole-visit transfers from the longest route while preserving load, time windows and full coverage.</p>
    <form onSubmit={preview.submit}><fieldset disabled={preview.busy} className="space-y-3">
      <Fields values={values} set={(key,value)=>{setValues(p=>({...p,[key]:value}));preview.clear();}} fields={[{key:"max_extra_cost_rs",label:"Maximum additional operating cost (INR)",min:0,max:1000},{key:"max_moves",label:"Maximum visit transfers",min:1,max:3}]}/>
      <Button disabled={preview.busy||scenarios.stale_plans} type="submit">{preview.busy?"Searching feasible transfers...":"Find balanced alternative"}</Button>
    </fieldset></form><ErrorText message={preview.error}/>
  </CardContent></Card>
  {result&&<Card><CardHeader><CardTitle>Workload plan comparison</CardTitle></CardHeader><CardContent className="space-y-3">
    <table className="w-full text-sm"><thead><tr className="text-left text-slate-500"><th>Metric</th><th>Current</th><th>Proposed</th></tr></thead><tbody className="divide-y divide-slate-100">
      <tr><td className="py-2">Longest route (min)</td><td>{result.before.max_route_min}</td><td>{result.after.max_route_min}</td></tr>
      <tr><td className="py-2">Workload spread (min)</td><td>{result.before.spread_min}</td><td>{result.after.spread_min}</td></tr>
      <tr><td className="py-2">Travel + labour</td><td>{formatInr(result.before.operating_cost_rs)}</td><td>{formatInr(result.after.operating_cost_rs)}</td></tr>
    </tbody></table>
    <table className="w-full text-xs"><thead><tr className="text-left text-slate-500"><th>Rider</th><th>Route min before / after</th><th>Parcels before / after</th></tr></thead><tbody>{result.before.riders.map(r=>{const a=result.after.riders.find(a=>a.rider_id===r.rider_id);return <tr className="border-t" key={r.rider_id}><td className="py-2">{r.rider_id}</td><td>{r.route_min} / {a?.route_min}</td><td>{r.parcels} / {a?.parcels}</td></tr>;})}</tbody></table>
    {result.moves.length?<ul className="space-y-1 text-sm">{result.moves.map((m,i)=><li key={i}>{m.order_ids.join(", ")}: {m.from_rider} to {m.to_rider}</li>)}</ul>:<p className="text-sm">No feasible workload improvement found within the cost limit.</p>}
    <p className="text-xs text-slate-500">{result.note}</p>
  </CardContent></Card>}</div>;
}
function localClock(seconds:number) { return String(Math.floor(seconds/3600)).padStart(2,"0")+":"+String(Math.floor(seconds%3600/60)).padStart(2,"0"); }

export default function AlternativesPage(){
  const {data:scenarios}=useScenarios();
  const {data:assignments,isError:routesError}=useRiderAssignments("D","all");
  const {data:orders,isError}=useQuery({queryKey:["alternative-orders",scenarios?.snapshot_id],queryFn:()=>api.orders({page_size:500,plan:"D"}),enabled:!!scenarios});
  const [tab,setTab]=useState<"collection"|"walking"|"balance">("collection");
  if(!scenarios)return <p className="p-4 text-sm">Loading active scenario...</p>;
  return <div className="space-y-4"><div><h1 className="text-xl font-semibold">Delivery Alternatives</h1><p className="text-sm text-slate-500">Read-only scenario comparisons. No actual site or parking verification.</p></div>
    {scenarios.stale_plans&&<p className="rounded border border-amber-200 bg-amber-50 p-2 text-sm text-amber-900">Plans are stale. Reoptimise before comparing alternatives.</p>}
    <div className="flex flex-wrap gap-2"><Button variant={tab==="collection"?"primary":"outline"} onClick={()=>setTab("collection")}>Collection points</Button><Button variant={tab==="walking"?"primary":"outline"} onClick={()=>setTab("walking")}>Walking &amp; parking</Button><Button variant={tab==="balance"?"primary":"outline"} onClick={()=>setTab("balance")}>Workload balancing</Button></div>
    {tab==="collection"?(isError?<ErrorText message="Unable to load orders."/>:orders?<Collection key={scenarios.snapshot_id} scenarios={scenarios} orders={orders.items}/>:<p>Loading orders...</p>):tab==="walking"?(routesError?<ErrorText message="Unable to load routes."/>:assignments?<Walking key={scenarios.snapshot_id} scenarios={scenarios} riders={assignments.riders}/>:<p>Loading routes...</p>):<Balance key={scenarios.snapshot_id} scenarios={scenarios}/>}
  </div>;
}
