import type { RouteGeometryItem } from "../types/raahi";

type WorkloadInput = Pick<RouteGeometryItem, "rider_id" | "parcel_count" | "stop_count" | "paid_min" | "peak_load_g" | "capacity_g" | "distance_km">;

export function reviewWorkload(routes: WorkloadInput[]) {
  if (!routes.length) return null;
  const rows = routes.map(route => ({
    ...route,
    loadPct: route.capacity_g > 0 ? route.peak_load_g / route.capacity_g * 100 : null,
  })).sort((a, b) => b.paid_min - a.paid_min || b.parcel_count - a.parcel_count || a.rider_id.localeCompare(b.rider_id));
  const averageMin = rows.reduce((total, route) => total + route.paid_min, 0) / rows.length;
  const active = rows.filter(route => route.stop_count > 0);
  return {
    rows,
    averageMin,
    spreadMin: rows[0].paid_min - rows[rows.length - 1].paid_min,
    idleCount: rows.length - active.length,
    busiest: active[0]?.rider_id ?? null,
  };
}
