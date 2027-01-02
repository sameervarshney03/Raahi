"""Incident transitions run on a staged copy under the owning service lock."""
from datetime import datetime, timezone
from uuid import uuid4

from fastapi import HTTPException

from backend.schemas.incidents import Decision, Incident, Report
from raahi.live.models import SimulationState, current_stops, unresolved_live_order_ids
from raahi.models import ist_to_seconds, seconds_to_ist


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def record(item, message):
    item["history"].append({"at": now(), "message": message})


def scoped_exceptions(state, item):
    affected = set(item["affected"])
    unresolved = unresolved_live_order_ids(state) & affected
    unresolved.update(oid for oid in affected if oid in state.order_states and state.order_states[oid].status == "failed")
    return sorted(unresolved)


def public(item, state):
    view = {k: v for k, v in item.items() if not k.startswith("_")}
    # Older records may contain global exceptions; do not show unrelated parcels.
    view["exceptions"] = sorted(set(item.get("exceptions", [])) & set(item["affected"]))
    view["current_exceptions"] = (scoped_exceptions(state, item) if item["status"] in
                                  ("recovery_accepted", "recovery_rejected") else [])
    return Incident.model_validate(view)


def find(state, incident_id):
    if incident_id not in state.incidents:
        raise HTTPException(404, "Incident not found in this simulation.")
    return state.incidents[incident_id]


def validate(state: SimulationState, report: Report):
    if (report.batch_id, report.simulation_id) != (state.batch_id, state.sim_id):
        raise HTTPException(409, "Simulation changed. Refresh the current route.")
    stops = [s for s in current_stops(state) if s["rider_id"] == report.rider_id]
    if not stops or state.status == "completed":
        raise HTTPException(409, "Rider has no eligible simulated stops.")
    if report.order_id:
        if not any(report.order_id in s["order_ids"] for s in stops):
            raise HTTPException(409, "Order is no longer assigned to this rider.")
        if report.category == "failed_delivery" and state.order_states[report.order_id].attempt_count >= 2:
            raise HTTPException(409, "Retry limit reached.")
    if report.category == "road_closure":
        if not any((s["from_loc"], s["entrance_id"]) == (report.from_loc, report.to_loc) for s in stops):
            raise HTTPException(409, "Select an active route segment.")
        if any({c["from_loc"], c["to_loc"]} == {report.from_loc, report.to_loc} for c in state.road_closures):
            raise HTTPException(409, "This segment is already closed.")
    if report.new_start_ist:
        settings = state.settings
        start = max(ist_to_seconds(report.new_start_ist), state.sim_time_s, settings.shift_start_s)
        end = ist_to_seconds(report.new_end_ist)
        service = (settings.entry_service_min + settings.per_parcel_service_min) * 60
        if end > settings.shift_end_s or start + service > end:
            raise HTTPException(422, "Choose a future window within the shift that allows time for service.")
    return [report.order_id] if report.order_id else [oid for s in stops for oid in s["order_ids"]]


def submit(state: SimulationState, report: Report):
    for item in state.incidents.values():
        if item["_report"]["idempotency_key"] == report.idempotency_key:
            if item["_report"] != report.model_dump():
                raise HTTPException(409, "This submission key was used for a different report.")
            return public(item, state)
    if state.pending_proposal:
        raise HTTPException(409, "Finish the pending proposal first.")
    if len(state.incidents) >= 64:
        raise HTTPException(429, "Incident limit reached for this simulation.")
    affected = validate(state, report)
    if report.category == "failed_delivery" and state.order_states[report.order_id].attempt_count:
        # A second attempt is only eligible after the scheduled retry begins.
        if state.sim_time_s < (state.order_states[report.order_id].retry_not_before_s or 0):
            raise HTTPException(409, "The retry is not due yet.")
    attempt = state.order_states[report.order_id].attempt_count if report.order_id else None
    for item in state.incidents.values():
        if item["status"] in ("dismissed", "expired"):
            continue
        if item["category"] == report.category and item["rider_id"] == report.rider_id and (
            item["order_id"], item["from_loc"], item["to_loc"], item["_attempt"]
        ) == (report.order_id, report.from_loc, report.to_loc, attempt):
            if item["status"] in ("reported", "acknowledged", "proposal_pending") or report.category == "failed_delivery":
                raise HTTPException(409, "This issue has already been reported.")
    priority = "critical" if report.category == "vehicle_breakdown" else "high"
    if report.category == "customer_unavailable" and not report.new_start_ist:
        priority = "medium"
    incident = Incident(**report.model_dump(exclude={"idempotency_key"}), incident_id="INC_" + uuid4().hex[:12],
                        priority=priority, status="reported", created_at=now(), affected=affected, history=[])
    item = incident.model_dump()
    item.update(_report=report.model_dump(), _attempt=attempt)
    record(item, "Simulated rider reported issue")
    state.incidents[incident.incident_id] = item
    return public(item, state)


