"""12-step interactive Hackathon Demo Mode controller using deterministic Seed-42 Bengaluru scenario."""

from __future__ import annotations

from typing import Any

from raahi.live.disruptions import accept_pending_proposal, trigger_disruption
from raahi.live.models import SimulationState, append_timeline_event, require_clock_advance_allowed
from raahi.live.movement import settle_and_evaluate_simulation
from raahi.models import seconds_to_ist
from raahi.risk import RiskModelBundle

DEMO_STEPS = [
    {"step": 1, "id": "load_batch", "title": "1. Load Synthetic Bengaluru Batch", "description": "Load Seed-42 Bengaluru 60-parcel hub batch (4 riders, 15 kg capacity)."},
    {"step": 2, "id": "show_baseline", "title": "2. Inspect Baseline Dispatch (S1 & Plan A)", "description": "View baseline unoptimised dispatch distance, rider minutes, and failure exposure."},
    {"step": 3, "id": "optimise_routes", "title": "3. Optimise Delivery Routes (Plan D)", "description": "Run PyVRP grouped consolidation + parcel-level risk-aware slot scheduling."},
    {"step": 4, "id": "show_consolidation", "title": "4. Inspect Gate Consolidation", "description": "Inspect grouped deliveries and gate entry time savings in the current plan."},
    {"step": 5, "id": "inspect_risk", "title": "5. Inspect High-Risk Delivery (A149)", "description": "Review high-risk COD/afternoon order risk score and slot alternatives."},
    {"step": 6, "id": "start_sim", "title": "6. Start Live Delivery Simulation (60x)", "description": "Launch backend simulation clock and advance riders onto Bengaluru corridors."},
    {"step": 7, "id": "customer_unavailable", "title": "7. Trigger Customer Unavailability", "description": "Customer shifts availability window; evaluate Scenario A/B/C and slot risk."},
    {"step": 8, "id": "rider_breakdown", "title": "8. Trigger Rider Breakdown", "description": "Select an available rider with pending parcels and simulate a breakdown."},
    {"step": 9, "id": "preview_replan", "title": "9. Preview Dynamically Optimised Routes", "description": "Compare Scenario A (before), B (unoptimised fallback), and C (physical handover rescue)."},
    {"step": 10, "id": "accept_plan", "title": "10. Accept Revised Plan", "description": "Commit rolling-horizon rescue routes while keeping completed deliveries frozen."},
    {"step": 11, "id": "impact_summary", "title": "11. Inspect Updated ETAs & Financial Impact", "description": "Verify loss avoided, residual cost, handover surcharge, and updated rider ETAs."},
    {"step": 12, "id": "final_summary", "title": "12. Complete Shift & Final Operational Summary", "description": "Fast-forward shift to completion and review final reconciled operational metrics."},
]


def get_demo_mode_status(state: SimulationState) -> dict[str, Any]:
    return {
        "current_step": state.demo_mode_step,
        "total_steps": len(DEMO_STEPS),
        "scenario_selection_note": (
            "Selected deterministic Bengaluru HSR Hub Seed-42 scenario: 60 valid orders, 100% baseline feasibility across 4 riders, "
            "19 shared-entrance gates (e.g., V_E17 saving 6 min), and contrasting morning/afternoon COD failure risk."
        ),
        "steps": DEMO_STEPS,
    }


