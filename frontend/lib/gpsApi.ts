import { API_BASE } from "@/lib/api";

export interface GpsPosition {
  rider_id: string;
  batch_id: string;
  snapshot_id: string;
  lat: number;
  lon: number;
  accuracy_m: number;
  captured_at: string;
  status: "live" | "stale" | "offline";
  age_seconds: number;
  source: "real_gps";
}

export interface RiderGpsAssignment {
  rider_id: string;
  batch_id: string;
  snapshot_id: string;
  source: "real_gps";
  sharing: boolean;
  stops: Array<{
    sequence: number; entrance_id: string; lat: number; lon: number;
    order_ids: string[]; remaining_order_ids: string[]; eta_ist: string;
  }>;
  next_destination: {
    sequence: number; entrance_id: string; lat: number; lon: number;
    order_ids: string[]; remaining_order_ids: string[]; eta_ist: string;
  } | null;
}

export class GpsApiError extends Error {
  constructor(message: string, readonly status: number) { super(message); }
}

export async function gpsRequest<T>(path: string, token: string, body?: object): Promise<T> {
  const controller = new AbortController();
  const timeout = setTimeout(() => controller.abort(), 15000);
  try {
    const response = await fetch(`${API_BASE}/api/v1/gps/${path}`, {
      method: body ? "POST" : "GET",
      headers: {
        Authorization: `Bearer ${token}`,
        ...(body ? { "Content-Type": "application/json" } : {}),
      },
      body: body ? JSON.stringify(body) : undefined,
      cache: "no-store",
      signal: controller.signal,
    });
    if (!response.ok) {
      let detail = `GPS request failed (${response.status}).`;
      try {
        const payload = await response.json() as { detail?: string };
        if (typeof payload.detail === "string") detail = payload.detail;
      } catch { /* Keep the HTTP status message. */ }
      throw new GpsApiError(detail, response.status);
    }
    return await response.json() as T;
  } catch (error) {
    if (error instanceof GpsApiError) throw error;
    throw new GpsApiError(
      controller.signal.aborted ? "GPS request timed out. Check the connection and retry." : "GPS connection failed. Check the connection and retry.",
      0,
    );
  } finally {
    clearTimeout(timeout);
  }
}
