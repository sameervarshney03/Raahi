"""Conservative pin quality checks for anonymised dispatch orders.

Coordinates alone cannot establish apartment, building, or entrance identity.
The review never geocodes, changes coordinates, or merges entrances.
"""

from __future__ import annotations

import math
import re
import unicodedata
from collections import defaultdict
from typing import Any, Iterable

from raahi.models import Order

_ABBREVIATIONS = {
    "apt": "apartment", "bldg": "building", "blk": "block",
    "ly": "layout", "lyt": "layout", "rd": "road", "st": "street",
}


def normalized_entrance_label(value: str) -> str:
    """Normalize anonymised label spelling for suggestions, never for routing identity."""
    clean = unicodedata.normalize("NFKC", value).casefold()
    tokens = re.findall(r"[^\W_]+", clean, flags=re.UNICODE)
    def normalize_token(token: str) -> str:
        if token.isascii() and token.isdecimal():
            return token.lstrip("0") or "0"
        return _ABBREVIATIONS.get(token, token)
    return " ".join(normalize_token(token) for token in tokens)


def _one_edit_apart(left: str, right: str) -> bool:
    """Only one insertion, deletion, or substitution; never infer physical identity."""
    if abs(len(left) - len(right)) > 1:
        return False
    if len(left) == len(right):
        return sum(a != b for a, b in zip(left, right)) == 1
    shorter, longer = sorted((left, right), key=len)
    for index in range(len(longer)):
        if longer[:index] + longer[index + 1:] == shorter:
            return True
    return False


def _possible_label_typo(left: str, right: str) -> bool:
    a, b = left.split(), right.split()
    if len(a) != len(b) or a == b:
        return False
    mismatches = [(x, y) for x, y in zip(a, b) if x != y]
    return (len(mismatches) == 1 and all(x == y for x, y in zip(a, b) if x.isdecimal() or y.isdecimal())
            and min(map(len, mismatches[0])) >= 5
            and all(token.isalpha() for token in mismatches[0])
            and _one_edit_apart(*mismatches[0]))


def _metres(a: Order, b: Order) -> float:
    """Approximate short-range distance; used only to suggest manual review."""
    lat = math.radians((a.lat + b.lat) / 2)
    north = (a.lat - b.lat) * 111_195
    east = (a.lon - b.lon) * 111_195 * math.cos(lat)
    return math.hypot(north, east)


