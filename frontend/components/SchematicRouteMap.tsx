"use client";

import React, { useState } from "react";
import type { GeoAnalyticsResponse, GeoLayerType, RiderAssignment, RouteGeometryResponse, SimulationStateResponse } from "@/types/raahi";
import { getRiderColor } from "@/lib/utils";

export interface SchematicRouteMapProps {
  geometry?: RouteGeometryResponse;
  assignments?: RiderAssignment[];
  selectedRider?: string;
  highlightOrderId?: string;
  heightClass?: string;
  onSelectStop?: (riderId: string, visitId: string) => void;
  liveSim?: SimulationStateResponse;
  onSelectRider?: (riderId: string) => void;
  geoData?: GeoAnalyticsResponse;
  geoLayer?: GeoLayerType;
  offlineDemo?: boolean;
}

type Point = [number, number];

function geoAppearance(layer: GeoLayerType, node: GeoAnalyticsResponse["nodes"][number]): { color: string; radius: number; detail: string } {
  switch (layer) {
    case "order_density": return { color: node.order_count >= 4 ? "#0F4C81" : node.order_count >= 2 ? "#0D7A6F" : "#60A5FA", radius: Math.min(28, 10 + node.order_count * 4), detail: `${node.order_count} orders` };
    case "predicted_risk": return { color: node.avg_predicted_risk >= 0.4 ? "#DC2626" : node.avg_predicted_risk >= 0.25 ? "#D97706" : "#059669", radius: Math.min(26, 11 + node.avg_predicted_risk * 18), detail: `${(node.avg_predicted_risk * 100).toFixed(1)}% predicted risk` };
    case "observed_failures": return { color: !node.observed_sample_sufficient || node.observed_failure_rate == null ? "#94A3B8" : node.observed_failure_rate >= 0.35 ? "#DC2626" : "#059669", radius: node.observed_failure_rate == null ? 10 : Math.min(26, 12 + node.observed_failure_rate * 20), detail: node.observed_sample_sufficient && node.observed_failure_rate != null ? `${(node.observed_failure_rate * 100).toFixed(1)}% observed failures` : "Insufficient sample" };
    case "consolidation": return { color: node.consolidation_saved_min > 0 ? "#0D7A6F" : "#CBD5E1", radius: Math.min(28, 10 + node.consolidation_saved_min * 2), detail: `${node.consolidation_saved_min} minutes saved` };
    case "reattempts": return { color: node.reattempt_count > 0 ? "#D97706" : "#CBD5E1", radius: Math.min(24, 10 + node.reattempt_count * 5), detail: `${node.reattempt_count} reattempts` };
    case "cost_density": return { color: node.total_cost_rs >= 120 ? "#B45309" : node.total_cost_rs >= 60 ? "#2563EB" : "#93C5FD", radius: Math.min(28, 10 + node.total_cost_rs / 20), detail: `₹${node.total_cost_rs} allocated cost` };
    default: return { color: "#94A3B8", radius: 10, detail: "" };
  }
}

