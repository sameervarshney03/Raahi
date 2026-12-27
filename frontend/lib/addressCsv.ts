import { parseCsvPreviewRows } from "./csvPreview.ts";

export interface AddressReferences {
  postal_code: string;
  building_ref: string;
  floor_ref: string;
  landmark_ref: string;
}

/** Edit an anonymised entrance pin in a staged CSV; server validation is authoritative. */
export function updateEntrancePinCsv(
  text: string, orderId: string, lat: number, lon: number, confirmDetails: boolean,
  requestedEntranceId?: string,
  references?: Partial<AddressReferences>,
): string {
  if (!Number.isFinite(lat) || lat < -90 || lat > 90 || !Number.isFinite(lon) || lon < -180 || lon > 180) {
    throw new Error("Enter finite WGS84 latitude and longitude within their valid ranges.");
  }
  if (Math.abs(lat) < 0.0001 && Math.abs(lon) < 0.0001) {
    throw new Error("The pin is near 0,0. Enter the confirmed delivery entrance coordinates.");
  }
  const parsed = parseCsvPreviewRows(text);
  if (parsed.error) throw new Error(parsed.error);
  const headers = [...parsed.headers];
  if (new Set(headers).size !== headers.length) throw new Error("Fix duplicate CSV headers before editing a pin.");
  const indices = Object.fromEntries(headers.map((header, index) => [header, index]));
  for (const name of ["order_id", "entrance_id", "lat", "lon", "address_complete"]) {
    if (indices[name] === undefined || headers.filter((header) => header === name).length !== 1) {
      throw new Error(`The CSV needs one '${name}' column before editing a pin.`);
    }
  }
  if (parsed.rows.some((row) => row.length !== headers.length)) {
    throw new Error("Fix CSV row lengths before editing a pin.");
  }
  const selected = parsed.rows.filter((row) => row[indices.order_id] === orderId);
  if (selected.length !== 1) throw new Error("Select one unique order ID from the reviewed CSV.");
  const entranceId = selected[0][indices.entrance_id];
  if (!entranceId) throw new Error("The selected order has no entrance ID.");
  const targetEntranceId = requestedEntranceId === undefined ? entranceId : requestedEntranceId.trim();
  if (targetEntranceId !== entranceId && !/^[A-Za-z0-9_-]{1,64}$/.test(targetEntranceId)) {
    throw new Error("Use a short anonymised entrance ID with only letters, digits, underscores, or hyphens.");
  }
  for (const name of ["postal_code", "building_ref", "floor_ref", "landmark_ref"] as const) {
    const value = references?.[name];
    if (value === undefined) continue;
    const normalized = value.trim();
    if (!normalized && indices[name] === undefined) continue;
    if (name === "postal_code" && normalized && !/^[1-9][0-9]{5}$/.test(normalized)) {
      throw new Error("postal_code must be a six-digit Indian PIN starting with 1-9.");
    }
    if (name !== "postal_code" && normalized && (!/^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$/.test(normalized) ||
        /[6-9][0-9]{9}/.test(normalized) || /^[0-9]{7,}$/.test(normalized))) {
      throw new Error(`${name} must be a short pseudonymous code, not a name, phone number, or address text.`);
    }
    if (indices[name] === undefined) {
      indices[name] = headers.length;
      headers.push(name);
      parsed.rows.forEach((row) => row.push(""));
    }
  }
  const movedToAnotherEntrance = targetEntranceId !== entranceId;
  const revised = parsed.rows.map((row) => {
    const next = [...row];
    if ((!movedToAnotherEntrance && row[indices.entrance_id] === entranceId) ||
        (movedToAnotherEntrance && row[indices.order_id] === orderId)) {
      next[indices.lat] = String(lat);
      next[indices.lon] = String(lon);
    }
    if (movedToAnotherEntrance && row[indices.order_id] === orderId) next[indices.entrance_id] = targetEntranceId;
    if (confirmDetails && row[indices.order_id] === orderId) next[indices.address_complete] = "1";
    if (row[indices.order_id] === orderId) {
      for (const name of ["postal_code", "building_ref", "floor_ref", "landmark_ref"] as const) {
        if (references?.[name] !== undefined && indices[name] !== undefined) next[indices[name]] = references[name].trim();
      }
    }
    return next;
  });
  const csvCell = (value: string) => `"${value.replaceAll('"', '""')}"`;
  return [headers, ...revised].map((row) => row.map(csvCell).join(",")).join("\r\n") + "\r\n";
}

type Pin = Pick<AddressReferences, "postal_code" | "building_ref"> & {
  entrance_id: string; lat: number; lon: number;
};

export function pinFile(items: Pin[]) {
  const rows = items.map(({ entrance_id, postal_code, building_ref, lat, lon }) =>
    ({ entrance_id, postal_code, building_ref, lat, lon }));
  return JSON.stringify({ format: "raahi-pins-1", rows }, null, 2);
}

export function readPins(text: string): Pin[] {
  const file = JSON.parse(text);
  if (file?.format !== "raahi-pins-1" || !Array.isArray(file.rows) ||
      !file.rows.length || file.rows.length > 200 || !file.rows.every((p: Pin) =>
        p && typeof p.entrance_id === "string" && p.entrance_id.trim() &&
        typeof p.postal_code === "string" && typeof p.building_ref === "string" &&
        Number.isFinite(p.lat) && Math.abs(p.lat) <= 90 &&
        Number.isFinite(p.lon) && Math.abs(p.lon) <= 180 &&
        (Math.abs(p.lat) >= 0.0001 || Math.abs(p.lon) >= 0.0001))) {
    throw new Error("Choose a valid Raahi pin file with up to 200 rows and no placeholder pins.");
  }
  return file.rows;
}

export function matchPin(saved: Pin[], current: Pin[], id: string) {
  const source = saved.filter(p => p.entrance_id === id);
  const target = current.filter(p => p.entrance_id === id);
  if (!source.length || !target.length) return null;
  const first = source[0];
  if (source.some(p => p.lat !== first.lat || p.lon !== first.lon) ||
      [...source, ...target].some(p => p.postal_code !== first.postal_code ||
        p.building_ref !== first.building_ref)) return null;
  return first;
}
