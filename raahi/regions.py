"""Opt-in regional planning fixtures from the Phase 2 data handoff.

No Amazon-derived records are bundled or fetched by the application.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
from zoneinfo import ZoneInfo

from raahi.inputs import parse_orders_csv_text
from raahi.config import is_public_demo
from raahi.models import ScenarioSettings

REGIONS = {
    "austin": ("Austin", "America/Chicago"),
    "boston": ("Boston", "America/New_York"),
    "chicago": ("Chicago", "America/Chicago"),
    "los_angeles": ("Los Angeles", "America/Los_Angeles"),
    "seattle": ("Seattle", "America/Los_Angeles"),
}
AMAZON_NOTICE = (
    "Amazon historical route sample with synthetic operational attributes and obfuscated coordinates. "
    "Routes, costs (INR assumptions) and fleet are simulated. Slot/ETA risk uses the synthetic Bengaluru model; "
    "separate Amazon research screening and matched-route benchmarks are available in Risk and Benchmarks when configured. No actual Amazon savings are claimed."
)


def _root() -> Path | None:
    if is_public_demo():
        return None
    value = os.getenv("RAAHI_REGIONAL_DATA_DIR")
    return Path(value).resolve() if value else None


def available_scenarios() -> list[dict]:
    root = _root()
    result = [{"id": "bengaluru", "city": "Bengaluru", "timezone": "Asia/Kolkata",
               "kind": "synthetic", "available": True}]
    for key, (city, tz) in REGIONS.items():
        result.append({"id": key, "city": city, "timezone": tz, "kind": "amazon_augmented",
                       "available": bool(root and (root / "all_cities" / "manifest.json").is_file()
                                         and (root / "all_cities" / f"amazon_{key}_scenario_orders.csv").is_file())})
    result.append({"id": "bengaluru_inspired", "city": "Bengaluru (Amazon-inspired)",
                   "timezone": "Asia/Kolkata", "kind": "synthetic_inspired",
                   "available": bool(root and (root / "bengaluru" / "bengaluru_amazon_informed_SYNTHETIC_orders.csv").is_file())})
    return result


def load_regional_fixture(key: str):
    root = _root()
    if key not in REGIONS and key != "bengaluru_inspired":
        raise ValueError("Unknown regional scenario.")
    if root is None:
        raise ValueError("Configure RAAHI_REGIONAL_DATA_DIR with the Phase 2 data directory.")
    if key == "bengaluru_inspired":
        file = root / "bengaluru" / "bengaluru_amazon_informed_SYNTHETIC_orders.csv"
        settings = ScenarioSettings(region_id=key, city="Bengaluru")
        label = "Bengaluru — Amazon-informed synthetic"
        expected = 60
        date = None
    else:
        city, tz = REGIONS[key]
        ZoneInfo(tz)
        folder = root / "all_cities"
        file = folder / f"amazon_{key}_scenario_orders.csv"
        try:
            manifest = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
            route = next(r for r in manifest["sample_routes"] if r["city"] == city)
            if route["file"] != file.name or route["timezone"] != tz:
                raise ValueError("Regional manifest does not match the expected city/timezone.")
            lat, lon = float(route["depot_lat"]), float(route["depot_lon"])
            if not (20 < lat < 60 and -135 < lon < -60):
                raise ValueError("Invalid US depot coordinates.")
            expected, date = int(route["n"]), route["local_date"]
            settings = ScenarioSettings(
                region_id=key, city=city, timezone=tz,
                depot_id="HUB_" + route["station_code"], depot_name=f"{city} / {route['station_code']} (obfuscated)",
                depot_lat=lat, depot_lon=lon,
                num_riders=8, rider_capacity_g=60000, shift_start_s=7*3600, shift_end_s=22*3600,
                speed_kmh=30, solver_max_iterations=100, routing_provider="offline_haversine",
            )
        except (OSError, KeyError, StopIteration, TypeError) as exc:
            raise ValueError("Missing or invalid Phase 2 regional manifest.") from exc
        label = f"{city} — Amazon augmented scenario"
    try:
        orders, errors = parse_orders_csv_text(file.read_text(encoding="utf-8-sig"))
    except OSError as exc:
        raise ValueError("Regional CSV is unavailable.") from exc
    if errors or len(orders) != expected or not 1 <= expected <= 200:
        raise ValueError("Regional CSV failed schema or record-count validation.")
    if date and any(o.date != date for o in orders):
        raise ValueError("Regional CSV dates do not match its route manifest.")
    if key in REGIONS and any(abs(o.lat-settings.depot_lat) > 2 or abs(o.lon-settings.depot_lon) > 2 for o in orders):
        raise ValueError("Regional CSV contains coordinates outside the sample depot region.")
    return orders, settings, label


def region_metadata(settings: ScenarioSettings) -> dict:
    kind = "amazon_augmented" if settings.region_id in REGIONS else (
        "synthetic_inspired" if settings.region_id == "bengaluru_inspired" else "synthetic"
    )
    return {"id": settings.region_id, "city": settings.city, "timezone": settings.timezone,
            "kind": kind, "notice": AMAZON_NOTICE if kind == "amazon_augmented" else (
                "Fully synthetic Bengaluru scenario informed by Amazon structure; no real Indian parcel records."
                if kind == "synthetic_inspired" else ""),
            "currency": "INR"}
