"""Shared travel matrix calculation, OSRM road network integration, local matrix loading, validation, and caching."""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import math
import os
from collections import deque
from pathlib import Path
from urllib.parse import urlsplit
from typing import Any, Iterable

import httpx

from raahi.config import is_public_demo
from raahi.models import Order, ScenarioSettings, TravelMatrix

EARTH_RADIUS_M = 6_371_000.0
UNREACHABLE_SENTINEL = 10**9
DEFAULT_CACHE_DIR = Path(__file__).resolve().parent.parent / "data" / "cache"
BUNDLED_CACHE_DIR = Path(__file__).resolve().parent.parent / "data" / "precomputed"


def validate_public_routing_settings(settings: ScenarioSettings) -> None:
    """Reject user-selected network destinations outside approved public OSRM providers."""
    if os.getenv("RAAHI_OFFLINE_DEMO", "0") == "1" and settings.routing_provider == "osrm":
        raise ValueError("External OSRM routing is disabled in offline finale mode. Choose offline Haversine.")
    if not is_public_demo() or settings.routing_provider != "osrm":
        return
    allowed = [url.strip().rstrip("/") for url in os.getenv("RAAHI_ALLOWED_OSRM_URLS", "https://router.project-osrm.org").split(",") if url.strip()]
    candidate = settings.osrm_base_url.rstrip("/")
    parsed = urlsplit(candidate)
    if (
        candidate not in allowed
        or parsed.scheme != "https"
        or not parsed.hostname
        or parsed.username is not None
        or parsed.password is not None
        or parsed.query
        or parsed.fragment
        or settings.osrm_profile != "driving"
    ):
        raise ValueError("This OSRM endpoint or profile is not approved for the public demo.")