def act(state: SimulationState, incident_id: str, action: str, decision: Decision, recover):
    item = find(state, incident_id)
    if action != "propose-recovery" and decision.model_fields_set:
        raise HTTPException(422, "Unexpected decision fields.")
    if item["status"] not in ("reported", "acknowledged"):
        raise HTTPException(409, "This incident has already been processed.")
    if action == "acknowledge":
        if item["status"] != "reported":
            raise HTTPException(409, "Already acknowledged.")
        item["status"] = "acknowledged"
        record(item, "Dispatcher acknowledged")
    elif action == "dismiss":
        item["status"] = "dismissed"
        record(item, "Dispatcher dismissed without recovery")
    else:
        if state.pending_proposal:
            raise HTTPException(409, "Decide the existing proposal first.")
        report = Report.model_validate(item["_report"])
        if report.category == "customer_unavailable":
            if not decision.confirmed:
                raise HTTPException(409, "Verify the proposed availability before calculating recovery.")
            if decision.new_start_ist or decision.new_end_ist:
                if not decision.new_start_ist or not decision.new_end_ist:
                    raise HTTPException(422, "Both window times are required.")
                report = report.model_copy(update={"new_start_ist": decision.new_start_ist,
                                                   "new_end_ist": decision.new_end_ist})
            if not report.new_start_ist:
                raise HTTPException(422, "Enter a verified window first.")
            item.update(new_start_ist=report.new_start_ist, new_end_ist=report.new_end_ist)
            record(item, f"Dispatcher verified {report.new_start_ist}–{report.new_end_ist} local time")
        elif decision.model_fields_set:
            raise HTTPException(422, "Availability applies only to customer incidents.")
        item["affected"] = validate(state, report)
        if report.order_id and state.order_states[report.order_id].attempt_count != item["_attempt"]:
            raise HTTPException(409, "The delivery attempt changed. Report the current attempt.")
        record(item, "Dispatcher requested recovery")
        params = report.model_dump(include={"order_id", "from_loc", "to_loc", "failure_reason",
                                            "new_start_ist", "new_end_ist"}, exclude_none=True)
        if report.category == "vehicle_breakdown":
            params["rider_id"] = report.rider_id
        if report.category == "customer_unavailable":
            params["customer_action"] = "dispatcher_verified"
        event = "rider_breakdown" if report.category == "vehicle_breakdown" else report.category
        before = {oid: (s["rider_id"], s["eta"]) for s in current_stops(state) for oid in s["order_ids"]}
        proposal = recover(state, event, params)
        plan = proposal["proposed_plan_serialized"]
        after = {oid: (route["rider_id"], seconds_to_ist(stop["service_start_s"]))
                 for route in plan["routes"] for stop in route["stops"] for oid in stop["order_ids"]}
        unassigned = {row["order_id"] for row in plan["unassigned"]}
        for oid in unassigned:
            after.pop(oid, None)
        proposal["incident_changes"] = [
            {"order_id": oid, "before": before[oid], "after": after.get(oid)}
            for oid in sorted(before) if before[oid] != after.get(oid) or oid in item["affected"]
        ]
        proposal["incident_affected"] = item["affected"]
        item = state.incidents[incident_id]
        item.update(status="proposal_pending", proposal_id=proposal["proposal_id"])
        record(item, "Proposal generated · " + proposal["proposal_id"])
    return public(item, state)


def finish(state, proposal_id, accepted):
    for item in state.incidents.values():
        if item["proposal_id"] != proposal_id or item["status"] != "proposal_pending":
            continue
        item["status"] = "recovery_accepted" if accepted else "recovery_rejected"
        record(item, "Recovery accepted" if accepted else "Recovery rejected")
        exceptions = scoped_exceptions(state, item)
        item["exceptions"] = exceptions
        if exceptions:
            item["priority"] = "critical"
            record(item, "Recovery still required · " + ", ".join(sorted(exceptions)))
