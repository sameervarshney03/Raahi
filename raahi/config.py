"""Shared runtime flags for the planning core and API."""
import os


def is_public_demo() -> bool:
    """Interpret the public-demo flag identically at every boundary."""
    return os.getenv("RAAHI_PUBLIC_DEMO", "0").strip() == "1"