export function SchematicRouteMap({ geometry, assignments = [], selectedRider = "all", highlightOrderId = "", heightClass = "h-[430px]", onSelectStop, liveSim, onSelectRider, geoData, geoLayer = "none", offlineDemo = false }: SchematicRouteMapProps) {
  const [selected, setSelected] = useState<string | null>(null);
  const depot = liveSim?.depot ?? geometry?.depot;
  const routes = geometry?.routes.filter((r) => selectedRider === "all" || r.rider_id === selectedRider) ?? [];
  const stops = liveSim
    ? liveSim.stop_markers.filter((s) => selectedRider === "all" || s.rider_id === selectedRider)
    : assignments.filter((r) => selectedRider === "all" || r.rider_id === selectedRider).flatMap((r) => r.stops.map((s) => ({ ...s, rider_id: r.rider_id })));
  const riders = liveSim?.riders.filter((r) => selectedRider === "all" || r.rider_id === selectedRider) ?? [];
  const geoNodes = !liveSim && geoLayer !== "none" ? geoData?.nodes ?? [] : [];
  const points = (() => {
    const result: Point[] = [];
    if (depot) result.push([depot.lon, depot.lat]);
    routes.forEach((r) => result.push(...r.coordinates));
    geoNodes.forEach((node) => result.push([node.lon, node.lat]));
    stops.forEach((s) => result.push([s.lon, s.lat]));
    riders.forEach((r) => {
      result.push([r.lon, r.lat]);
      r.completed_segments.forEach((segment) => result.push(...segment));
      r.remaining_segments.forEach((segment) => result.push(...segment));
    });
    return result.filter(([lon, lat]) => Number.isFinite(lon) && Number.isFinite(lat));
  })();
  const extent = points.length ? points : [[0, 0]];
  const minX = Math.min(...extent.map(p => p[0]));
  const maxX = Math.max(...extent.map(p => p[0]));
  const minY = Math.min(...extent.map(p => p[1]));
  const maxY = Math.max(...extent.map(p => p[1]));
  const project = ([lon, lat]: Point): Point => [50 + ((lon - minX) / Math.max(maxX - minX, 0.001)) * 900, 590 - ((lat - minY) / Math.max(maxY - minY, 0.001)) * 540];
  const path = (coords: Point[]) => coords.filter(([lon, lat]) => Number.isFinite(lon) && Number.isFinite(lat)).map((p) => project(p).join(",")).join(" ");
  const activate = (action: () => void) => (event: React.KeyboardEvent<SVGGElement>) => {
    if (event.key === "Enter" || event.key === " ") { event.preventDefault(); action(); }
  };

  return (
    <div className="relative rounded-lg border border-slate-200 bg-slate-100 overflow-hidden" data-testid="schematic-route-map">
      <div className="absolute left-3 top-3 z-10 rounded-md border border-amber-200 bg-amber-50/95 px-2.5 py-1 text-[11px] font-medium text-amber-900 shadow-xs">
        {offlineDemo ? "Offline demo: schematic routes (no road basemap)." : "Interactive map unavailable. Showing schematic routes."}
      </div>
      <svg className={`w-full ${heightClass}`} viewBox="0 0 1000 640" preserveAspectRatio="xMidYMid meet" role="img" aria-label="Schematic routes showing the hub, rider routes and delivery stops">
        <rect width="1000" height="640" fill="#F1F5F9" />
        {geoNodes.map((node) => { const [x, y] = project([node.lon, node.lat]); const appearance = geoAppearance(geoLayer, node); return <circle key={node.entrance_id} cx={x} cy={y} r={appearance.radius} fill={appearance.color} opacity="0.35"><title>{node.entrance_id}: {appearance.detail}</title></circle>; })}
        {liveSim ? riders.flatMap((r) => [
          ...r.completed_segments.map((segment, i) => <polyline key={`${r.rider_id}-done-${i}`} points={path(segment)} fill="none" stroke={getRiderColor(r.rider_id)} strokeWidth="4" opacity="0.7" />),
          ...r.remaining_segments.map((segment, i) => <polyline key={`${r.rider_id}-todo-${i}`} points={path(segment)} fill="none" stroke={getRiderColor(r.rider_id)} strokeWidth="4" strokeDasharray="9 6" opacity="0.8" />),
        ]) : routes.map((r) => <polyline key={r.rider_id} points={path(r.coordinates)} fill="none" stroke={getRiderColor(r.rider_id)} strokeWidth="5" strokeLinecap="round" strokeLinejoin="round" />)}
        {depot && <g transform={`translate(${project([depot.lon, depot.lat]).join(" ")})`}><rect x="-22" y="-14" width="44" height="28" rx="5" fill="#0B1F3A" stroke="white" strokeWidth="3" /><text textAnchor="middle" dominantBaseline="middle" fill="white" fontSize="12" fontWeight="bold">HUB</text><title>{depot.depot_name}</title></g>}
        {stops.map((stop) => {
          const [x, y] = project([stop.lon, stop.lat]);
          const active = "order_ids" in stop && stop.order_ids.includes(highlightOrderId) && highlightOrderId !== "";
          const label = `${stop.rider_id} stop ${stop.sequence} at ${stop.entrance_id}`;
          const action = () => { setSelected(label); if ("visit_id" in stop) onSelectStop?.(stop.rider_id, stop.visit_id); };
          return <g key={`${stop.rider_id}-${stop.sequence}`} transform={`translate(${x} ${y})`} role="button" tabIndex={0} aria-label={label} onClick={action} onKeyDown={activate(action)} className="cursor-pointer"><circle r={active ? 15 : 12} fill={getRiderColor(stop.rider_id)} stroke="white" strokeWidth="3" /><text textAnchor="middle" dominantBaseline="middle" fill="white" fontSize="11" fontWeight="bold">{stop.sequence}</text><title>{label}</title></g>;
        })}
        {riders.map((r) => { const [x, y] = project([r.lon, r.lat]); const action = () => { setSelected(`Rider ${r.rider_id} · ${r.status.replace(/_/g, " ")}`); onSelectRider?.(r.rider_id); }; return <g key={r.rider_id} transform={`translate(${x} ${y})`} role="button" tabIndex={0} aria-label={`Rider ${r.rider_id}`} onClick={action} onKeyDown={activate(action)} className="cursor-pointer"><circle r="17" fill={getRiderColor(r.rider_id)} stroke="white" strokeWidth="3" /><text textAnchor="middle" dominantBaseline="middle" fill="white" fontSize="11" fontWeight="bold">{r.rider_id}</text></g>; })}
      </svg>
      {selected && <div className="absolute bottom-10 left-3 rounded-md border border-slate-200 bg-white/95 px-3 py-2 text-xs text-slate-800 shadow-sm">{selected} <button type="button" onClick={() => setSelected(null)} className="ml-2 text-slate-500" aria-label="Close map selection">×</button></div>}
      <div className="border-t border-slate-200 bg-white/95 px-3 py-1.5 text-[11px] text-slate-600">{liveSim?.attribution ?? geometry?.attribution ?? "Schematic route view · Static routing"}</div>
    </div>
  );
}
