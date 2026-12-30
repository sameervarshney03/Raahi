"""Opt-in, short-lived real rider location tracking with separate bearer roles."""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import threading
import time
from datetime import datetime, timezone
from typing import Any

from fastapi import HTTPException, Request

from backend.config import is_public_demo

_DIGEST = re.compile(r"[0-9a-f]{64}")
_RETENTION_SECONDS = 15 * 60
_STALE_SECONDS = 60
_OFFLINE_SECONDS = 5 * 60


def gps_available() -> bool:
    """Fail closed unless real GPS and both role credential sets are configured."""
    riders = _rider_hashes()
    dispatcher = _dispatcher_hash()
    return (not is_public_demo() and os.getenv("RAAHI_GPS_ENABLED") == "1"
            and bool(riders) and bool(dispatcher) and dispatcher not in riders.values())


def _rider_hashes() -> dict[str, str]:
    try:
        value = json.loads(os.getenv("RAAHI_GPS_RIDER_TOKEN_HASHES", "{}"))
    except (ValueError, TypeError):
        return {}
    if not isinstance(value, dict) or not value:
        return {}
    if any(not isinstance(rid, str) or not re.fullmatch(r"R[1-9][0-9]*", rid)
           or not isinstance(digest, str) or not _DIGEST.fullmatch(digest)
           for rid, digest in value.items()):
        return {}
    if len(set(value.values())) != len(value):
        return {}
    return value


def _dispatcher_hash() -> str:
    value = os.getenv("RAAHI_GPS_DISPATCHER_TOKEN_HASH", "")
    return value if _DIGEST.fullmatch(value) else ""


def _bearer(request: Request) -> str:
    auth = request.headers.get("Authorization", "")
    if not auth.startswith("Bearer ") or len(auth) > 263:
        raise HTTPException(status_code=401, detail="A valid bearer token is required.")
    token = auth[7:]
    if len(token) < 32 or not token.isascii() or any(c.isspace() for c in token):
        raise HTTPException(status_code=401, detail="A valid bearer token is required.")
    return hashlib.sha256(token.encode("ascii")).hexdigest()


def require_gps_role(request: Request, role: str) -> str:
    if not gps_available():
        raise HTTPException(status_code=404, detail="Real GPS tracking is unavailable.")
    # Proxy-to-backend connections can appear loopback even when a browser used HTTP.
    # Only a deliberately opted-in direct local development run may bypass HTTPS.
    local_http = (os.getenv("RAAHI_GPS_ALLOW_HTTP_LOOPBACK") == "1"
                  and request.client is not None
                  and request.client.host in {"127.0.0.1", "::1"})
    if request.url.scheme != "https" and not local_http:
        raise HTTPException(status_code=403, detail="HTTPS is required for real GPS tracking.")
    digest = _bearer(request)
    if role == "dispatcher":
        if hmac.compare_digest(digest, _dispatcher_hash()):
            return "dispatcher"
    else:
        for rider_id, expected in _rider_hashes().items():
            if hmac.compare_digest(digest, expected):
                return rider_id
    raise HTTPException(status_code=401, detail="Invalid GPS credentials.")


class GpsTracker:
    """Only the latest point per rider is held in process memory for 15 minutes."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._points: dict[str, dict[str, Any]] = {}
        self._problems: list[dict[str, Any]] = []

    def clear(self) -> None:
        with self._lock:
            self._points.clear()
            self._problems.clear()

    def purge_expired(self) -> None:
        with self._lock:
            self._purge(time.monotonic())

    def record(self, rider_id: str, batch_id: str, snapshot_id: str,
               lat: float, lon: float, accuracy_m: float, captured_at: datetime) -> dict[str, Any]:
        now = time.monotonic()
        with self._lock:
            self._purge(now)
            previous = self._points.get(rider_id)
            if previous and previous["sharing"] and now - previous["received_mono"] < 5:
                raise HTTPException(status_code=429, detail="Wait at least 5 seconds between location updates.")
            if previous and captured_at <= datetime.fromisoformat(previous["captured_at"]):
                raise HTTPException(status_code=409, detail="Location is older than the last accepted point.")
            capture_age = max(0.0, (datetime.now(timezone.utc) - captured_at.astimezone(timezone.utc)).total_seconds())
            point = {
                "rider_id": rider_id, "batch_id": batch_id, "snapshot_id": snapshot_id,
                "lat": lat, "lon": lon, "accuracy_m": accuracy_m,
                "captured_at": captured_at.isoformat(), "received_mono": now, "capture_age": capture_age,
                "sharing": True,
            }
            self._points[rider_id] = point
            return self._public_point(point, now)

    def stop(self, rider_id: str) -> None:
        with self._lock:
            point = self._points.get(rider_id)
            if point:
                point["sharing"] = False

    def list_for_plan(self, batch_id: str, snapshot_id: str, rider_ids: set[str]) -> list[dict[str, Any]]:
        now = time.monotonic()
        with self._lock:
            self._purge(now)
            return [self._public_point(point, now) for rid, point in self._points.items()
                    if rid in rider_ids and point["batch_id"] == batch_id and point["snapshot_id"] == snapshot_id]

    def report_problem(self, rider_id: str, batch_id: str, snapshot_id: str, category: str) -> None:
        now = time.monotonic()
        with self._lock:
            self._purge(now)
            if any(p["rider_id"] == rider_id and now - p["reported_mono"] < 30 for p in self._problems):
                raise HTTPException(status_code=429, detail="Wait 30 seconds before another problem report.")
            self._problems.append({
                "rider_id": rider_id, "batch_id": batch_id, "snapshot_id": snapshot_id,
                "category": category, "reported_at": datetime.now(timezone.utc).isoformat(),
                "reported_mono": now,
            })

    def problems_for_plan(self, batch_id: str, snapshot_id: str) -> list[dict[str, str]]:
        with self._lock:
            self._purge(time.monotonic())
            return [{key: p[key] for key in ("rider_id", "category", "reported_at")}
                    for p in self._problems if p["batch_id"] == batch_id and p["snapshot_id"] == snapshot_id]

    def _purge(self, now: float) -> None:
        for rid in list(self._points):
            if now - self._points[rid]["received_mono"] > _RETENTION_SECONDS:
                del self._points[rid]
        self._problems = [p for p in self._problems if now - p["reported_mono"] <= _RETENTION_SECONDS]

    @staticmethod
    def _public_point(point: dict[str, Any], now: float) -> dict[str, Any]:
        age = max(0, int(now - point["received_mono"] + point["capture_age"]))
        status = ("offline" if not point["sharing"] or age >= _OFFLINE_SECONDS
                  else "stale" if age >= _STALE_SECONDS else "live")
        return {key: point[key] for key in (
            "rider_id", "batch_id", "snapshot_id", "lat", "lon", "accuracy_m", "captured_at"
        )} | {"status": status, "age_seconds": age, "source": "real_gps"}


def validate_timestamp(captured_at: datetime) -> None:
    if captured_at.tzinfo is None or captured_at.utcoffset() is None:
        raise HTTPException(status_code=422, detail="Location timestamp must include a timezone.")
    age = abs((datetime.now(timezone.utc) - captured_at.astimezone(timezone.utc)).total_seconds())
    if age > 120:
        raise HTTPException(status_code=422, detail="Location timestamp must be within 2 minutes of server time.")