def execute_demo_step(
    svc: Any,
    sim_state: SimulationState,
    rb: RiskModelBundle,
    step_num: int,
) -> dict[str, Any]:
    """Execute one manual step (1..12) of the reproducible Hackathon Demo Mode."""
    note = ""
    if step_num in (6, 12):
        require_clock_advance_allowed(sim_state)
    if step_num == 1:
        svc.load_demo_batch(fixture="demo60", seed=42, batch_id="DEMO_SEED42")
        sim_state = svc.reset_simulation(batch_id="DEMO_SEED42")
        note = "Loaded deterministic Bengaluru Seed-42 batch (60 parcels, 4 riders)."
    elif step_num in (2, 3, 4, 5):
        note = DEMO_STEPS[step_num - 1]["description"]
        if step_num == 4:
            plan = sim_state.active_plan
            note = (
                f"{len(plan.assigned_order_ids)} assigned parcels across "
                f"{sum(len(route.stops) for route in plan.routes)} delivery stops; "
                f"{plan.total_entry_saved_s // 60} min of gate entry time saved."
            )
        append_timeline_event(
            sim_state,
            event_type="demo_step",
            title=DEMO_STEPS[step_num - 1]["title"],
            summary=note,
        )
    elif step_num == 6:
        sim_state.status = "running"
        sim_state.speed = 60
        # Advance to 10:30 IST so riders are actively en route with completed/pending stops
        sim_state.sim_time_s = max(sim_state.sim_time_s, 10 * 3600 + 30 * 60)
        append_timeline_event(
            sim_state,
            event_type="simulation_started",
            title="Live Simulation Started (60x)",
            summary=f"Simulation clock running at 60x speed; active dispatch time {seconds_to_ist(sim_state.sim_time_s)} IST.",
        )
        note = f"Started simulation at 60x and advanced to {seconds_to_ist(sim_state.sim_time_s)} IST."
    elif step_num == 7:
        # Pick an active pending order with later window
        target_o = next(
            (
                o
                for o in sim_state.orders
                if sim_state.order_states.get(o.order_id)
                and sim_state.order_states[o.order_id].status == "pending"
                and o.window_end_s >= 16 * 3600 + 1800
            ),
            None,
        )
        if target_o is None:
            raise ValueError("No eligible pending order remains for unavailability demo step.")
        res = trigger_disruption(
            sim_state,
            rb,
            event_type="customer_unavailable",
            params={
                "order_id": target_o.order_id,
                "new_start_ist": "16:30",
                "new_end_ist": seconds_to_ist(min(18 * 3600, max(17 * 3600 + 1800, target_o.window_end_s))),
            },
        )
        if sim_state.pending_proposal:
            accept_pending_proposal(sim_state, sim_state.pending_proposal["proposal_id"])
        note = res["message"]
    elif step_num == 8:
        # Select the first available rider with pending parcels.
        cand_rid = next(
            (
                r.rider_id
                for r in sim_state.active_plan.routes
                if sim_state.rider_states[r.rider_id].available
                and any(
                    sim_state.order_states[oid].status == "pending"
                    for st in r.stops
                    for oid in st.order_ids
                )
            ),
            None,
        )
        if not cand_rid:
            raise ValueError("No active rider with pending parcels found for breakdown.")
        res = trigger_disruption(
            sim_state,
            rb,
            event_type="rider_breakdown",
            params={"rider_id": cand_rid},
        )
        note = res["message"]
    elif step_num == 9:
        if not sim_state.pending_proposal:
            raise ValueError("Run Step 8 (Rider Breakdown) first to preview dynamic route rescue proposal.")
        note = (
            f"Proposal {sim_state.pending_proposal['proposal_id']} ready: "
            f"Loss avoided ₹{sim_state.pending_proposal['cost_analysis']['estimated_loss_avoided_rs']:.2f}."
        )
    elif step_num == 10:
        if not sim_state.pending_proposal:
            raise ValueError("No pending proposal to accept.")
        res = accept_pending_proposal(sim_state, sim_state.pending_proposal["proposal_id"])
        note = f"Accepted rescue plan {res['proposal_id']} cleanly."
    elif step_num == 11:
        note = "Inspecting updated ETAs, handover transfer costs, and Scenario A/B/C decision explanation."
        append_timeline_event(
            sim_state,
            event_type="demo_step",
            title=DEMO_STEPS[10]["title"],
            summary=note,
        )
    elif step_num == 12:
        sim_state.sim_time_s = sim_state.settings.shift_end_s
        sim_state.status = "completed"
        note = "Completed full shift horizon; final operational summary locked."
    else:
        raise ValueError(f"Invalid demo step {step_num}; must be 1..12.")

    sim_state.demo_mode_step = step_num
    sim_view = settle_and_evaluate_simulation(sim_state)
    return {
        "step_executed": step_num,
        "note": note,
        "demo_mode": get_demo_mode_status(sim_state),
        "simulation": sim_view,
    }