def review_address_pins(orders: Iterable[Order]) -> dict[str, Any]:
    """Return a deterministic, bounded review report with explicit evidence."""
    items = list(orders)
    by_entrance: dict[str, Order] = {}
    postals_by_entrance: dict[str, set[str]] = defaultdict(set)
    buildings_by_entrance: dict[str, set[str]] = defaultdict(set)
    for order in items:
        by_entrance.setdefault(order.entrance_id, order)
        if order.postal_code:
            postals_by_entrance[order.entrance_id].add(order.postal_code)
        if order.building_ref:
            buildings_by_entrance[order.entrance_id].add(order.building_ref)

    neighbours: dict[str, set[str]] = defaultdict(set)
    aliases: dict[str, set[str]] = defaultdict(set)
    typos: dict[str, set[str]] = defaultdict(set)
    by_normalized: dict[str, list[str]] = defaultdict(list)
    normalized_labels = {entrance_id: normalized_entrance_label(entrance_id) for entrance_id in by_entrance}
    for entrance_id in by_entrance:
        key = normalized_labels[entrance_id]
        if key:
            by_normalized[key].append(entrance_id)
    for entrance_ids in by_normalized.values():
        if len(entrance_ids) > 1:
            for entrance_id in entrance_ids:
                aliases[entrance_id].update(other for other in entrance_ids if other != entrance_id)
    distinct = list(by_entrance.values())
    for index, left in enumerate(distinct):
        for right in distinct[index + 1:]:
            if _possible_label_typo(normalized_labels[left.entrance_id], normalized_labels[right.entrance_id]):
                typos[left.entrance_id].add(right.entrance_id)
                typos[right.entrance_id].add(left.entrance_id)
            if _metres(left, right) <= 15:
                neighbours[left.entrance_id].add(right.entrance_id)
                neighbours[right.entrance_id].add(left.entrance_id)

    reviews = []
    for order in items:
        reasons = []
        if order.address_complete == 0:
            reasons.append("Address details are marked incomplete; confirm building, floor, and delivery entrance outside this anonymised CSV.")
        if abs(order.lat) < 0.0001 and abs(order.lon) < 0.0001:
            reasons.append("Pin is near 0,0 and may be a placeholder; confirm its coordinates.")
        if len(postals_by_entrance[order.entrance_id]) > 1:
            reasons.append("Orders at this entrance have conflicting postal codes; confirm the physical delivery point and PIN separately.")
        if len(buildings_by_entrance[order.entrance_id]) > 1:
            reasons.append("Orders at this entrance have conflicting building references; confirm the entrance identity before planning.")
        nearby = sorted(neighbours[order.entrance_id])
        if nearby:
            reasons.append("Other entrance IDs have pins within 15 m; verify each physical delivery point separately.")
        possible_aliases = sorted(aliases[order.entrance_id])
        if possible_aliases:
            reasons.append("Other entrance IDs normalize to the same label; check spelling and physical identity before planning.")
        possible_typos = sorted(typos[order.entrance_id])
        if possible_typos:
            reasons.append("Other entrance IDs differ by one letter in a long label token; check spelling and physical identity before planning.")
        duplicates = sorted(neighbours[order.entrance_id] &
                            (aliases[order.entrance_id] | typos[order.entrance_id]))
        if duplicates:
            reasons.append("Possible duplicate entrance: similar labels and pins within 15 m. Check before combining stops.")
        # Count correlated label and distance warnings only once per check.
        missing = [name for name, present in (
            ("complete details flag", order.address_complete),
            ("postal PIN", order.postal_code),
            ("building reference", order.building_ref),
            ("floor or landmark reference", order.floor_ref or order.landmark_ref),
        ) if not present]
        deductions = {}
        if not order.address_complete:
            deductions["Incomplete details"] = 25
        if abs(order.lat) < 0.0001 and abs(order.lon) < 0.0001:
            deductions["Placeholder coordinates"] = 60
        if len(postals_by_entrance[order.entrance_id]) > 1:
            deductions["Conflicting PINs"] = 25
        if len(buildings_by_entrance[order.entrance_id]) > 1:
            deductions["Conflicting buildings"] = 25
        if nearby:
            deductions["Nearby entrance"] = 10
        if possible_aliases or possible_typos:
            deductions["Similar label"] = 10
        # This is an evidence label, not a calibrated probability or geocoder match.
        confidence = "needs_review" if reasons else "unverified_pin"
        reviews.append({
            "order_id": order.order_id,
            "entrance_id": order.entrance_id,
            "lat": order.lat,
            "lon": order.lon,
            "postal_code": order.postal_code,
            "building_ref": order.building_ref,
            "floor_ref": order.floor_ref,
            "landmark_ref": order.landmark_ref,
            "confidence": confidence,
            "completeness_score": 100 - 25 * len(missing),
            "missing_details": missing,
            "confidence_score": max(0, 100 - sum(deductions.values())),
            "deductions": deductions,
            "possible_duplicate_ids": duplicates,
            "reasons": reasons,
            "nearby_entrance_ids": nearby,
            "possible_alias_ids": possible_aliases,
            "possible_typo_ids": possible_typos,
        })

    return {
        "total_orders": len(reviews),
        "needs_review": sum(item["confidence"] == "needs_review" for item in reviews),
        "unverified_pins": sum(item["confidence"] == "unverified_pin" for item in reviews),
        "basis": "CSV pin, optional postal-code format and pseudonymous address references, address_complete flag, nearby distinct entrances, and conservative anonymised ID label suggestions only; no postal-area lookup, geocoding, or pin verification performed.",
        "items": reviews,
    }
