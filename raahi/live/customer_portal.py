"""Token-isolated synthetic Customer Self-Service Portal & simulated notification log."""

from __future__ import annotations

import secrets
import uuid
from typing import Any

from raahi.live.disruptions import trigger_disruption
from raahi.live.models import SimulationState, append_timeline_event
from raahi.models import Order, ist_to_seconds, seconds_to_ist, slot_for_time
from raahi.risk import RiskModelBundle
from raahi.storage import RaahiStorage, now_ist_iso


def ensure_customer_tokens_for_batch(
    storage: RaahiStorage,
    batch_id: str,
    orders: list[Order],
) -> dict[str, str]:
    """Ensure every order in batch_id has a unique random access token persisted in SQLite.

    Returns mapping {order_id: token}.
    """
    existing = storage.list_customer_tokens_for_batch(batch_id)
    by_oid = {row["order_id"]: row for row in existing}
    mapping: dict[str, str] = {}

    for o in orders:
        if o.order_id in by_oid:
            mapping[o.order_id] = by_oid[o.order_id]["token"]
            continue
        tok = f"cust_{secrets.token_urlsafe(10)}"
        rec = {
            "order_id": o.order_id,
            "customer_alias": f"Resident · {o.entrance_id}",
            "landmark_note": "",
            "security_desk_authorized": False,
            "availability_confirmed": o.has_confirmation,
            "notifications": [
                {
                    "id": f"NOTIF_{uuid.uuid4().hex[:6].upper()}",
                    "channel": "SIMULATED_PORTAL",
                    "timestamp_ist": now_ist_iso(),
                    "message": (
                        f"Your parcel {o.order_id} is scheduled for {seconds_to_ist(o.window_start_s)}–"
                        f"{seconds_to_ist(o.window_end_s)} local time at gate {o.entrance_id}. "
                        f"No live SMS sent (simulated notification)."
                    ),
                }
            ],
        }
        storage.save_customer_token(tok, batch_id, o.order_id, rec)
        mapping[o.order_id] = tok
    return mapping


def _feasible_slot_options(order: Order, rb: RiskModelBundle, min_start_s: int, shift_start_s: int = 9*3600, shift_end_s: int = 18*3600) -> list[dict[str, Any]]:
    slots = [
        ("morning", "Morning (09:00–12:00 local time)", 9 * 3600, 12 * 3600),
        ("afternoon", "Afternoon (12:00–16:00 local time)", 12 * 3600, 16 * 3600),
        ("evening", "Evening (16:00–18:00 local time)", 16 * 3600, 18 * 3600),
    ]
    out: list[dict[str, Any]] = []
    for name, label, s0, s1 in slots:
        lo = max(order.window_start_s, s0, min_start_s, shift_start_s)
        hi = min(order.window_end_s, s1, shift_end_s)
        if hi - lo < 300:
            continue
        p_fail = rb.score_order_slot(order, name)[0] if rb.available else 0.0
        out.append(
            {
                "slot": name,
                "label": label,
                "start_ist": seconds_to_ist(lo),
                "end_ist": seconds_to_ist(hi),
                "estimated_success_pct": round((1.0 - p_fail) * 100.0, 1),
            }
        )
    return out


def build_customer_portal_view(
    token: str,
    storage: RaahiStorage,
    sim_state: SimulationState,
    rb: RiskModelBundle,
) -> dict[str, Any] | None:
    """Strictly return ONLY the single customer's order tied to token (zero cross-order leakage)."""
    row = storage.load_customer_by_token(token)
    if row is None or row["batch_id"] != sim_state.batch_id:
        return None
    oid = row["order_id"]
    rec = dict(row["record"])
    order = next((o for o in sim_state.orders if o.order_id == oid), None)
    if order is None:
        return None

    ost = sim_state.order_states.get(oid)
    eta_s = ost.eta_s if ost else None
    eta_window = (
        f"{seconds_to_ist(max(order.effective_start_s, eta_s - 900))}–"
        f"{seconds_to_ist(min(order.effective_end_s, eta_s + 900))} local time"
        if eta_s is not None
        else f"{seconds_to_ist(order.effective_start_s)}–{seconds_to_ist(order.effective_end_s)} local time"
    )
    status_display = ost.status if ost else "pending"

    return {
        "token": token,
        "order_id": oid,
        "customer_alias": rec.get("customer_alias", f"Resident · {order.entrance_id}"),
        "entrance_id": order.entrance_id,
        "weight_g": order.weight_g,
        "payment": order.payment,
        "delivery_status": status_display,
        "promised_window_ist": f"{seconds_to_ist(order.window_start_s)}–{seconds_to_ist(order.window_end_s)} local time",
        "confirmed_window_ist": (
            f"{seconds_to_ist(order.confirmed_start_s)}–{seconds_to_ist(order.confirmed_end_s)} local time"
            if order.has_confirmation
            else None
        ),
        "eta_window_ist": eta_window,
        "exact_eta_ist": f"{seconds_to_ist(eta_s)} local time" if eta_s is not None else "Pending dispatch",
        "availability_confirmed": order.has_confirmation,
        "availability_source": (ost.availability_source if ost and ost.availability_source else
                                "original" if order.has_confirmation else None),
        "landmark_note": ost.landmark_note if ost and ost.landmark_note else rec.get("landmark_note", ""),
        "security_desk_authorized": (
            ost.security_desk_authorized if ost else bool(rec.get("security_desk_authorized", False))
        ),
        "feasible_slots": _feasible_slot_options(order, rb, sim_state.sim_time_s, sim_state.settings.shift_start_s, sim_state.settings.shift_end_s),
        "notifications": list(rec.get("notifications", [])),
        "simulated_notice": "Demo tracking portal. Notifications are simulated; no messages are sent.",
    }


