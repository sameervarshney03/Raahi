"use client";

import { useEffect, useRef, useState } from "react";
import maplibregl from "maplibre-gl";
import "maplibre-gl/dist/maplibre-gl.css";
import type { GpsPosition } from "@/lib/gpsApi";

const cartoKey = process.env.NEXT_PUBLIC_RAAHI_OFFLINE_MAP === "1" ? "" : process.env.NEXT_PUBLIC_CARTO_API_KEY?.trim() ?? "";
const styleUrl = `https://basemaps.cartocdn.com/gl/voyager-gl-style/style.json?key=${encodeURIComponent(cartoKey)}`;
const offlineStyle: maplibregl.StyleSpecification = {
  version: 8,
  sources: {},
  layers: [{ id: "background", type: "background", paint: { "background-color": "#e2e8f0" } }],
};

export function GpsPositionMap({ positions }: { positions: GpsPosition[] }) {
  const container = useRef<HTMLDivElement>(null);
  const map = useRef<maplibregl.Map | null>(null);
  const markers = useRef<maplibregl.Marker[]>([]);
  const [unavailable, setUnavailable] = useState(false);
  const [showBasemap, setShowBasemap] = useState(false);
  const [basemapError, setBasemapError] = useState("");
  const [basemapLoading, setBasemapLoading] = useState(false);

  useEffect(() => {
    if (!container.current) return;
    let timer: ReturnType<typeof setTimeout> | undefined;
    try {
      const instance = new maplibregl.Map({
        container: container.current,
        style: showBasemap ? styleUrl : offlineStyle,
        center: [77.64, 12.91], zoom: 11,
        attributionControl: false,
        transformRequest: (url) => {
          try {
            const requestUrl = new URL(url);
            if (requestUrl.protocol === "https:" && requestUrl.hostname === "basemaps.cartocdn.com") {
              requestUrl.searchParams.set("key", cartoKey);
              return { url: requestUrl.toString() };
            }
          } catch { /* Keep non-HTTP map resources unchanged. */ }
          return { url };
        },
      });
      map.current = instance;
      instance.addControl(new maplibregl.NavigationControl({ showCompass: false }), "top-right");
      if (showBasemap) {
        setBasemapLoading(true);
        instance.addControl(new maplibregl.AttributionControl({
          compact: false, customAttribution: "© CARTO, © OpenStreetMap contributors",
        }), "bottom-right");
        const fail = () => {
          if (timer) clearTimeout(timer);
          setBasemapLoading(false);
          setBasemapError("Basemap unavailable. Rider coordinates remain listed below; the blank map has no geographic context.");
          try { instance.setStyle(offlineStyle); } catch { /* WebGL may already be unavailable. */ }
        };
        instance.once("idle", () => {
          if (timer) clearTimeout(timer);
          setBasemapLoading(false);
        });
        instance.once("error", fail);
        timer = setTimeout(fail, 15000);
      }
    } catch {
      setUnavailable(true);
    }
    return () => {
      if (timer) clearTimeout(timer);
      markers.current.forEach((marker) => marker.remove());
      markers.current = [];
      map.current?.remove();
      map.current = null;
    };
  }, [showBasemap]);

  useEffect(() => {
    if (!map.current) return;
    markers.current.forEach((marker) => marker.remove());
    markers.current = positions.map((point) => {
      const color = point.status === "live" ? "#0f766e" : point.status === "stale" ? "#d97706" : "#64748b";
      const marker = new maplibregl.Marker({ color }).setLngLat([point.lon, point.lat]);
      marker.getElement().title = `${point.rider_id}: ${point.status} real GPS (${point.age_seconds}s ago)`;
      return marker.addTo(map.current!);
    });
    if (positions.length > 0) {
      const bounds = new maplibregl.LngLatBounds();
      positions.forEach((point) => bounds.extend([point.lon, point.lat]));
      map.current.fitBounds(bounds, { padding: 70, maxZoom: 15, duration: 0 });
    }
  }, [positions, showBasemap]);

  return <div>
    <div ref={container} className="h-80 rounded border bg-slate-200" aria-label="Authorized real GPS positions" />
    <p className="mt-1 text-xs text-slate-600">
      {unavailable ? "Map unavailable; use the position list below." : showBasemap && !basemapError
        ? "Geographic basemap enabled for this dispatcher view."
        : "Blank background has no geographic context; use the coordinate list or open the basemap."}
    </p>
    {basemapLoading && <p className="text-xs text-slate-600">Loading geographic basemap...</p>}
    {basemapError && <p role="alert" className="text-xs text-amber-900">{basemapError}</p>}
    {!unavailable && cartoKey && <div className="mt-2 space-y-1 text-xs">
      <p>Opening the CARTO basemap sends tile requests for the displayed rider area to CARTO. This component does not send rider IDs or GPS tokens to CARTO.</p>
      <button type="button" className="rounded border px-2 py-1 underline" onClick={() => {
        setBasemapError(""); setShowBasemap((current) => !current);
      }}>{showBasemap ? "Close geographic basemap" : "Open geographic basemap"}</button>
    </div>}
  </div>;
}
