"""Runtime environment configuration flags for Raahi."""

from __future__ import annotations

import os

from raahi.config import is_public_demo

_TRUTHY = {"1", "true", "yes", "on"}


def is_csv_upload_allowed() -> bool:
    """Determine effective CSV upload permission from RAAHI_PUBLIC_DEMO and RAAHI_ALLOW_CSV_UPLOADS.

    - Public demo ON  + RAAHI_ALLOW_CSV_UPLOADS=1      -> True (validated & session-isolated)
    - Public demo ON  + RAAHI_ALLOW_CSV_UPLOADS unset/0 -> False (public demo read-only upload guard)
    - Public demo OFF + RAAHI_ALLOW_CSV_UPLOADS unset   -> True (existing local default)
    - Public demo OFF + RAAHI_ALLOW_CSV_UPLOADS=0       -> False (explicitly disabled)
    """
    raw = os.getenv("RAAHI_ALLOW_CSV_UPLOADS")
    if is_public_demo():
        return (raw or "0").strip().lower() in _TRUTHY
    if raw is None or raw.strip() == "":
        return True
    return raw.strip().lower() in _TRUTHY


def session_ttl_seconds() -> float:
    """Return idle session expiry timeout in seconds for DemoSessions."""
    raw = os.getenv("RAAHI_SESSION_TTL_SECONDS", "1800").strip()
    try:
        val = float(raw)
        return val if val > 0 else 1800.0
    except ValueError:
        return 1800.0