def haversine_metres(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Great-circle distance in metres between two WGS84 coordinates."""
    phi1 = math.radians(lat1)
    phi2 = math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlambda = math.radians(lon2 - lon1)
    a = math.sin(dphi / 2.0) ** 2 + math.cos(phi1) * math.cos(phi2) * math.sin(dlambda / 2.0) ** 2
    c = 2.0 * math.atan2(math.sqrt(a), math.sqrt(max(0.0, 1.0 - a)))
    return EARTH_RADIUS_M * c


def compute_matrix_cache_key(
    ordered_locations: list[tuple[str, float, float]],
    detour_factor: float,
    speed_kmh: float,
    provider: str = "haversine_detour",
    osrm_base_url: str = "",
    osrm_profile: str = "",
) -> str:
    """Key caches by coordinates, location order, and provider settings."""
    payload = {
        "provider": provider,
        "detour_factor": round(detour_factor, 6),
        "speed_kmh": round(speed_kmh, 6),
        "osrm_base_url": osrm_base_url.rstrip("/"),
        "osrm_profile": osrm_profile,
        "locations": [(loc_id, round(lat, 6), round(lon, 6)) for loc_id, lat, lon in ordered_locations],
    }
    raw = json.dumps(payload, separators=(",", ":"), sort_keys=True)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


_MATRIX_CACHE: dict[str, TravelMatrix] = {}
_ROUTE_GEOM_CACHE: dict[str, dict[str, Any]] = {}


def clear_matrix_cache() -> None:
    """Clear in-memory matrix and route geometry caches."""
    _MATRIX_CACHE.clear()
    _ROUTE_GEOM_CACHE.clear()


def validate_travel_matrix(matrix: TravelMatrix) -> list[str]:
    """Validate dimensions, non-negative integers, zero diagonal, and reachability from depot."""
    errors: list[str] = []
    n = len(matrix.location_ids)
    if n == 0:
        return ["Matrix contains zero locations."]

    if len(matrix.distance_m) != n or any(len(row) != n for row in matrix.distance_m):
        errors.append("distance_m dimensions do not match location_ids length.")
    if len(matrix.duration_s) != n or any(len(row) != n for row in matrix.duration_s):
        errors.append("duration_s dimensions do not match location_ids length.")
    if errors:
        return errors

    for i in range(n):
        if matrix.distance_m[i][i] != 0 or matrix.duration_s[i][i] != 0:
            errors.append(f"Non-zero diagonal entry at index {i} ({matrix.location_ids[i]}).")
            break

    for i in range(n):
        for j in range(n):
            d = matrix.distance_m[i][j]
            t = matrix.duration_s[i][j]
            if not isinstance(d, int) or not isinstance(t, int) or d < 0 or t < 0:
                errors.append(f"Negative or non-integer travel entry at ({i}, {j}).")
                break
        if errors:
            break

    def bfs_reachable(reverse: bool = False) -> set[int]:
        visited = {0}
        q: deque[int] = deque([0])
        while q:
            u = q.popleft()
            for v in range(n):
                if v in visited:
                    continue
                d = matrix.distance_m[v][u] if reverse else matrix.distance_m[u][v]
                t = matrix.duration_s[v][u] if reverse else matrix.duration_s[u][v]
                if d < UNREACHABLE_SENTINEL and t < UNREACHABLE_SENTINEL:
                    visited.add(v)
                    q.append(v)
        return visited

    fwd = bfs_reachable(reverse=False)
    bwd = bfs_reachable(reverse=True)
    missing_fwd = [matrix.location_ids[i] for i in range(n) if i not in fwd]
    missing_bwd = [matrix.location_ids[i] for i in range(n) if i not in bwd]
    if missing_fwd:
        errors.append(f"Unreachable location(s) from depot: {', '.join(missing_fwd)}.")
    if missing_bwd:
        errors.append(f"Location(s) with no return path to depot: {', '.join(missing_bwd)}.")

    return errors


def _build_offline_haversine_matrix(
    ordered_locations: list[tuple[str, float, float]],
    settings: ScenarioSettings,
    generated_date: str | None,
    cache_key: str,
    fallback_used: bool = False,
    fallback_reason: str = "",
) -> TravelMatrix:
    n = len(ordered_locations)
    speed_mps = (settings.speed_kmh * 1000.0) / 3600.0
    distance_m = [[0] * n for _ in range(n)]
    duration_s = [[0] * n for _ in range(n)]

    for i in range(n):
        _, lat1, lon1 = ordered_locations[i]
        for j in range(n):
            if i == j:
                continue
            _, lat2, lon2 = ordered_locations[j]
            straight = haversine_metres(lat1, lon1, lat2, lon2)
            dist = int(round(straight * settings.detour_factor))
            if straight > 1.0 and dist == 0:
                dist = 1
            dur = int(round(dist / speed_mps))
            if dist > 0 and dur == 0:
                dur = 1
            distance_m[i][j] = dist
            duration_s[i][j] = dur

    coords = {loc_id: (lat, lon) for loc_id, lat, lon in ordered_locations}
    src = f"Haversine x {settings.detour_factor:.2f} detour @ {settings.speed_kmh:.1f} km/h (offline)"
    if fallback_used:
        src = f"{src} [OSRM fallback]"
    mat = TravelMatrix(
        location_ids=[loc_id for loc_id, _, _ in ordered_locations],
        coords=coords,
        distance_m=distance_m,
        duration_s=duration_s,
        source=src,
        profile="two_wheeler_urban_simulated",
        units="metres,seconds",
        generated_date=generated_date or dt.date.today().isoformat(),
        is_estimated=True,
        cache_key=cache_key,
        fallback_used=fallback_used,
        fallback_reason=fallback_reason,
    )
    errs = validate_travel_matrix(mat)
    if errs:
        raise ValueError("Generated travel matrix failed validation: " + "; ".join(errs))
    return mat


def classify_routing_mode(
    routing_provider: str,
    is_estimated: bool,
    fallback_used: bool,
    cache_hit: bool,
) -> str:
    """Classify active routing state into explicit UI/telemetry mode string."""
    if fallback_used:
        return "osrm_fallback_offline"
    if routing_provider == "osrm" and not is_estimated:
        return "osrm_cached" if cache_hit else "osrm_live"
    if routing_provider == "local_json" and not is_estimated:
        return "local_json"
    return "offline_estimated"


def _fetch_osrm_table(
    ordered_locations: list[tuple[str, float, float]],
    base_url: str,
    profile: str,
    timeout_s: float = 8.0,
) -> tuple[list[list[int]], list[list[int]]]:
    """Query OSRM Table API for asymmetric road distance (m) and duration (s) matrices."""
    n = len(ordered_locations)
    clean_base = base_url.rstrip("/")
    is_public_demo = "router.project-osrm.org" in clean_base.lower()
    if is_public_demo and n > 95:
        raise RuntimeError(
            f"Public OSRM demo server limit exceeded ({n} > 95 locations); use a local OSRM instance or offline fallback."
        )

    coord_str = ";".join(f"{lon:.6f},{lat:.6f}" for _, lat, lon in ordered_locations)
    url = f"{clean_base}/table/v1/{profile}/{coord_str}"
    headers = {"User-Agent": "Raahi-LastMile-Prototype/1.0 (local research/demo)"}
    is_local = any(h in clean_base.lower() for h in ("127.0.0.1", "localhost"))

    with httpx.Client(timeout=timeout_s, headers=headers, trust_env=not is_local) as client:
        resp = client.get(url, params={"annotations": "distance,duration"})
        resp.raise_for_status()
        payload = resp.json()

    if payload.get("code") != "Ok":
        raise RuntimeError(f"OSRM Table error: {payload.get('code')} - {payload.get('message', '')}")

    raw_dist = payload.get("distances")
    raw_dur = payload.get("durations")
    if not isinstance(raw_dist, list) or not isinstance(raw_dur, list) or len(raw_dist) != n or len(raw_dur) != n:
        raise RuntimeError("OSRM Table returned malformed matrix dimensions.")

    distance_m = [[0] * n for _ in range(n)]
    duration_s = [[0] * n for _ in range(n)]
    for i in range(n):
        if len(raw_dist[i]) != n or len(raw_dur[i]) != n:
            raise RuntimeError("OSRM Table returned ragged matrix row.")
        for j in range(n):
            if i == j:
                continue
            d_val = raw_dist[i][j]
            t_val = raw_dur[i][j]
            if d_val is None or t_val is None:
                distance_m[i][j] = UNREACHABLE_SENTINEL
                duration_s[i][j] = UNREACHABLE_SENTINEL
            else:
                d_int = int(round(float(d_val)))
                t_int = int(round(float(t_val)))
                if float(d_val) > 0 and d_int == 0:
                    d_int = 1
                if float(t_val) > 0 and t_int == 0:
                    t_int = 1
                distance_m[i][j] = max(0, d_int)
                duration_s[i][j] = max(0, t_int)

    return distance_m, duration_s


def _save_matrix_cache(cache_file: Path, mat: TravelMatrix) -> None:
    cache_file.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "location_ids": mat.location_ids,
        "coords": {k: [v[0], v[1]] for k, v in mat.coords.items()},
        "distance_m": mat.distance_m,
        "duration_s": mat.duration_s,
        "source": mat.source,
        "profile": mat.profile,
        "units": mat.units,
        "generated_date": mat.generated_date,
        "is_estimated": mat.is_estimated,
        "cache_key": mat.cache_key,
    }
    cache_file.write_text(json.dumps(payload), encoding="utf-8")


def build_travel_matrix(
    orders: Iterable[Order],
    settings: ScenarioSettings,
    generated_date: str | None = None,
    cache_dir: Path | None = None,
    use_memory_cache: bool = True,
) -> TravelMatrix:
    """Build or retrieve cached shared integer travel matrix (metres, seconds) including depot.

    Supports offline Haversine+detour and OSRM Table API with automatic offline fallback.
    """
    validate_public_routing_settings(settings)
    if settings.detour_factor <= 0:
        raise ValueError("detour_factor must be positive.")
    if settings.speed_kmh <= 0:
        raise ValueError("speed_kmh must be positive.")

    ordered_locations: list[tuple[str, float, float]] = [
        (settings.depot_id, settings.depot_lat, settings.depot_lon)
    ]
    seen: set[str] = {settings.depot_id}
    for o in orders:
        if o.entrance_id not in seen:
            ordered_locations.append((o.entrance_id, o.lat, o.lon))
            seen.add(o.entrance_id)

    c_dir = cache_dir or DEFAULT_CACHE_DIR

    if settings.routing_provider == "osrm":
        osrm_key = compute_matrix_cache_key(
            ordered_locations,
            settings.detour_factor,
            settings.speed_kmh,
            provider="osrm",
            osrm_base_url=settings.osrm_base_url,
            osrm_profile=settings.osrm_profile,
        )
        if use_memory_cache and osrm_key in _MATRIX_CACHE:
            cached_m = _MATRIX_CACHE[osrm_key]
            cached_m.cache_hit = True
            return cached_m

        cache_file = c_dir / f"matrix_osrm_{osrm_key}.json"
        for candidate in (cache_file, BUNDLED_CACHE_DIR / cache_file.name):
            if candidate.exists():
                mat_cached, errs = load_local_matrix_json(candidate.read_text(encoding="utf-8"))
                if mat_cached is not None and not errs:
                    mat_cached.cache_hit = True
                    if use_memory_cache:
                        _MATRIX_CACHE[osrm_key] = mat_cached
                    return mat_cached

        try:
            dist_m, dur_s = _fetch_osrm_table(
                ordered_locations,
                base_url=settings.osrm_base_url,
                profile=settings.osrm_profile,
            )
            coords = {loc_id: (lat, lon) for loc_id, lat, lon in ordered_locations}
            mat = TravelMatrix(
                location_ids=[loc_id for loc_id, _, _ in ordered_locations],
                coords=coords,
                distance_m=dist_m,
                duration_s=dur_s,
                source=f"OSRM OpenStreetMap ({settings.osrm_base_url.rstrip('/')})",
                profile=f"{settings.osrm_profile} (static road network; not live traffic)",
                units="metres,seconds",
                generated_date=generated_date or dt.date.today().isoformat(),
                is_estimated=False,
                cache_key=osrm_key,
                fallback_used=False,
                fallback_reason="",
                cache_hit=False,
            )
            errs = validate_travel_matrix(mat)
            if errs:
                raise RuntimeError("OSRM matrix reachability check failed: " + "; ".join(errs))
            _save_matrix_cache(cache_file, mat)
            if use_memory_cache:
                _MATRIX_CACHE[osrm_key] = mat
            return mat
        except Exception as exc:
            # Graceful fallback to offline Haversine without discarding request
            off_key = compute_matrix_cache_key(
                ordered_locations,
                settings.detour_factor,
                settings.speed_kmh,
                provider="haversine_detour",
            )
            return _build_offline_haversine_matrix(
                ordered_locations,
                settings,
                generated_date,
                off_key,
                fallback_used=True,
                fallback_reason=str(exc),
            )

    cache_key = compute_matrix_cache_key(
        ordered_locations,
        settings.detour_factor,
        settings.speed_kmh,
        provider="haversine_detour",
    )
    if use_memory_cache and cache_key in _MATRIX_CACHE:
        cached_m = _MATRIX_CACHE[cache_key]
        cached_m.cache_hit = True
        return cached_m

    mat = _build_offline_haversine_matrix(ordered_locations, settings, generated_date, cache_key)
    if use_memory_cache:
        _MATRIX_CACHE[cache_key] = mat
    return mat


def get_route_geometry(
    waypoints: list[tuple[float, float]],
    settings: ScenarioSettings,
    cache_dir: Path | None = None,
    timeout_s: float = 8.0,
    use_memory_cache: bool = True,
) -> dict[str, Any]:
    """Fetch road-following GeoJSON coordinates via OSRM Route service, or schematic polyline offline."""
    validate_public_routing_settings(settings)
    schematic_coords = [[round(lon, 6), round(lat, 6)] for lat, lon in waypoints]
    if len(waypoints) < 2:
        return {
            "coordinates": schematic_coords,
            "geometry_source": "schematic",
            "fallback_used": False,
            "fallback_reason": "",
            "cache_hit": False,
        }

    if settings.routing_provider != "osrm":
        return {
            "coordinates": schematic_coords,
            "geometry_source": "schematic",
            "fallback_used": False,
            "fallback_reason": "",
            "cache_hit": False,
        }

    clean_base = settings.osrm_base_url.rstrip("/")
    payload_key = json.dumps(
        {
            "base": clean_base,
            "profile": settings.osrm_profile,
            "pts": [[round(lat, 6), round(lon, 6)] for lat, lon in waypoints],
        },
        separators=(",", ":"),
    )
    geom_key = hashlib.sha256(payload_key.encode("utf-8")).hexdigest()[:16]
    if use_memory_cache and geom_key in _ROUTE_GEOM_CACHE:
        return {**_ROUTE_GEOM_CACHE[geom_key], "cache_hit": True}

    c_dir = cache_dir or DEFAULT_CACHE_DIR
    cache_file = c_dir / f"route_osrm_{geom_key}.json"
    for candidate in (cache_file, BUNDLED_CACHE_DIR / cache_file.name):
        if candidate.exists():
            try:
                cached = json.loads(candidate.read_text(encoding="utf-8"))
                if cached.get("geometry_source") == "osrm_road" and cached.get("coordinates"):
                    if use_memory_cache:
                        _ROUTE_GEOM_CACHE[geom_key] = cached
                    return {**cached, "cache_hit": True}
            except (json.JSONDecodeError, AttributeError):
                pass

    try:
        coord_str = ";".join(f"{lon:.6f},{lat:.6f}" for lat, lon in waypoints)
        url = f"{clean_base}/route/v1/{settings.osrm_profile}/{coord_str}"
        headers = {"User-Agent": "Raahi-LastMile-Prototype/1.0 (local research/demo)"}
        is_local = any(h in clean_base.lower() for h in ("127.0.0.1", "localhost"))
        with httpx.Client(timeout=timeout_s, headers=headers, trust_env=not is_local) as client:
            resp = client.get(url, params={"overview": "full", "geometries": "geojson"})
            resp.raise_for_status()
            data = resp.json()
        if data.get("code") != "Ok" or not data.get("routes"):
            raise RuntimeError(f"OSRM Route error: {data.get('code')} - {data.get('message', '')}")
        coords = data["routes"][0]["geometry"]["coordinates"]
        result = {
            "coordinates": coords,
            "geometry_source": "osrm_road",
            "fallback_used": False,
            "fallback_reason": "",
            "cache_hit": False,
            "attribution": "OpenStreetMap / OSRM (static road network; not live traffic)",
        }
        cache_file.parent.mkdir(parents=True, exist_ok=True)
        cache_file.write_text(json.dumps(result), encoding="utf-8")
        if use_memory_cache:
            _ROUTE_GEOM_CACHE[geom_key] = result
        return result
    except Exception as exc:
        return {
            "coordinates": schematic_coords,
            "geometry_source": "schematic",
            "fallback_used": True,
            "fallback_reason": str(exc),
            "cache_hit": False,
        }


def load_local_matrix_json(raw_json: str) -> tuple[TravelMatrix | None, list[str]]:
    """Load and validate a local travel matrix JSON keyed by location IDs with metadata."""
    try:
        data = json.loads(raw_json)
    except json.JSONDecodeError as exc:
        return None, [f"Invalid matrix JSON: {exc}"]

    required_keys = {"location_ids", "distance_m", "duration_s", "source", "profile", "units", "generated_date"}
    missing = sorted(required_keys - set(data.keys()))
    if missing:
        return None, [f"Matrix JSON missing required metadata/fields: {', '.join(missing)}."]

    location_ids = [str(x) for x in data["location_ids"]]
    raw_coords = data.get("coords", {})
    coords: dict[str, tuple[float, float]] = {}
    for loc_id in location_ids:
        if loc_id in raw_coords and len(raw_coords[loc_id]) == 2:
            coords[loc_id] = (float(raw_coords[loc_id][0]), float(raw_coords[loc_id][1]))
        else:
            coords[loc_id] = (0.0, 0.0)

    try:
        distance_m = [[int(v) for v in row] for row in data["distance_m"]]
        duration_s = [[int(v) for v in row] for row in data["duration_s"]]
    except (TypeError, ValueError) as exc:
        return None, [f"Matrix distance_m/duration_s entries must be integers: {exc}"]

    mat = TravelMatrix(
        location_ids=location_ids,
        coords=coords,
        distance_m=distance_m,
        duration_s=duration_s,
        source=str(data["source"]),
        profile=str(data["profile"]),
        units=str(data["units"]),
        generated_date=str(data["generated_date"]),
        is_estimated=bool(data.get("is_estimated", False)),
        cache_key=str(data.get("cache_key", "")),
    )
    errs = validate_travel_matrix(mat)
    if errs:
        return None, errs
    return mat, []
