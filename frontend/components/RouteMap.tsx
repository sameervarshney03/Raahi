"use client";

import React, { useEffect, useMemo, useRef, useState } from "react";
import maplibregl from "maplibre-gl";
import "maplibre-gl/dist/maplibre-gl.css";
import { AlertTriangle, Layers, Loader2 } from "lucide-react";
import type { LiveRiderTelemetry } from "@/types/raahi";
import { formatInr, getRiderColor } from "@/lib/utils";
import { Badge } from "@/components/ui/primitives";
import { SchematicRouteMap, type SchematicRouteMapProps } from "@/components/SchematicRouteMap";

type RouteMapProps = SchematicRouteMapProps;

let webglUnavailable = false;

function canUseWebGL(): boolean {
  if (webglUnavailable) return false;
  try {
    const canvas = document.createElement("canvas");
    const gl = canvas.getContext("webgl2") ?? canvas.getContext("webgl");
    if (!gl) return false;
    gl.getExtension("WEBGL_lose_context")?.loseContext();
    return true;
  } catch {
    return false;
  }
}

class MapErrorBoundary extends React.Component<{ children: React.ReactNode; fallback: React.ReactNode; onFailure: () => void }, { failed: boolean }> {
  state = { failed: false };
  static getDerivedStateFromError() { return { failed: true }; }
  componentDidCatch() { this.props.onFailure(); }
  render() { return this.state.failed ? this.props.fallback : this.props.children; }
}

export function RouteMap(props: RouteMapProps) {
  const [webglReady, setWebglReady] = useState<boolean | null>(null);
  const fail = React.useCallback(() => { webglUnavailable = true; setWebglReady(false); }, []);
  const offlineDemo = process.env.NEXT_PUBLIC_RAAHI_OFFLINE_MAP === "1";
  useEffect(() => { setWebglReady(offlineDemo ? false : canUseWebGL()); }, [offlineDemo]);
  if (webglReady === null) return <div className={`rounded-lg border border-slate-200 bg-slate-100 ${props.heightClass ?? "h-[430px]"}`} aria-label="Loading route map" />;
  if (!webglReady) return <SchematicRouteMap {...props} offlineDemo={offlineDemo} />;
  return <MapErrorBoundary fallback={<SchematicRouteMap {...props} />} onFailure={fail}><WebGLRouteMap {...props} onMapFailure={fail} /></MapErrorBoundary>;
}

type BasemapMode = "voyager" | "positron" | "dark-matter" | "offline";

const CARTO_STYLE_URLS: Record<Exclude<BasemapMode, "offline">, string> = {
  voyager: "https://basemaps.cartocdn.com/gl/voyager-gl-style/style.json",
  positron: "https://basemaps.cartocdn.com/gl/positron-gl-style/style.json",
  "dark-matter": "https://basemaps.cartocdn.com/gl/dark-matter-gl-style/style.json",
};

const OFFLINE_SCHEMATIC_STYLE: maplibregl.StyleSpecification = {
  version: 8,
  sources: {},
  layers: [
    {
      id: "bg",
      type: "background",
      paint: { "background-color": "#F1F5F9" },
    },
  ],
};

function getCartoStyleUrl(mode: Exclude<BasemapMode, "offline">): string {
  const apiKey = process.env.NEXT_PUBLIC_CARTO_API_KEY?.trim() ?? "";
  const baseUrl = CARTO_STYLE_URLS[mode];
  return apiKey ? `${baseUrl}?key=${encodeURIComponent(apiKey)}` : baseUrl;
}

function createArrowImageData(size = 24): ImageData | { width: number; height: number; data: Uint8Array } {
  const canvas = document.createElement("canvas");
  canvas.width = size;
  canvas.height = size;
  const ctx = canvas.getContext("2d");
  if (!ctx) {
    return { width: size, height: size, data: new Uint8Array(size * size * 4) };
  }
  ctx.clearRect(0, 0, size, size);
  ctx.fillStyle = "#ffffff";
  ctx.beginPath();
  // Crisp right-pointing chevron arrow for line directional symbols (SDF)
  ctx.moveTo(size * 0.25, size * 0.18);
  ctx.lineTo(size * 0.82, size * 0.5);
  ctx.lineTo(size * 0.25, size * 0.82);
  ctx.lineTo(size * 0.42, size * 0.5);
  ctx.closePath();
  ctx.fill();
  return ctx.getImageData(0, 0, size, size);
}

function hasStyleBaseLayers(map: maplibregl.Map): boolean {
  try {
    const st = map.getStyle();
    return Boolean(st && Array.isArray(st.layers) && st.layers.length > 0);
  } catch {
    return false;
  }
}

/**
 * Enforce strict bottom-to-top rendering order across all map layers:
 * 1. Basemap (`bg`, `basemap-layer`)
 * 2. Geo analytics (`raahi-geo-heat`, `raahi-geo-circles`)
 * 3. White route outlines (`*-casing-*`)
 * 4. Coloured rider route polylines (`*-line-*`)
 * 5. Route directional arrows (`*-arrows-*`)
 */
function enforceLayerOrder(map: maplibregl.Map): void {
  const st = map.getStyle();
  if (!st?.layers) return;
  const ids = st.layers.map((l) => l.id);
  const buckets = [
    ids.filter((id) => id === "raahi-geo-heat"),
    ids.filter((id) => id === "raahi-geo-circles"),
    ids.filter((id) => id.includes("-casing-")),
    ids.filter((id) => id.includes("-line-")),
    ids.filter((id) => id.includes("-arrows-")),
  ];
  for (const group of buckets) {
    for (const id of group) {
      if (map.getLayer(id)) {
        map.moveLayer(id);
      }
    }
  }
}

