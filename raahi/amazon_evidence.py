"""Read local Phase 4 evidence and exact-sample retrospective screening scores.

No pickle loading or arbitrary file selection in the web service. The training CLI
creates the model and JSON sidecar offline. Never present a retrospective score as
an ETA intervention; these fields cannot estimate slot-dependent failure risk.
"""
from __future__ import annotations
import json
import math
import os
from pathlib import Path

from raahi.config import is_public_demo
from raahi.amazon_evidence_schema import AmazonRiskReport
from raahi.models import Order, ScenarioSettings
from raahi.regions import REGIONS


def _read_json(path: Path):
    if path.stat().st_size > 2_000_000:
        raise ValueError("Evidence file exceeds limit.")
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or data.get("schema_version") != 1:
        raise ValueError("Invalid evidence schema.")
    # The JSON parser accepts NaN and infinity by default; the API cannot serialize them.
    json.dumps(data, allow_nan=False)
    return data


def amazon_evidence(settings: ScenarioSettings, orders: list[Order], batch_id: str) -> dict:
    """Return offline evaluation and eligible scores for the exact active historical sample."""
    unavailable = {"available": False, "batch_id": batch_id, "region": settings.region_id,
                   "reason": "Configure the trusted local Phase 4 evidence directory."}
    directory = os.getenv("RAAHI_AMAZON_RISK_DIR")
    if not directory or is_public_demo():
        return unavailable
    root = Path(directory)
    try:
        report = _read_json(root / "amazon_risk_evaluation.json")
        AmazonRiskReport.model_validate(report)
        if report["screening_eligible"] != (report["screening_status"] == "research_only"):
            raise ValueError("Inconsistent screening status.")
    except (OSError, ValueError, TypeError):
        return {**unavailable, "reason": "Local Amazon evaluation is missing or invalid."}
    result = {"available": True, "batch_id": batch_id, "region": settings.region_id,
              "evaluation": report, "screening": None,
              "screening_reason": "Research screening is limited to exact Amazon historical route samples."}
    if not report.get("screening_eligible"):
        return {**result, "screening_reason": "Research gate not met; model is benchmark-only."}
    if settings.region_id not in REGIONS:
        return result
    try:
        sidecar = _read_json(root / "amazon_sample_screening.json")
        if sidecar.get("model_version") != report["model_version"]:
            raise ValueError("Mismatched model version.")
        sample = sidecar["samples"][settings.city]
        ids = {o.order_id for o in orders}
        rows = sample["rows"]
        # Match all records including explicit unavailable IDs. No custom or edited batch
        # should silently borrow historical scores from another scenario.
        unavailable_ids = set(sample["unavailable_ids"])
        scored = {r["order_id"] for r in rows}
        if (len(scored) != len(rows) or scored & unavailable_ids or
                scored | unavailable_ids != ids or sample["total"] != len(orders) or
                any(o.date != sample["date"] for o in orders)):
            raise ValueError("Active sample differs from evaluated sample.")
        threshold = float(report["threshold"])
        if not math.isfinite(threshold) or not 0 <= threshold <= 1:
            raise ValueError("Invalid threshold.")
        screening = []
        for row in rows:
            p = float(row["probability"])
            if not math.isfinite(p) or not 0 <= p <= 1:
                raise ValueError("Invalid prediction.")
            screening.append({"order_id": row["order_id"], "probability": p, "review": p >= threshold})
        result["screening"] = {"date": sample["date"], "split": sample["split"],
                               "unavailable": len(unavailable_ids), "total": len(orders),
                               "rows": sorted(screening,key=lambda r:(-r["probability"],r["order_id"]))}
        result["screening_reason"] = None
    except (OSError, ValueError, KeyError, TypeError):
        result["screening_reason"] = "Exact sample scores are not available for this batch."
    return result