def handle_customer_action(
    token: str,
    action: str,
    payload: dict[str, Any],
    storage: RaahiStorage,
    sim_state: SimulationState,
    rb: RiskModelBundle,
) -> tuple[bool, dict[str, Any]]:
    """Process a customer portal action, persist token state, notify dispatcher, and update schedule/risk."""
    row = storage.load_customer_by_token(token)
    if row is None or row["batch_id"] != sim_state.batch_id:
        return False, {"detail": "Invalid or expired customer tracking token."}

    oid = row["order_id"]
    batch_id = row["batch_id"]
    rec = dict(row["record"])
    order = next((o for o in sim_state.orders if o.order_id == oid), None)
    ost = sim_state.order_states.get(oid)
    if order is None or ost is None:
        return False, {"detail": f"Order '{oid}' is no longer in the active simulation."}

    notifs: list[dict[str, Any]] = list(rec.get("notifications", []))
    req_summary = ""
    replan_proposal = None

    if action == "confirm_availability":
        if ost.status != "pending":
            return False, {"detail": f"Order {oid} is already '{ost.status}'."}
        rec["availability_confirmed"] = True
        cs = str(payload.get("start_ist", seconds_to_ist(order.effective_start_s)))
        ce = str(payload.get("end_ist", seconds_to_ist(order.effective_end_s)))
        req_summary = f"Customer confirmed availability for {oid} ({cs}–{ce} local time)."
        res = trigger_disruption(
            sim_state,
            rb,
            event_type="customer_unavailable",
            params={"order_id": oid, "new_start_ist": cs, "new_end_ist": ce, "customer_action": "confirm_availability"},
        )
        replan_proposal = res.get("proposal")

    elif action == "request_slot":
        if ost.status != "pending":
            return False, {"detail": f"Order {oid} is already '{ost.status}'."}
        cs = str(payload.get("start_ist", "16:00"))
        ce = str(payload.get("end_ist", "18:00"))
        s_sec = ist_to_seconds(cs)
        e_sec = ist_to_seconds(ce)
        if s_sec < order.window_start_s or e_sec > order.window_end_s:
            # Clamp cleanly or reject out-of-promise window? Clamp intersection when valid
            lo = max(s_sec, order.window_start_s)
            hi = min(e_sec, order.window_end_s)
            if hi - lo < 300:
                return False, {
                    "detail": (
                        f"Requested window {cs}–{ce} local time does not overlap promised delivery bounds "
                        f"{seconds_to_ist(order.window_start_s)}–{seconds_to_ist(order.window_end_s)} local time."
                    )
                }
            cs, ce = seconds_to_ist(lo), seconds_to_ist(hi)
        rec["availability_confirmed"] = True
        req_summary = f"Customer requested slot change for {oid} to {cs}–{ce} local time."
        res = trigger_disruption(
            sim_state,
            rb,
            event_type="customer_unavailable",
            params={"order_id": oid, "new_start_ist": cs, "new_end_ist": ce, "customer_action": "request_slot"},
        )
        replan_proposal = res.get("proposal")

    elif action == "add_landmark":
        landmark = str(payload.get("landmark", "")).strip()
        if not landmark:
            return False, {"detail": "Please enter a non-empty landmark description."}
        rec["landmark_note"] = landmark[:160]
        ost.landmark_note = rec["landmark_note"]
        req_summary = f"Customer added delivery landmark for {oid}: \"{rec['landmark_note']}\"."

    elif action == "authorize_security_desk":
        authorized = bool(payload.get("authorized", True))
        rec["security_desk_authorized"] = authorized
        ost.security_desk_authorized = authorized
        # Authorizing gate/security desk lowers handover unavailability risk deterministically
        if authorized:
            ost.failure_prob = round(max(0.03, ost.failure_prob * 0.45), 4)
        req_summary = (
            f"Customer authorized security-desk drop-off for {oid} (risk updated to {ost.failure_prob * 100:.1f}%)."
            if authorized
            else f"Customer revoked security-desk authorization for {oid}."
        )
    else:
        return False, {"detail": f"Unsupported customer action '{action}'."}

    notifs.insert(
        0,
        {
            "id": f"NOTIF_{uuid.uuid4().hex[:6].upper()}",
            "channel": "SIMULATED_PORTAL",
            "timestamp_ist": now_ist_iso(),
            "message": f"Confirmed: {req_summary}",
        },
    )
    rec["notifications"] = notifs[:25]
    storage.save_customer_token(token, batch_id, oid, rec)

    sim_state.customer_requests.insert(
        0,
        {
            "request_id": f"CREQ_{uuid.uuid4().hex[:8].upper()}",
            "order_id": oid,
            "action": action,
            "summary": req_summary,
            "sim_time_ist": seconds_to_ist(sim_state.sim_time_s),
            "created_at_ist": now_ist_iso(),
            "has_proposal": replan_proposal is not None,
        },
    )
    append_timeline_event(
        sim_state,
        event_type="customer_portal_request",
        title=f"Customer Action ({oid})",
        summary=req_summary,
        details={"order_id": oid, "action": action},
    )
    view = build_customer_portal_view(token, storage, sim_state, rb)
    return True, {
        "message": req_summary,
        "customer_view": view,
        "proposal": replan_proposal,
    }
