"use client";

import { useEffect, useRef, useState } from "react";
import maplibregl from "maplibre-gl";
import "maplibre-gl/dist/maplibre-gl.css";

const offlineDemo = process.env.NEXT_PUBLIC_RAAHI_OFFLINE_MAP === "1";
const cartoKey = offlineDemo ? "" : process.env.NEXT_PUBLIC_CARTO_API_KEY?.trim() ?? "";
const styleUrl = `https://basemaps.cartocdn.com/gl/voyager-gl-style/style.json?key=${encodeURIComponent(cartoKey)}`;
const offlineStyle: maplibregl.StyleSpecification = {
  version: 8,
  sources: {},
  layers: [{ id: "background", type: "background", paint: { "background-color": "#e2e8f0" } }],
};

/** User-opened map; clicks only propose coordinates in the parent form. */
export function AddressPinMap({ lat, lon, onPick }: {
  lat: number; lon: number; onPick: (lat: number, lon: number) => void;
}) {
  const container = useRef<HTMLDivElement>(null);
  const mapRef = useRef<maplibregl.Map | null>(null);
  const markerRef = useRef<maplibregl.Marker | null>(null);
  const onPickRef = useRef(onPick);
  const offlineRef = useRef(false);
  const readyRef = useRef(false);
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(Boolean(cartoKey));
  onPickRef.current = onPick;

  useEffect(() => {
    if (!container.current || !cartoKey) return;
    let timer: ReturnType<typeof setTimeout> | undefined;
    try {
      const map = new maplibregl.Map({
        container: container.current,
        style: styleUrl,
        center: [lon, lat],
        zoom: 17,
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
      mapRef.current = map;
      map.addControl(new maplibregl.NavigationControl({ showCompass: false }), "top-right");
      map.addControl(new maplibregl.AttributionControl({
        compact: false,
        customAttribution: "© CARTO, © OpenStreetMap contributors",
      }), "bottom-right");
      markerRef.current = new maplibregl.Marker({ color: "#0f766e" })
        .setLngLat([lon, lat]).addTo(map);
      map.on("click", (event) => {
        if (readyRef.current && !offlineRef.current) onPickRef.current(event.lngLat.lat, event.lngLat.lng);
      });
      const fail = (message: string) => {
        if (offlineRef.current) return;
        offlineRef.current = true;
        readyRef.current = false;
        setLoading(false);
        setError(message);
        try { map.setStyle(offlineStyle); } catch { /* map may already be gone */ }
      };
      map.once("idle", () => {
        if (offlineRef.current) return;
        readyRef.current = true;
        setLoading(false);
        if (timer) clearTimeout(timer);
      });
      map.on("error", () => fail("Basemap unavailable. Use the coordinate fields; map clicks are disabled without geographic context."));
      timer = setTimeout(() => fail("Basemap did not load. Use the coordinate fields; map clicks are disabled."), 15000);
    } catch {
      setLoading(false);
      setError("Map unavailable. Use the coordinate fields to correct this pin.");
    }
    return () => {
      if (timer) clearTimeout(timer);
      markerRef.current?.remove();
      markerRef.current = null;
      mapRef.current?.remove();
      mapRef.current = null;
    };
    // The parent remounts this component when selecting a different order.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  useEffect(() => {
    markerRef.current?.setLngLat([lon, lat]);
  }, [lat, lon]);

  if (!cartoKey) return <p className="text-xs text-slate-700">Geographic basemap disabled. Use the coordinate fields to propose a correction.</p>;
  return <div className="space-y-1">
    <div ref={container} className="h-80 rounded border border-amber-300 bg-slate-200" aria-label="Address pin review map" />
    {loading && <p className="text-xs text-slate-700">Loading geographic basemap; pin clicks are disabled until it is ready.</p>}
    <p className="text-xs text-slate-700">Click a road-side entrance to propose coordinates, then apply and recheck the CSV. A map pin does not verify the apartment or recipient.</p>
    {error && <p role="alert" className="text-xs text-amber-900">{error}</p>}
  </div>;
}