function WebGLRouteMap({
  geometry,
  assignments = [],
  selectedRider = "all",
  highlightOrderId = "",
  heightClass = "h-[430px]",
  onSelectStop,
  liveSim,
  onSelectRider,
  geoData,
  geoLayer = "none",
  onMapFailure,
}: RouteMapProps & { onMapFailure: () => void }) {
  const containerRef = useRef<HTMLDivElement | null>(null);
  const mapRef = useRef<maplibregl.Map | null>(null);
  const staticMarkersRef = useRef<maplibregl.Marker[]>([]);
  const riderMarkersRef = useRef<Record<string, maplibregl.Marker>>({});
  const fittedLiveRef = useRef(false);
  const mountedStyleRef = useRef(false);
  const styleApplyingRef = useRef(true);
  const [basemapMode, setBasemapMode] = useState<BasemapMode>("voyager");
  const [tilesLoading, setTilesLoading] = useState(true);
  const [tileErrorReason, setTileErrorReason] = useState<string | null>(null);
  const [forceOfflineFallback, setForceOfflineFallback] = useState(false);
  const [styleVersion, setStyleVersion] = useState(0);

  const [selectedInfo, setSelectedInfo] = useState<{
    riderId: string;
    sequence: number;
    entranceId: string;
    eta: string;
    orders: string[];
    weightG: number;
    entrySavedMin?: number;
    markerState?: string;
    maxRisk?: number;
  } | null>(null);

  const [selectedLiveRiderId, setSelectedLiveRiderId] = useState<string | null>(null);

  const activeLiveRider: LiveRiderTelemetry | null = useMemo(() => {
    if (!liveSim || !selectedLiveRiderId) return null;
    return liveSim.riders.find((r) => r.rider_id === selectedLiveRiderId) ?? null;
  }, [liveSim, selectedLiveRiderId]);

  const activeStyle = useMemo<string | maplibregl.StyleSpecification>(() => {
    if (basemapMode === "offline" || forceOfflineFallback) {
      return OFFLINE_SCHEMATIC_STYLE;
    }
    return getCartoStyleUrl(basemapMode);
  }, [basemapMode, forceOfflineFallback]);

  const ensureArrowIcon = (map: maplibregl.Map) => {
    try {
      if (!map.hasImage("raahi-arrow")) {
        map.addImage("raahi-arrow", createArrowImageData(24), { sdf: true });
      }
    } catch {
      // Canvas unavailable in stripped test runtime
    }
  };

  // Initialize MapLibre instance once
  useEffect(() => {
    if (!containerRef.current) return;
    mountedStyleRef.current = false;
    styleApplyingRef.current = true;
    const depot = liveSim?.depot ?? geometry?.depot;
    const center: [number, number] = depot ? [depot.lon, depot.lat] : [77.6389, 12.9116];

    let map: maplibregl.Map;
    let canvas: HTMLCanvasElement;
    try {
      map = new maplibregl.Map({
        container: containerRef.current,
        style: activeStyle,
        center,
        zoom: 13.2,
        attributionControl: false,
      });
      map.addControl(new maplibregl.NavigationControl({ showCompass: false }), "top-right");
      canvas = map.getCanvas();
      mapRef.current = map;
    } catch {
      onMapFailure();
      return;
    }

    const handleContextLoss = (event: Event) => { event.preventDefault(); onMapFailure(); };
    const handleContextCreationError = () => onMapFailure();
    canvas.addEventListener("webglcontextlost", handleContextLoss);
    canvas.addEventListener("webglcontextcreationerror", handleContextCreationError);
    canvas.dataset.raahiContextGuard = "ready";

    const handleStyleReady = () => {
      styleApplyingRef.current = false;
      setTilesLoading(false);
      ensureArrowIcon(map);
      setStyleVersion((v) => v + 1);
    };
    const handleDataLoading = (e: maplibregl.MapDataEvent) => {
      if ("dataType" in e && e.dataType === "style") {
        setTilesLoading(true);
      }
    };
    const handleIdle = () => {
      setTilesLoading(false);
    };
    const handleError = (e: maplibregl.ErrorEvent & { sourceId?: string }) => {
      const errObj = e.error as { status?: number; message?: string } | undefined;
      const status = errObj?.status;
      const msg = errObj?.message ?? String(e.error ?? "");
      if (/webgl|gl context|gl_vendor|gl_renderer|context lost|could not create.*context|failed to initialize/i.test(msg)) {
        onMapFailure();
        return;
      }
      if (e.sourceId?.startsWith("raahi-")) return;
      const isAuthError =
        status === 401 ||
        status === 403 ||
        /401|403|unauthorized|forbidden|invalid.*key|api key/i.test(msg);

      setTilesLoading(false);
      setTileErrorReason(
        isAuthError
          ? "CARTO authentication failed (verify NEXT_PUBLIC_CARTO_API_KEY) — offline schematic active"
          : "CARTO basemap unavailable — offline schematic fallback active"
      );
      setForceOfflineFallback(true);
    };

    map.on("load", handleStyleReady);
    map.on("style.load", handleStyleReady);
    map.on("dataloading", handleDataLoading);
    map.on("idle", handleIdle);
    map.on("error", handleError);

    return () => {
      canvas.removeEventListener("webglcontextlost", handleContextLoss);
      canvas.removeEventListener("webglcontextcreationerror", handleContextCreationError);
      delete canvas.dataset.raahiContextGuard;
      map.off("load", handleStyleReady);
      map.off("style.load", handleStyleReady);
      map.off("dataloading", handleDataLoading);
      map.off("idle", handleIdle);
      map.off("error", handleError);
      staticMarkersRef.current.forEach((m) => m.remove());
      staticMarkersRef.current = [];
      Object.values(riderMarkersRef.current).forEach((m) => m.remove());
      riderMarkersRef.current = {};
      fittedLiveRef.current = false;
      try { map.remove(); } catch { /* A lost context can make MapLibre cleanup throw. */ }
      mapRef.current = null;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // Switch between CARTO Voyager, Positron, Dark Matter, and Offline cleanly
  useEffect(() => {
    if (!mountedStyleRef.current) {
      mountedStyleRef.current = true;
      return;
    }
    const map = mapRef.current;
    if (!map) return;
    styleApplyingRef.current = true;
    if (basemapMode === "offline" || forceOfflineFallback) {
      setTilesLoading(false);
    } else {
      setTilesLoading(true);
    }
    try { map.setStyle(activeStyle); } catch { onMapFailure(); }
  }, [activeStyle, basemapMode, forceOfflineFallback, onMapFailure]);

  // STATIC PLAN MODE RENDERER (Overview & Route Planner)
  useEffect(() => {
    const map = mapRef.current;
    if (!map || !geometry || liveSim) return;

    staticMarkersRef.current.forEach((m) => m.remove());
    staticMarkersRef.current = [];
    Object.values(riderMarkersRef.current).forEach((m) => m.remove());
    riderMarkersRef.current = {};

    const bounds = new maplibregl.LngLatBounds();
    bounds.extend([geometry.depot.lon, geometry.depot.lat]);
    geometry.routes.forEach((route) => {
      if (selectedRider !== "all" && route.rider_id !== selectedRider) return;
      route.coordinates.forEach((pt) => bounds.extend(pt));
    });

    const depotEl = document.createElement("div");
    depotEl.style.zIndex = "20";
    depotEl.className =
      "flex items-center justify-center w-8 h-8 rounded-md bg-[#0B1F3A] text-white text-[10px] font-bold border-2 border-white shadow-md cursor-pointer";
    depotEl.textContent = "HUB";
    depotEl.title = geometry.depot.depot_name;
    const depotMarker = new maplibregl.Marker({ element: depotEl })
      .setLngLat([geometry.depot.lon, geometry.depot.lat])
      .setPopup(
        new maplibregl.Popup({ offset: 14 }).setHTML(
          `<div style="font-size:12px"><b>${geometry.depot.depot_name}</b><br/>Depot (${geometry.depot.lat.toFixed(4)}, ${geometry.depot.lon.toFixed(4)})</div>`
        )
      )
      .addTo(map);
    staticMarkersRef.current.push(depotMarker);

    const q = highlightOrderId.trim().toUpperCase();
    assignments.forEach((rider) => {
      if (selectedRider !== "all" && rider.rider_id !== selectedRider) return;
      const color = getRiderColor(rider.rider_id);

      rider.stops.forEach((stop) => {
        bounds.extend([stop.lon, stop.lat]);
        const isMatch =
          Boolean(q) &&
          (stop.entrance_id.toUpperCase() === q ||
            stop.order_ids.some((o) => o.toUpperCase().includes(q)));

        const el = document.createElement("button");
        el.type = "button";
        el.textContent = String(stop.sequence);
        el.style.backgroundColor = color;
        el.style.zIndex = "10";
        el.className = `flex items-center justify-center rounded-full text-white font-semibold border-2 border-white shadow-sm cursor-pointer transition-transform ${
          isMatch ? "w-8 h-8 text-xs ring-2 ring-amber-400 scale-110" : "w-6 h-6 text-[11px]"
        }`;
        el.setAttribute("aria-label", `${rider.rider_id} Stop ${stop.sequence} ${stop.entrance_id}`);

        el.addEventListener("click", (ev) => {
          ev.stopPropagation();
          setSelectedLiveRiderId(null);
          setSelectedInfo({
            riderId: rider.rider_id,
            sequence: stop.sequence,
            entranceId: stop.entrance_id,
            eta: `${stop.service_start_ist}–${stop.service_end_ist} local time`,
            orders: stop.order_ids,
            weightG: stop.visit_weight_g,
            entrySavedMin: stop.entry_time_saved_min,
          });
          onSelectStop?.(rider.rider_id, stop.visit_id);
        });

        const marker = new maplibregl.Marker({ element: el })
          .setLngLat([stop.lon, stop.lat])
          .addTo(map);
        staticMarkersRef.current.push(marker);
      });
    });

    if (!bounds.isEmpty()) {
      map.fitBounds(bounds, { padding: 48, maxZoom: 14.5, duration: 250 });
    }

    const drawLines = () => {
      if (styleApplyingRef.current || !hasStyleBaseLayers(map)) return;
      const existingStyle = map.getStyle();
      if (existingStyle?.layers) {
        existingStyle.layers
          .filter((l) => l.id.startsWith("raahi-route-"))
          .forEach((l) => {
            if (map.getLayer(l.id)) map.removeLayer(l.id);
          });
      }
      if (existingStyle?.sources) {
        Object.keys(existingStyle.sources)
          .filter((s) => s.startsWith("raahi-route-"))
          .forEach((s) => {
            if (map.getSource(s)) map.removeSource(s);
          });
      }

      geometry.routes.forEach((route) => {
        if (selectedRider !== "all" && route.rider_id !== selectedRider) return;
        if (route.coordinates.length < 2) return;

        ensureArrowIcon(map);
        const color = getRiderColor(route.rider_id);
        const srcId = `raahi-route-${route.rider_id}`;
        const casingId = `raahi-route-casing-${route.rider_id}`;
        const layerId = `raahi-route-line-${route.rider_id}`;
        const arrowLayerId = `raahi-route-arrows-${route.rider_id}`;

        map.addSource(srcId, {
          type: "geojson",
          data: {
            type: "Feature",
            properties: { rider_id: route.rider_id },
            geometry: { type: "LineString", coordinates: route.coordinates },
          },
        });
        map.addLayer({
          id: casingId,
          type: "line",
          source: srcId,
          layout: { "line-join": "round", "line-cap": "round" },
          paint: {
            "line-color": "#FFFFFF",
            "line-width": 7.5,
            "line-opacity": 0.94,
          },
        });
        map.addLayer({
          id: layerId,
          type: "line",
          source: srcId,
          layout: { "line-join": "round", "line-cap": "round" },
          paint: {
            "line-color": color,
            "line-width": 4.5,
            "line-opacity": 0.96,
            ...(route.geometry_source === "schematic" ? { "line-dasharray": [2, 1.5] } : {}),
          },
        });
        if (map.hasImage("raahi-arrow")) {
          map.addLayer({
            id: arrowLayerId,
            type: "symbol",
            source: srcId,
            layout: {
              "symbol-placement": "line",
              "symbol-spacing": 70,
              "icon-image": "raahi-arrow",
              "icon-size": 0.72,
              "icon-allow-overlap": true,
              "icon-ignore-placement": true,
            },
            paint: {
              "icon-color": color,
              "icon-halo-color": "#FFFFFF",
              "icon-halo-width": 1.4,
            },
          });
        }
      });
      enforceLayerOrder(map);
    };

    if (!styleApplyingRef.current && hasStyleBaseLayers(map)) {
      drawLines();
    } else {
      map.on("style.load", drawLines);
      map.on("styledata", drawLines);
      map.on("load", drawLines);
    }

    return () => {
      map.off("style.load", drawLines);
      map.off("styledata", drawLines);
      map.off("load", drawLines);
    };
  }, [geometry, assignments, selectedRider, highlightOrderId, activeStyle, styleVersion, onSelectStop, liveSim]);

  // LIVE SIMULATION MODE RENDERER (Animated Riders + Completed/Remaining Segments + Stop States)
  useEffect(() => {
    const map = mapRef.current;
    if (!map || !liveSim) return;

    // 1. Rebuild static stop + depot markers cleanly
    staticMarkersRef.current.forEach((m) => m.remove());
    staticMarkersRef.current = [];

    const bounds = new maplibregl.LngLatBounds();
    bounds.extend([liveSim.depot.lon, liveSim.depot.lat]);

    const depotEl = document.createElement("div");
    depotEl.style.zIndex = "20";
    depotEl.className =
      "flex items-center justify-center w-8 h-8 rounded-md bg-[#0B1F3A] text-white text-[10px] font-bold border-2 border-white shadow-md cursor-pointer";
    depotEl.textContent = "HUB";
    depotEl.title = liveSim.depot.depot_name;
    staticMarkersRef.current.push(
      new maplibregl.Marker({ element: depotEl })
        .setLngLat([liveSim.depot.lon, liveSim.depot.lat])
        .setPopup(
          new maplibregl.Popup({ offset: 14 }).setHTML(
            `<div style="font-size:12px"><b>${liveSim.depot.depot_name}</b><br/>Depot (${liveSim.depot.lat.toFixed(4)}, ${liveSim.depot.lon.toFixed(4)})</div>`
          )
        )
        .addTo(map)
    );

    liveSim.stop_markers.forEach((st) => {
      if (selectedRider !== "all" && st.rider_id !== selectedRider) return;
      bounds.extend([st.lon, st.lat]);
      const riderColor = getRiderColor(st.rider_id);
      const el = document.createElement("button");
      el.type = "button";
      el.style.zIndex = "10";
      let bg = riderColor;
      let label = String(st.sequence);
      let extraClass = "border-white";
      if (st.marker_state === "completed") {
        bg = "#059669";
        label = "✓";
      } else if (st.marker_state === "failed") {
        bg = "#DC2626";
        label = "!";
      } else if (st.marker_state === "cancelled") {
        bg = "#94A3B8";
        label = "×";
      } else if (st.marker_state === "high_risk") {
        extraClass = "border-amber-300 ring-2 ring-amber-400";
      }

      el.style.backgroundColor = bg;
      el.textContent = label;
      el.className = `flex items-center justify-center w-6 h-6 rounded-full text-white text-[11px] font-semibold border-2 shadow-sm cursor-pointer ${extraClass}`;
      el.setAttribute("aria-label", `Live Stop ${st.rider_id} ${st.sequence} ${st.entrance_id}`);
      el.addEventListener("click", (ev) => {
        ev.stopPropagation();
        setSelectedLiveRiderId(null);
        setSelectedInfo({
          riderId: st.rider_id,
          sequence: st.sequence,
          entranceId: st.entrance_id,
          eta: `${st.eta_ist}–${st.service_end_ist} local time`,
          orders: st.order_ids,
          weightG: st.weight_g,
          markerState: st.marker_state,
          maxRisk: st.max_risk,
        });
      });

      const marker = new maplibregl.Marker({ element: el })
        .setLngLat([st.lon, st.lat])
        .addTo(map);
      staticMarkersRef.current.push(marker);
    });

    // 2. Smoothly update moving rider markers in-place (zero DOM flicker!)
    const activeIds = new Set<string>();
    liveSim.riders.forEach((r) => {
      if (selectedRider !== "all" && r.rider_id !== selectedRider) return;
      activeIds.add(r.rider_id);
      bounds.extend([r.lon, r.lat]);
      const color = getRiderColor(r.rider_id);
      let marker = riderMarkersRef.current[r.rider_id];
      if (!marker) {
        const el = document.createElement("button");
        el.type = "button";
        el.style.zIndex = "30";
        el.setAttribute("data-testid", `live-rider-marker-${r.rider_id}`);
        el.setAttribute("aria-label", `Rider ${r.rider_id}`);
        el.addEventListener("click", (ev) => {
          ev.stopPropagation();
          setSelectedInfo(null);
          setSelectedLiveRiderId(r.rider_id);
          onSelectRider?.(r.rider_id);
        });
        marker = new maplibregl.Marker({ element: el }).setLngLat([r.lon, r.lat]).addTo(map);
        riderMarkersRef.current[r.rider_id] = marker;
      } else {
        marker.setLngLat([r.lon, r.lat]);
      }

      const el = marker.getElement();
      el.textContent = r.available ? r.rider_id : `${r.rider_id}!`;
      el.style.backgroundColor = r.available ? color : "#DC2626";
      el.className = `flex items-center justify-center px-2 h-7 rounded-full text-white text-xs font-bold border-2 border-white shadow-lg cursor-pointer transition-all duration-300 ${
        r.status === "en_route" || r.status === "returning"
          ? "ring-2 ring-offset-1 ring-teal-400"
          : ""
      }`;
      el.title = `${r.rider_id} (${r.status}) -> ${r.next_destination}`;
    });

    // Remove filtered-out rider markers
    Object.keys(riderMarkersRef.current).forEach((rid) => {
      if (!activeIds.has(rid)) {
        riderMarkersRef.current[rid].remove();
        delete riderMarkersRef.current[rid];
      }
    });

    if (!fittedLiveRef.current && !bounds.isEmpty()) {
      map.fitBounds(bounds, { padding: 48, maxZoom: 14.5, duration: 200 });
      fittedLiveRef.current = true;
    }

    // 3. Draw Completed vs Remaining Route Segments
    const drawLiveSegments = () => {
      if (styleApplyingRef.current || !hasStyleBaseLayers(map)) return;
      const st = map.getStyle();
      if (st?.layers) {
        st.layers
          .filter((l) => l.id.startsWith("raahi-live-") || l.id.startsWith("raahi-route-"))
          .forEach((l) => {
            if (map.getLayer(l.id)) map.removeLayer(l.id);
          });
      }
      if (st?.sources) {
        Object.keys(st.sources)
          .filter((s) => s.startsWith("raahi-live-") || s.startsWith("raahi-route-"))
          .forEach((s) => {
            if (map.getSource(s)) map.removeSource(s);
          });
      }

      const isSchematic = liveSim.routing_mode !== "osrm_live" && liveSim.routing_mode !== "osrm_cached";

      liveSim.riders.forEach((r) => {
        if (selectedRider !== "all" && r.rider_id !== selectedRider) return;
        const color = getRiderColor(r.rider_id);

        if (r.completed_segments.length > 0) {
          const srcDone = `raahi-live-done-${r.rider_id}`;
          map.addSource(srcDone, {
            type: "geojson",
            data: {
              type: "Feature",
              properties: { rider_id: r.rider_id },
              geometry: { type: "MultiLineString", coordinates: r.completed_segments },
            },
          });
          map.addLayer({
            id: `raahi-live-done-casing-${r.rider_id}`,
            type: "line",
            source: srcDone,
            layout: { "line-join": "round", "line-cap": "round" },
            paint: {
              "line-color": "#FFFFFF",
              "line-width": 7,
              "line-opacity": 0.85,
            },
          });
          map.addLayer({
            id: `raahi-live-done-line-${r.rider_id}`,
            type: "line",
            source: srcDone,
            layout: { "line-join": "round", "line-cap": "round" },
            paint: {
              "line-color": "#059669",
              "line-width": 4.5,
              "line-opacity": 0.55,
            },
          });
        }

        if (r.remaining_segments.length > 0) {
          ensureArrowIcon(map);
          const srcRem = `raahi-live-rem-${r.rider_id}`;
          map.addSource(srcRem, {
            type: "geojson",
            data: {
              type: "Feature",
              properties: { rider_id: r.rider_id },
              geometry: { type: "MultiLineString", coordinates: r.remaining_segments },
            },
          });
          map.addLayer({
            id: `raahi-live-rem-casing-${r.rider_id}`,
            type: "line",
            source: srcRem,
            layout: { "line-join": "round", "line-cap": "round" },
            paint: {
              "line-color": "#FFFFFF",
              "line-width": 7.5,
              "line-opacity": 0.94,
            },
          });
          map.addLayer({
            id: `raahi-live-rem-line-${r.rider_id}`,
            type: "line",
            source: srcRem,
            layout: { "line-join": "round", "line-cap": "round" },
            paint: {
              "line-color": r.available ? color : "#DC2626",
              "line-width": 4.5,
              "line-opacity": 0.96,
              ...(isSchematic ? { "line-dasharray": [2, 1.5] } : {}),
            },
          });
          if (map.hasImage("raahi-arrow")) {
            map.addLayer({
              id: `raahi-live-rem-arrows-${r.rider_id}`,
              type: "symbol",
              source: srcRem,
              layout: {
                "symbol-placement": "line",
                "symbol-spacing": 70,
                "icon-image": "raahi-arrow",
                "icon-size": 0.72,
                "icon-allow-overlap": true,
                "icon-ignore-placement": true,
              },
              paint: {
                "icon-color": r.available ? color : "#DC2626",
                "icon-halo-color": "#FFFFFF",
                "icon-halo-width": 1.4,
              },
            });
          }
        }
      });
      enforceLayerOrder(map);
    };

    if (!styleApplyingRef.current && hasStyleBaseLayers(map)) {
      drawLiveSegments();
    } else {
      map.on("style.load", drawLiveSegments);
      map.on("styledata", drawLiveSegments);
      map.on("load", drawLiveSegments);
    }

    return () => {
      map.off("style.load", drawLiveSegments);
      map.off("styledata", drawLiveSegments);
      map.off("load", drawLiveSegments);
    };
  }, [liveSim, selectedRider, activeStyle, styleVersion, onSelectRider]);

  // GEOGRAPHICAL ANALYTICS MAP LAYER OVERLAY (Heatmap / Choropleth Circle Layers)
  useEffect(() => {
    const map = mapRef.current;
    if (!map) return;

    const drawGeo = () => {
      if (styleApplyingRef.current || !hasStyleBaseLayers(map)) return;
      const st = map.getStyle();
      if (st?.layers) {
        st.layers
          .filter((l) => l.id.startsWith("raahi-geo-"))
          .forEach((l) => {
            if (map.getLayer(l.id)) map.removeLayer(l.id);
          });
      }
      if (st?.sources) {
        Object.keys(st.sources)
          .filter((s) => s.startsWith("raahi-geo-"))
          .forEach((s) => {
            if (map.getSource(s)) map.removeSource(s);
          });
      }
      if (!geoData || geoLayer === "none" || liveSim) return;

      const features = geoData.nodes.map((node) => {
        let metric = 0;
        let color = "#94A3B8";
        let radius = 14;
        if (geoLayer === "order_density") {
          metric = node.order_count;
          radius = Math.min(28, 10 + node.order_count * 4);
          color = node.order_count >= 4 ? "#0F4C81" : node.order_count >= 2 ? "#0D7A6F" : "#60A5FA";
        } else if (geoLayer === "predicted_risk") {
          metric = node.avg_predicted_risk;
          radius = Math.min(26, 11 + node.avg_predicted_risk * 18);
          color =
            node.avg_predicted_risk >= 0.4
              ? "#DC2626"
              : node.avg_predicted_risk >= 0.25
              ? "#D97706"
              : "#059669";
        } else if (geoLayer === "observed_failures") {
          if (!node.observed_sample_sufficient || node.observed_failure_rate === null) {
            color = "#94A3B8"; // Insufficient sample explicitly muted gray
            radius = 10;
            metric = 0;
          } else {
            metric = node.observed_failure_rate;
            radius = Math.min(26, 12 + node.observed_failure_rate * 20);
            color = node.observed_failure_rate >= 0.35 ? "#DC2626" : "#059669";
          }
        } else if (geoLayer === "consolidation") {
          metric = node.consolidation_saved_min;
          radius = Math.min(28, 10 + node.consolidation_saved_min * 2);
          color = node.consolidation_saved_min > 0 ? "#0D7A6F" : "#CBD5E1";
        } else if (geoLayer === "reattempts") {
          metric = node.reattempt_count;
          radius = Math.min(24, 10 + node.reattempt_count * 5);
          color = node.reattempt_count > 0 ? "#D97706" : "#CBD5E1";
        } else if (geoLayer === "cost_density") {
          metric = node.total_cost_rs;
          radius = Math.min(28, 10 + node.total_cost_rs / 20);
          color = node.total_cost_rs >= 120 ? "#B45309" : node.total_cost_rs >= 60 ? "#2563EB" : "#93C5FD";
        }
        return {
          type: "Feature" as const,
          properties: {
            entrance_id: node.entrance_id,
            metric,
            color,
            radius,
          },
          geometry: { type: "Point" as const, coordinates: [node.lon, node.lat] },
        };
      });

      map.addSource("raahi-geo-src", {
        type: "geojson",
        data: { type: "FeatureCollection", features },
      });

      const firstRouteLayer = map
        .getStyle()
        ?.layers?.find((l) => l.id.startsWith("raahi-route-"))?.id;

      if (geoLayer === "order_density") {
        map.addLayer(
          {
            id: "raahi-geo-heat",
            type: "heatmap",
            source: "raahi-geo-src",
            paint: {
              "heatmap-weight": ["interpolate", ["linear"], ["get", "metric"], 1, 0.3, 5, 1.0],
              "heatmap-intensity": 1.1,
              "heatmap-radius": 34,
              "heatmap-opacity": 0.6,
            },
          },
          firstRouteLayer
        );
      }

      map.addLayer(
        {
          id: "raahi-geo-circles",
          type: "circle",
          source: "raahi-geo-src",
          paint: {
            "circle-radius": ["get", "radius"],
            "circle-color": ["get", "color"],
            "circle-opacity": 0.42,
            "circle-stroke-width": 1.5,
            "circle-stroke-color": ["get", "color"],
          },
        },
        firstRouteLayer
      );
      enforceLayerOrder(map);
    };

    if (!styleApplyingRef.current && hasStyleBaseLayers(map)) {
      drawGeo();
    } else {
      map.on("style.load", drawGeo);
      map.on("styledata", drawGeo);
      map.on("load", drawGeo);
    }
    return () => {
      map.off("style.load", drawGeo);
      map.off("styledata", drawGeo);
      map.off("load", drawGeo);
    };
  }, [geoData, geoLayer, liveSim, activeStyle, styleVersion]);

  const routingMode = liveSim?.routing_mode ?? geometry?.routing_mode;
  const routingBadge = (() => {
    if (routingMode === "osrm_live") {
      return <Badge variant="teal">OSRM Real-Road (Live)</Badge>;
    }
    if (routingMode === "osrm_cached") {
      return <Badge variant="teal">OSRM Real-Road (Cached)</Badge>;
    }
    if (routingMode === "osrm_fallback_offline" || geometry?.fallback_used || liveSim?.fallback_used) {
      return <Badge variant="amber">OSRM Fallback · Schematic Lines (Offline)</Badge>;
    }
    return <Badge variant="amber">Estimated · Schematic Lines (Offline)</Badge>;
  })();

  const attributionText = liveSim?.attribution ?? geometry?.attribution;

  return (
    <div className="relative rounded-lg border border-slate-200 bg-slate-100 overflow-hidden">
      <div ref={containerRef} className={`w-full ${heightClass}`} data-testid="route-map-canvas" />

      {/* Top-Left Map Status, Basemap Switcher & Loading / Fallback Indicators */}
      <div className="absolute top-3 left-3 flex flex-wrap items-center gap-1.5 z-10 max-w-[calc(100%-56px)]">
        {routingBadge}
        <div
          className="inline-flex items-center rounded-md border border-slate-300 bg-white/95 shadow-xs overflow-hidden text-xs font-medium"
          role="group"
          aria-label="Basemap layer selector"
        >
          <span className="px-2 py-0.5 text-slate-500 border-r border-slate-200 inline-flex items-center gap-1">
            <Layers className="h-3 w-3" />
          </span>
          <button
            type="button"
            data-testid="basemap-btn-voyager"
            onClick={() => {
              setForceOfflineFallback(false);
              setTileErrorReason(null);
              setBasemapMode("voyager");
            }}
            className={`px-2 py-0.5 cursor-pointer ${
              basemapMode === "voyager"
                ? "bg-[#0B1F3A] text-white"
                : "text-slate-700 hover:bg-slate-100"
            }`}
          >
            CARTO Voyager
          </button>
          <button
            type="button"
            data-testid="basemap-btn-positron"
            onClick={() => {
              setForceOfflineFallback(false);
              setTileErrorReason(null);
              setBasemapMode("positron");
            }}
            className={`px-2 py-0.5 border-l border-slate-200 cursor-pointer ${
              basemapMode === "positron"
                ? "bg-[#0B1F3A] text-white"
                : "text-slate-700 hover:bg-slate-100"
            }`}
          >
            Positron
          </button>
          <button
            type="button"
            data-testid="basemap-btn-dark"
            onClick={() => {
              setForceOfflineFallback(false);
              setTileErrorReason(null);
              setBasemapMode("dark-matter");
            }}
            className={`px-2 py-0.5 border-l border-slate-200 cursor-pointer ${
              basemapMode === "dark-matter"
                ? "bg-[#0B1F3A] text-white"
                : "text-slate-700 hover:bg-slate-100"
            }`}
          >
            Dark Matter
          </button>
          <button
            type="button"
            data-testid="basemap-btn-offline"
            onClick={() => {
              setForceOfflineFallback(false);
              setTileErrorReason(null);
              setBasemapMode("offline");
            }}
            className={`px-2 py-0.5 border-l border-slate-200 cursor-pointer ${
              basemapMode === "offline"
                ? "bg-[#0B1F3A] text-white"
                : "text-slate-700 hover:bg-slate-100"
            }`}
          >
            Offline
          </button>
        </div>

        {basemapMode !== "offline" && !forceOfflineFallback && tilesLoading && !tileErrorReason && (
          <span
            data-testid="map-tiles-loading"
            className="inline-flex items-center gap-1 rounded-md border border-slate-300 bg-white/95 px-2 py-0.5 text-[11px] font-medium text-slate-700 shadow-xs"
          >
            <Loader2 className="h-3 w-3 animate-spin text-teal-700" />
            Loading CARTO basemap...
          </span>
        )}
        {tileErrorReason && (
          <span
            data-testid="map-tile-error"
            className="inline-flex items-center gap-1 rounded-md border border-amber-300 bg-amber-50/95 px-2 py-0.5 text-[11px] font-medium text-amber-800 shadow-xs"
          >
            <AlertTriangle className="h-3 w-3 shrink-0" />
            {tileErrorReason}
          </span>
        )}
      </div>

      {/* Live Rider Inspector Card */}
      {activeLiveRider && (
        <div
          data-testid="live-rider-inspector"
          className="absolute bottom-11 left-3 right-3 sm:right-auto sm:w-80 rounded-md border border-slate-300 bg-white/95 p-3 shadow-lg text-xs z-20"
        >
          <div className="flex items-center justify-between gap-2 font-semibold text-slate-900">
            <span>
              Rider {activeLiveRider.rider_id} · {activeLiveRider.status.replace(/_/g, " ")}
            </span>
            <button
              type="button"
              onClick={() => setSelectedLiveRiderId(null)}
              className="text-slate-400 hover:text-slate-700"
            >
              ✕
            </button>
          </div>
          <div className="mt-1.5 grid grid-cols-2 gap-x-3 gap-y-1 text-slate-600">
            <div>
              Position: <b>{activeLiveRider.lat.toFixed(4)}, {activeLiveRider.lon.toFixed(4)}</b>
            </div>
            <div>
              Op. Cost: <b>{formatInr(activeLiveRider.operating_cost_rs)}</b>
            </div>
            <div>
              Assigned: <b>{activeLiveRider.assigned_orders.length}</b> · Done:{" "}
              <b>{activeLiveRider.completed_orders.length}</b>
            </div>
            <div>
              Rem. Cap: <b>{activeLiveRider.remaining_capacity_g.toLocaleString("en-IN")} g</b>
            </div>
            <div>
              Rem. Dist: <b>{activeLiveRider.remaining_distance_km} km</b>
            </div>
            <div>
              Return ETA: <b>{activeLiveRider.expected_return_ist} local time</b>
            </div>
          </div>
          <div className="mt-1 text-slate-700 truncate">
            Next: <b>{activeLiveRider.next_destination}</b> ({activeLiveRider.next_eta_ist})
          </div>
        </div>
      )}

      {/* Selected Stop Inspector Card (single popup per selected stop) */}
      {selectedInfo && !activeLiveRider && (
        <div
          data-testid="selected-stop-card"
          className="absolute bottom-11 left-3 right-3 sm:right-auto sm:max-w-sm rounded-md border border-slate-300 bg-white/95 p-2.5 shadow-lg text-xs z-40"
        >
          <div className="flex items-center justify-between gap-2 font-semibold text-slate-900">
            <span>
              {selectedInfo.riderId} · Stop #{selectedInfo.sequence} ({selectedInfo.entranceId})
            </span>
            <button
              type="button"
              onClick={() => setSelectedInfo(null)}
              className="text-slate-400 hover:text-slate-700 cursor-pointer"
              aria-label="Close stop details"
            >
              ✕
            </button>
          </div>
          <div className="mt-1 text-slate-600">
            Service: <b>{selectedInfo.eta}</b> · {selectedInfo.weightG.toLocaleString("en-IN")} g
            {selectedInfo.entrySavedMin ? ` · −${selectedInfo.entrySavedMin}m gate saved` : ""}
          </div>
          {selectedInfo.markerState != null && (
            <div className="mt-0.5 text-slate-600">
              Status: <b>{selectedInfo.markerState}</b>
              {selectedInfo.maxRisk != null
                ? ` · Risk: ${(selectedInfo.maxRisk * 100).toFixed(1)}%`
                : ""}
            </div>
          )}
          <div className="mt-0.5 text-slate-600 truncate">
            Orders ({selectedInfo.orders.length}): {selectedInfo.orders.join(", ")}
          </div>
        </div>
      )}

      {/* Geographical Analytics Interactive Legend */}
      {geoLayer !== "none" && !liveSim && (
        <div
          data-testid="geo-layer-legend"
          className="absolute bottom-11 right-3 rounded-md border border-slate-300 bg-white/95 px-3 py-2 shadow-md text-[11px] z-10 max-w-xs"
        >
          <div className="font-semibold text-slate-900">
            Layer: {geoLayer.replace(/_/g, " ").toUpperCase()}
          </div>
          {geoLayer === "predicted_risk" && (
            <div className="mt-1 flex items-center gap-2 text-slate-600">
              <span>● &lt;25% Low</span>
              <span className="text-amber-700">● 25–40% Med</span>
              <span className="text-red-700">● ≥40% High</span>
            </div>
          )}
          {geoLayer === "observed_failures" && (
            <div className="mt-1 text-slate-600">
              Gray = Insufficient sample (&lt;{geoData?.min_sample_size ?? 3} attempts) · Green &lt;35% · Red ≥35%
            </div>
          )}
          {geoLayer === "order_density" && (
            <div className="mt-1 text-slate-600">Heatmap + bubble size scaled by parcels/entrance</div>
          )}
          {geoLayer === "consolidation" && (
            <div className="mt-1 text-slate-600">Teal bubbles scaled by gate entry minutes saved</div>
          )}
          {geoLayer === "reattempts" && (
            <div className="mt-1 text-slate-600">Amber bubbles show entrances with retry attempts</div>
          )}
          {geoLayer === "cost_density" && (
            <div className="mt-1 text-slate-600">Bubble size &amp; tone scaled by allocated INR cost</div>
          )}
        </div>
      )}

      {/* Attribution Footer */}
      <div className="bg-white/95 border-t border-slate-200 px-3 py-1.5 text-[11px] text-slate-600 flex flex-wrap items-center justify-between gap-2">
        <span>
          {attributionText ??
            "Offline schematic lines · © OpenStreetMap contributors when OSM/OSRM enabled"}
        </span>
        <span className="text-slate-500">
          {basemapMode !== "offline" && !forceOfflineFallback
            ? "© CARTO · © OpenStreetMap contributors · Static routing (not live traffic)"
            : "© OpenStreetMap contributors · Static routing (not live traffic)"}
        </span>
      </div>
    </div>
  );
}
