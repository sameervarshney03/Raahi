from dataclasses import replace

import pytest

from raahi.live.disruptions import accept_pending_proposal, reject_pending_proposal, restore_previous_plan, trigger_disruption
from raahi.live.models import advance_clock_wall, init_simulation_state, serialize_sim_state, deserialize_sim_state, require_clock_advance_allowed
from raahi.live.demo_mode import execute_demo_step
from raahi.live.movement import settle_and_evaluate_simulation
from raahi.models import Order, PlanResult, RiderRoute, RouteStop, ScenarioSettings, TravelMatrix
from raahi.risk import RiskModelBundle


def _recovery_fixture():
    settings = ScenarioSettings(num_riders=2)
    start = settings.shift_start_s
    coords = {settings.depot_id: (settings.depot_lat, settings.depot_lon), "E1": (12.92, 77.64)}
    matrix = TravelMatrix(list(coords), coords, [[0, 1000], [1000, 0]], [[0, 180], [180, 0]],
                          "fixture", "driving", "metres/seconds", "2026-01-01")
    completed = Order("P0", "2026-01-01", "E1", 12.92, 77.64, 1000,
                      start, start + 500, "prepaid", "home", 1, 0, 0, "morning")
    tight = replace(completed, order_id="P1", window_end_s=start + 850)
    flexible = replace(completed, order_id="P2", window_end_s=start + 3600)
    first = RouteStop(1, "V0", "E1", ("P0",), completed.lat, completed.lon,
                      start + 180, 0, start + 180, start + 480, 1000, 180, 2000, 1000,
                      start, start + 200, start + 500, 0)
    ongoing = replace(first, sequence=2, visit_id="V1", order_ids=("P1",),
                      arrival_s=start + 480, service_start_s=start + 480, service_end_s=start + 780,
                      travel_from_prev_m=0, travel_from_prev_s=0, load_after_g=1000,
                      latest_start_s=start + 550, effective_window_end_s=start + 850)
    future = replace(ongoing, sequence=3, visit_id="V2", order_ids=("P2",),
                     arrival_s=start + 780, service_start_s=start + 780, service_end_s=start + 1080,
                     load_after_g=0, latest_start_s=start + 3300, effective_window_end_s=start + 3600)
    route = RiderRoute("R1", [first, ongoing, future], start, start + 1260, 1000, 180,
                       2000, 360, 0, 900, 1260, 3000, True)
    idle = RiderRoute("R2", [], start, start, 0, 0, 0, 0, 0, 0, 0, 0, True)
    plan = PlanResult("D", "Fixture", [route, idle], [], [], True, True, "", 0)
    state = init_simulation_state("fixture", [completed, tight, flexible], plan, settings, matrix)
    state.sim_time_s = start + 600
    settle_and_evaluate_simulation(state)
    rb = RiskModelBundle(False, "fixture", None, 0.0, settings.review_threshold)

    return state, rb, start


def test_partial_breakdown_recovery_keeps_unrescued_custody_and_replans_it():
    state, rb, start = _recovery_fixture()
    settings = state.settings
    tight = next(o for o in state.orders if o.order_id == "P1")

    # Breakdown during a scheduled stop: the in-progress parcel is not delivered
    # and is just as eligible for rescue as future stops.
    proposal = trigger_disruption(state, rb, "rider_breakdown", {"rider_id": "R1"})["proposal"]
    assert proposal["scenario_b"]["unassigned_orders"] == 2
    assert proposal["scenario_c"]["unassigned_orders"] == 1
    assert proposal["handover_orders"] == ["P2"]
    assert proposal["service_recovery"]["rescued_orders"] == 1

    view = accept_pending_proposal(state, proposal["proposal_id"])["simulation"]
    assert state.order_states["P0"].completed_at_s == start + 480
    assert state.order_states["P0"].status == "delivered"
    assert state.order_states["P1"].status == "pending"
    assert state.order_states["P1"].assigned_rider == "R1"
    assert state.order_states["P1"].assigned_visit_id is None
    assert state.order_states["P1"].transferred_from_rider is None
    assert state.order_states["P1"].onboard_physical
    assert state.order_states["P2"].assigned_rider == "R2"
    assert state.order_states["P2"].transferred_from_rider == "R1"
    assert view["stranded_order_ids"] == ["P1"]
    assert view["metrics"]["pending_parcels"] == 2
    assert view["metrics"]["unassigned_orders"] == 0
    assert view["metrics"]["stranded_retry_exposure_rs"] == settings.retry_cost_rs
    r1 = next(r for r in view["riders"] if r["rider_id"] == "R1")
    assert r1["pending_orders"] == ["P1"]
    assert r1["remaining_capacity_g"] == settings.rider_capacity_g - tight.weight_g
    assert not any("P1" in stop.order_ids for route in state.active_plan.routes for stop in route.stops)

    # Even when the old route has disappeared and the promised time has passed,
    # subsequent replanning must account for the parcel instead of dropping it.
    state = deserialize_sim_state(serialize_sim_state(state))
    state.sim_time_s = start + 900
    later = trigger_disruption(state, rb, "traffic_congestion",
                               {"area": "HSR", "multiplier": 1.2, "duration_min": 30})["proposal"]
    assert later["scenario_b"]["unassigned_orders"] == 1
    assert later["scenario_c"]["unassigned_orders"] == 1
    assert later["handover_orders"] == []
    assert any(u["order_id"] == "P1" for u in later["proposed_plan_serialized"]["unassigned"])
    view = accept_pending_proposal(state, later["proposal_id"])["simulation"]
    assert view["stranded_order_ids"] == ["P1"]
    assert view["metrics"]["delayed_deliveries"] >= 1
    assert view["metrics"]["stranded_retry_exposure_rs"] == settings.retry_cost_rs
    assert state.order_states["P1"].assigned_rider == "R1"
    assert state.order_states["P1"].transferred_from_rider is None
    assert state.order_states["P0"].completed_at_s == start + 480


def test_restore_cannot_undo_handover_or_erase_costs():
    state, rb, start = _recovery_fixture()
    proposal = trigger_disruption(state, rb, "rider_breakdown", {"rider_id": "R1"})["proposal"]
    accept_pending_proposal(state, proposal["proposal_id"])
    state = deserialize_sim_state(serialize_sim_state(state))
    before = serialize_sim_state(state)
    assert state.order_states["P2"].assigned_rider == "R2"
    assert state.rider_states["R2"].transfer_cost_rs > 0

    with pytest.raises(ValueError, match="handover"):
        restore_previous_plan(state)

    assert serialize_sim_state(state) == before
    view = settle_and_evaluate_simulation(state)
    assert view["stranded_order_ids"] == ["P1"]
    assert state.order_states["P2"].assigned_rider == "R2"
    assert state.order_states["P0"].completed_at_s == start + 480
    assert not view["can_restore_previous"]
    assert "handover" in view["restore_block_reason"]


@pytest.mark.parametrize("advance", [False, True])
def test_restore_route_only_change_before_execution_or_block_after_advance(advance):
    state, rb, start = _recovery_fixture()
    # Only R1 is available, and this event changes no route ownership.
    state.rider_states["R2"].available = False
    old_plan = serialize_sim_state(state)["active_plan"]
    proposal = trigger_disruption(state, rb, "traffic_congestion",
                                  {"area": "all", "multiplier": 1.1, "duration_min": 30})["proposal"]
    accepted = accept_pending_proposal(state, proposal["proposal_id"])["simulation"]
    assert not proposal["handover_orders"]
    assert accepted["can_restore_previous"]
    if advance:
        state.sim_time_s += 1
        before = serialize_sim_state(state)
        with pytest.raises(ValueError, match="clock"):
            restore_previous_plan(state)
        assert serialize_sim_state(state) == before
        view = settle_and_evaluate_simulation(state)
        assert not view["can_restore_previous"]
        assert "clock" in view["restore_block_reason"]
    else:
        result = restore_previous_plan(state)
        assert result["status"] == "restored"
        assert serialize_sim_state(state)["active_plan"] == old_plan
        assert not result["simulation"]["can_restore_previous"]
        assert result["simulation"]["restore_block_reason"] is None
    assert state.order_states["P0"].completed_at_s == start + 480


@pytest.mark.parametrize("decision", ["accept", "reject"])
def test_pending_proposal_holds_running_clock_and_resumes_without_time_jump(decision):
    state, rb, _ = _recovery_fixture()
    state.status = "running"
    proposal = trigger_disruption(state, rb, "rider_breakdown", {"rider_id": "R1"})["proposal"]
    proposed_at = state.sim_time_s
    assert proposal["created_at_s"] == proposed_at
    with pytest.raises(ValueError, match="clock is held"):
        require_clock_advance_allowed(state)
    for step in (6, 12):
        with pytest.raises(ValueError, match="clock is held"):
            execute_demo_step(None, state, rb, step)
    state.last_tick_mono = 100.0
    for wall_time in (104.0, 109.5, 120.0):
        assert advance_clock_wall(state, now_mono=wall_time) == 0
        assert state.sim_time_s == proposed_at
    state = deserialize_sim_state(serialize_sim_state(state))
    assert advance_clock_wall(state, now_mono=state.last_tick_mono + 4) == 0
    if decision == "accept":
        accept_pending_proposal(state, proposal["proposal_id"])
    else:
        reject_pending_proposal(state, proposal["proposal_id"])
    assert state.pending_proposal is None
    require_clock_advance_allowed(state)
    assert state.status == "running"
    assert advance_clock_wall(state, now_mono=state.last_tick_mono + 1) == state.speed
    assert state.sim_time_s == proposed_at + state.speed


@pytest.mark.parametrize("legacy", [False, True])
def test_stale_or_unverifiable_proposal_cannot_change_routes_or_custody(legacy):
    state, rb, _ = _recovery_fixture()
    proposal = trigger_disruption(state, rb, "rider_breakdown", {"rider_id": "R1"})["proposal"]
    if legacy:
        proposal.pop("created_at_s", None)
    else:
        state.sim_time_s += 1
    before = serialize_sim_state(state)
    with pytest.raises(ValueError, match="stale|timestamp"):
        accept_pending_proposal(state, proposal["proposal_id"])
    assert serialize_sim_state(state) == before
    assert state.order_states["P2"].assigned_rider == "R1"
    assert state.pending_proposal is not None
    assert reject_pending_proposal(state, proposal["proposal_id"])["status"] == "rejected"


def test_invalid_disruption_does_not_consume_idempotency_key():
    state, rb, _ = _recovery_fixture()
    before = serialize_sim_state(state)
    with pytest.raises(ValueError, match="not found"):
        trigger_disruption(state, rb, "rider_breakdown", {"rider_id": "missing"}, idempotency_key="retry-me")
    assert serialize_sim_state(state) == before
    result = trigger_disruption(state, rb, "rider_breakdown", {"rider_id": "R1"}, idempotency_key="retry-me")
    assert result["accepted"] and not result["deduplicated"]
    assert not state.rider_states["R1"].available
    assert state.processed_event_keys == ["retry-me"]


def test_optimizer_error_leaves_existing_proposal_and_disruption_state_unchanged(monkeypatch):
    from raahi.live import disruptions

    state, rb, _ = _recovery_fixture()
    trigger_disruption(state, rb, "traffic_congestion", {"area": "all", "multiplier": 1.2}, idempotency_key="existing")
    before = serialize_sim_state(state)
    original = disruptions.evaluate_disruption_and_propose

    def fail(*args, **kwargs):
        raise RuntimeError("Optimizer unavailable")

    with monkeypatch.context() as patch:
        patch.setattr(disruptions, "evaluate_disruption_and_propose", fail)
        with pytest.raises(RuntimeError, match="Optimizer unavailable"):
            trigger_disruption(state, rb, "rider_breakdown", {"rider_id": "R1"}, idempotency_key="new-event")
    assert serialize_sim_state(state) == before
    assert disruptions.evaluate_disruption_and_propose is original
    result = trigger_disruption(state, rb, "rider_breakdown", {"rider_id": "R1"}, idempotency_key="new-event")
    assert result["accepted"] and not result["deduplicated"]
    assert state.disruption_count == 2
    assert not state.rider_states["R1"].available


def test_duplicate_disruption_returns_complete_current_view_without_reapplying():
    state, rb, _ = _recovery_fixture()
    params = {"area": "all", "multiplier": 1.2}
    result = trigger_disruption(state, rb, "traffic_congestion", params, idempotency_key="traffic-1")
    state = deserialize_sim_state(serialize_sim_state(state))
    before = serialize_sim_state(state)
    duplicate = trigger_disruption(state, rb, "traffic_congestion", params, idempotency_key="traffic-1")
    assert duplicate["accepted"] and duplicate["deduplicated"]
    assert duplicate["simulation"]["pending_proposal"]["proposal_id"] == result["proposal"]["proposal_id"]
    assert "explanation" in duplicate
    assert serialize_sim_state(state) == before
    reject_pending_proposal(state, result["proposal"]["proposal_id"])
    duplicate = trigger_disruption(state, rb, "traffic_congestion", params, idempotency_key="traffic-1")
    assert duplicate["deduplicated"] and duplicate["proposal"] is None
    assert duplicate["simulation"]["pending_proposal"] is None
    assert state.disruption_count == 1
    assert len(state.traffic_multipliers) == 1


@pytest.mark.parametrize("accept", [False, True])
def test_failed_delivery_requires_real_retry_visit(accept):
    state, rb, start = _recovery_fixture()
    state.sim_time_s = start + 850  # P2 is being serviced; P1's delivery is finished.
    settle_and_evaluate_simulation(state)
    old_end = start + 1080
    proposal = trigger_disruption(state, rb, "failed_delivery", {"order_id": "P2"})["proposal"]
    assert state.order_states["P2"].status == "failed"
    assert state.order_states["P2"].attempt_count == 1
    assert state.order_states["P2"].eta_s is None
    if accept:
        accept_pending_proposal(state, proposal["proposal_id"])
        retry = state.order_states["P2"]
        assert retry.status == "pending"
        assert retry.eta_s >= start + 850 + 900
        state = deserialize_sim_state(serialize_sim_state(state))
        state.sim_time_s = old_end
        settle_and_evaluate_simulation(state)
        assert state.order_states["P2"].status == "pending"
        assert state.order_states["P2"].attempt_count == 1
        retry_stop = next(st for r in state.active_plan.routes for st in r.stops
                          if "P2" in st.order_ids and st.service_start_s >= start + 1750)
        state.sim_time_s = retry_stop.service_end_s
        settle_and_evaluate_simulation(state)
        assert state.order_states["P2"].status == "delivered"
        assert state.order_states["P2"].attempt_count == 2
    else:
        reject_pending_proposal(state, proposal["proposal_id"])
        state.sim_time_s = old_end
        settle_and_evaluate_simulation(state)
        assert state.order_states["P2"].status == "failed"
        assert state.order_states["P2"].attempt_count == 1
        with pytest.raises(ValueError):
            trigger_disruption(state, rb, "failed_delivery", {"order_id": "P2"})
    assert state.incurred_retry_rs == state.settings.retry_cost_rs


def test_retry_not_offered_when_window_too_short():
    state, rb, start = _recovery_fixture()
    proposal = trigger_disruption(state, rb, "failed_delivery", {"order_id": "P1"})["proposal"]
    assert not proposal["retry_order_ids"]
    accept_pending_proposal(state, proposal["proposal_id"])
    state.sim_time_s = start + 780
    settle_and_evaluate_simulation(state)
    assert state.order_states["P1"].status == "failed"
    assert state.order_states["P1"].attempt_count == 1


def test_second_failed_attempt_cannot_be_rescheduled_or_delivered():
    state, rb, start = _recovery_fixture()
    state.sim_time_s = start + 850
    proposal = trigger_disruption(state, rb, "failed_delivery", {"order_id": "P2"})["proposal"]
    accept_pending_proposal(state, proposal["proposal_id"])
    with pytest.raises(ValueError, match="retry"):
        restore_previous_plan(state)
    retry = state.order_states["P2"]
    state.sim_time_s = retry.eta_s
    proposal = trigger_disruption(state, rb, "failed_delivery", {"order_id": "P2"})["proposal"]
    assert not proposal["retry_order_ids"]
    accept_pending_proposal(state, proposal["proposal_id"])
    state.sim_time_s = start + 3600
    settle_and_evaluate_simulation(state)
    assert state.order_states["P2"].status == "failed"
    assert state.order_states["P2"].attempt_count == 2
    assert state.incurred_retry_rs == 2 * state.settings.retry_cost_rs


@pytest.mark.parametrize("accept", [False, True])
def test_customer_reschedule_can_move_outside_original_window(accept):
    state, rb, start = _recovery_fixture()
    # P1 is currently being serviced; the requested slot is after the original window.
    proposal = trigger_disruption(state, rb, "customer_unavailable", {
        "order_id": "P1", "new_start_ist": "09:30", "new_end_ist": "10:00"
    })["proposal"]
    order = next(o for o in state.orders if o.order_id == "P1")
    assert order.effective_start_s == start + 1800
    assert order.effective_end_s == start + 3600
    assert state.order_states["P1"].eta_s is None
    if accept:
        accept_pending_proposal(state, proposal["proposal_id"])
        assert state.order_states["P1"].eta_s >= start + 1800
        with pytest.raises(ValueError, match="availability"):
            restore_previous_plan(state)
    else:
        reject_pending_proposal(state, proposal["proposal_id"])
    state = deserialize_sim_state(serialize_sim_state(state))
    state.sim_time_s = start + 780
    settle_and_evaluate_simulation(state)
    assert state.order_states["P1"].status == "pending"
    assert state.order_states["P1"].attempt_count == 0
    if not accept:
        later = trigger_disruption(state, rb, "traffic_congestion", {"area": "all", "multiplier": 1.2})["proposal"]
        accept_pending_proposal(state, later["proposal_id"])
    assert state.order_states["P1"].eta_s >= start + 1800
    stop = next(st for r in state.active_plan.routes for st in r.stops if "P1" in st.order_ids and st.service_start_s >= start + 1800)
    state.sim_time_s = stop.service_end_s
    settle_and_evaluate_simulation(state)
    assert state.order_states["P1"].status == "delivered"
    assert state.order_states["P1"].attempt_count == 1


def test_customer_reschedule_rejects_window_outside_shift_atomically():
    state, rb, _ = _recovery_fixture()
    before = serialize_sim_state(state)
    with pytest.raises(ValueError, match="shift"):
        trigger_disruption(state, rb, "customer_unavailable", {"order_id": "P1", "new_start_ist": "18:30", "new_end_ist": "19:30"})
    assert serialize_sim_state(state) == before


def test_rescheduled_parcel_does_not_block_sibling_at_shared_stop():
    state, rb, start = _recovery_fixture()
    route = state.active_plan.routes[0]
    group = replace(route.stops[1], order_ids=("P1", "P2"), visit_weight_g=2000, load_after_g=0)
    route.stops = [route.stops[0], group]
    state.order_states["P2"].assigned_visit_id = group.visit_id
    state.order_states["P2"].eta_s = group.service_start_s
    proposal = trigger_disruption(state, rb, "customer_unavailable", {
        "order_id": "P1", "new_start_ist": "09:30", "new_end_ist": "10:00"
    })["proposal"]
    reject_pending_proposal(state, proposal["proposal_id"])
    state.sim_time_s = group.service_end_s
    view = settle_and_evaluate_simulation(state)
    assert state.order_states["P1"].status == "pending"
    assert state.order_states["P2"].status == "delivered"
    assert state.order_states["P2"].completed_at_s == group.service_end_s
    assert state.order_states["P1"].onboard_physical
    assert next(r for r in view["riders"] if r["rider_id"] == "R1")["remaining_capacity_g"] == state.settings.rider_capacity_g - 1000


def _urgent_params(**overrides):
    params = {"order_id": "URG_TEST", "entrance_id": "E_URG_TEST", "lat": 12.92, "lon": 77.64,
              "weight_g": 1000, "window_start_ist": "09:30", "window_end_ist": "10:30"}
    params.update(overrides)
    return params


@pytest.mark.parametrize("decision", ["reject", "accept_infeasible"])
def test_urgent_parcel_remains_at_hub_and_is_reconsidered(decision):
    state, rb, start = _recovery_fixture()
    state.rider_states["R2"].available = False  # R1 is already out; no available hub rider.
    proposal = trigger_disruption(state, rb, "urgent_order", _urgent_params())["proposal"]
    ost = state.order_states["URG_TEST"]
    assert ost.status == "unassigned" and not ost.onboard_physical
    assert ost.assigned_rider is None and ost.eta_s is None
    assert proposal["scenario_b"]["unassigned_orders"] >= 1
    assert any(u["order_id"] == "URG_TEST" for u in proposal["proposed_plan_serialized"]["unassigned"])
    if decision == "reject":
        reject_pending_proposal(state, proposal["proposal_id"])
    else:
        accept_pending_proposal(state, proposal["proposal_id"])
    state = deserialize_sim_state(serialize_sim_state(state))
    assert state.order_states["URG_TEST"].status == "unassigned"
    assert not state.order_states["URG_TEST"].onboard_physical
    # A later disruption finds the waiting parcel when a hub rider becomes available.
    state.rider_states["R2"].available = True
    proposal = trigger_disruption(state, rb, "traffic_congestion", {"area": "all", "multiplier": 1.1})["proposal"]
    assert any("URG_TEST" in st["order_ids"] for r in proposal["proposed_plan_serialized"]["routes"]
               if r["rider_id"] == "R2" for st in r["stops"])
    accept_pending_proposal(state, proposal["proposal_id"])
    ost = state.order_states["URG_TEST"]
    assert ost.status == "pending" and ost.assigned_rider == "R2" and ost.onboard_physical
    assert sum(o.order_id == "URG_TEST" for o in state.orders) == 1
    with pytest.raises(ValueError, match="hub"):
        restore_previous_plan(state)


@pytest.mark.parametrize("overrides", [{"lat": 99}, {"lon": float("nan")}, {"entrance_id": "E1", "lat": 13.0}, {"window_start_ist": "18:10", "window_end_ist": "19:00"}])
def test_invalid_urgent_order_is_rejected_atomically(overrides):
    state, rb, _ = _recovery_fixture()
    before = serialize_sim_state(state)
    with pytest.raises(ValueError):
        trigger_disruption(state, rb, "urgent_order", _urgent_params(**overrides), idempotency_key="urgent-bad")
    assert serialize_sim_state(state) == before


def test_waiting_urgent_order_can_be_cancelled_without_phantom_load():
    state, rb, _ = _recovery_fixture()
    proposal = trigger_disruption(state, rb, "urgent_order", _urgent_params())["proposal"]
    view = reject_pending_proposal(state, proposal["proposal_id"])["simulation"]
    assert view["hub_waiting_order_ids"] == ["URG_TEST"]
    result = trigger_disruption(state, rb, "order_cancellation", {"order_id": "URG_TEST"})
    assert result["simulation"]["hub_waiting_order_ids"] == []
    assert state.order_states["URG_TEST"].status == "cancelled"
    assert not state.order_states["URG_TEST"].onboard_physical
    assert not any("URG_TEST" in r.carried_cancelled_order_ids for r in state.rider_states.values())
    assert not any("URG_TEST" in st["order_ids"] for r in result["proposal"]["proposed_plan_serialized"]["routes"] for st in r["stops"])


def test_waiting_urgent_order_can_be_loaded_after_rider_returns():
    state, rb, start = _recovery_fixture()
    state.rider_states["R2"].available = False
    proposal = trigger_disruption(state, rb, "urgent_order", _urgent_params())["proposal"]
    reject_pending_proposal(state, proposal["proposal_id"])
    state.sim_time_s = start + 1260
    state.status = "running"
    view = settle_and_evaluate_simulation(state)
    assert view["status"] == "running" and view["hub_waiting_order_ids"] == ["URG_TEST"]
    proposal = trigger_disruption(state, rb, "traffic_congestion", {"area": "all", "multiplier": 1.1})["proposal"]
    accept_pending_proposal(state, proposal["proposal_id"])
    assert state.order_states["URG_TEST"].assigned_rider == "R1"
    assert state.order_states["URG_TEST"].status == "pending"
 

def _capture_replanning_matrix(monkeypatch):
    import raahi.live.replanning as replanning

    matrices = []
    original = replanning._extend_matrix_with_virtual_nodes

    def capture(*args, **kwargs):
        matrix = original(*args, **kwargs)
        matrices.append(matrix)
        return matrix

    monkeypatch.setattr(replanning, "_extend_matrix_with_virtual_nodes", capture)
    return matrices


def test_virtual_rider_inherits_directional_road_closure(monkeypatch):
    from raahi.travel import UNREACHABLE_SENTINEL

    state, rb, _ = _recovery_fixture()
    matrices = _capture_replanning_matrix(monkeypatch)
    hub = state.settings.depot_id
    trigger_disruption(state, rb, "road_closure",
                       {"from_loc": "E1", "to_loc": hub, "bidirectional": False})
    matrix = matrices[-1]
    assert matrix.dur("CUR_R1", hub) == UNREACHABLE_SENTINEL
    assert matrix.dist("CUR_R1", hub) == UNREACHABLE_SENTINEL
    assert matrix.dur(hub, "CUR_R1") == state.effective_matrix.dur(hub, "E1")
    assert matrix.dur("CUR_R1", "CUR_R2") == UNREACHABLE_SENTINEL
    assert matrix.dur("CUR_R2", "CUR_R1") == state.effective_matrix.dur(hub, "E1")


def test_traffic_applies_to_midroute_virtual_edges(monkeypatch):
    state, rb, start = _recovery_fixture()
    state.sim_time_s = start + 90
    settle_and_evaluate_simulation(state)
    matrices = _capture_replanning_matrix(monkeypatch)
    hub = state.settings.depot_id
    from raahi.live.replanning import _extend_matrix_with_virtual_nodes

    before = serialize_sim_state(state)
    with pytest.raises(ValueError, match="Traffic area"):
        trigger_disruption(state, rb, "traffic_congestion",
                           {"area": "no-matching-area", "multiplier": 2})
    assert serialize_sim_state(state) == before
    trigger_disruption(state, rb, "traffic_congestion", {"area": "all", "multiplier": 2})
    matrix = matrices[-1]
    normal = _extend_matrix_with_virtual_nodes(
        state.base_matrix, [("CUR_R1", *matrix.coords["CUR_R1"])], state.settings,
        traffic_multipliers=[],
    ).dur("CUR_R1", hub)
    assert normal > 0
    assert matrix.dur("CUR_R1", hub) == 2 * normal
    assert matrix.dur(hub, "CUR_R1") == 2 * normal
    assert matrix.dur(hub, "CUR_R2") == 0
    assert matrix.dur(hub, "E1") == state.effective_matrix.dur(hub, "E1")


@pytest.mark.parametrize("params", [
    {"from_loc": "missing", "to_loc": "E1"},
    {"from_loc": "E1", "to_loc": "missing"},
    {"from_loc": "E1", "to_loc": "E1"},
    {"from_loc": "E1", "to_loc": "HUB_HSR", "bidirectional": "false"},
])
def test_invalid_explicit_closure_rejected_atomically(params):
    state, rb, start = _recovery_fixture()
    state.sim_time_s = start + 90
    settle_and_evaluate_simulation(state)
    before = serialize_sim_state(state)
    with pytest.raises(ValueError):
        trigger_disruption(state, rb, "road_closure", params)
    assert serialize_sim_state(state) == before


def test_nonfinite_traffic_multiplier_rejected_atomically():
    state, rb, _ = _recovery_fixture()
    before = serialize_sim_state(state)
    with pytest.raises(ValueError, match="Traffic multiplier"):
        trigger_disruption(state, rb, "traffic_congestion",
                           {"area": "no-matching-area", "multiplier": float("nan")})
    assert serialize_sim_state(state) == before


def test_colocated_virtual_node_does_not_double_apply_traffic(monkeypatch):
    state, rb, _ = _recovery_fixture()
    matrices = _capture_replanning_matrix(monkeypatch)
    hub = state.settings.depot_id
    trigger_disruption(state, rb, "traffic_congestion", {"area": "HSR", "multiplier": 2})
    matrix = matrices[-1]
    assert matrix.dur("CUR_R1", hub) == state.effective_matrix.dur("E1", hub) == 360
    assert matrix.dur("CUR_R1", "CUR_R2") == 360
    assert matrix.dist("CUR_R1", hub) == state.base_matrix.dist("E1", hub)


def test_returned_rider_can_use_full_capacity_for_new_order():
    state, rb, start = _recovery_fixture()
    state.settings = replace(state.settings, rider_capacity_g=3000)
    state.rider_states["R2"].available = False
    state.sim_time_s = start + 1260
    settle_and_evaluate_simulation(state)
    proposal = trigger_disruption(state, rb, "urgent_order", _urgent_params(weight_g=3000))["proposal"]
    assert not any(u["order_id"] == "URG_TEST" for u in proposal["proposed_plan_serialized"]["unassigned"])
    view = accept_pending_proposal(state, proposal["proposal_id"])["simulation"]
    assert state.order_states["URG_TEST"].assigned_rider == "R1"
    assert next(r for r in view["riders"] if r["rider_id"] == "R1")["remaining_capacity_g"] == 0


def test_retry_does_not_count_failed_parcel_or_history_twice():
    state, rb, start = _recovery_fixture()
    state.settings = replace(state.settings, rider_capacity_g=3000)
    state.sim_time_s = start + 850
    settle_and_evaluate_simulation(state)
    proposal = trigger_disruption(state, rb, "failed_delivery", {"order_id": "P2"})["proposal"]
    assert proposal["retry_order_ids"] == ["P2"]
    route = next(r for r in proposal["proposed_plan_serialized"]["routes"] if r["rider_id"] == "R1")
    assert route["peak_load_g"] == 1000
    accept_pending_proposal(state, proposal["proposal_id"])
    assert state.order_states["P2"].status == "pending"


def test_omitted_pending_parcel_keeps_physical_custody_and_can_replan():
    state, rb, start = _recovery_fixture()
    state.rider_states["R2"].available = False
    state.orders = [replace(o, window_end_s=start + 800) if o.order_id == "P2" else o for o in state.orders]
    proposal = trigger_disruption(state, rb, "traffic_congestion", {"area": "all", "multiplier": 2})["proposal"]
    assert any(u["order_id"] == "P2" for u in proposal["proposed_plan_serialized"]["unassigned"])
    view = accept_pending_proposal(state, proposal["proposal_id"])["simulation"]
    ost = state.order_states["P2"]
    assert ost.status == "pending" and ost.assigned_rider == "R1" and ost.onboard_physical
    assert ost.assigned_visit_id is None and ost.eta_s is None
    r1 = next(r for r in view["riders"] if r["rider_id"] == "R1")
    assert r1["remaining_capacity_g"] == state.settings.rider_capacity_g - 2000
    state = deserialize_sim_state(serialize_sim_state(state))
    state.orders = [replace(o, window_end_s=start + 3600) if o.order_id == "P2" else o for o in state.orders]
    next_proposal = trigger_disruption(state, rb, "traffic_congestion", {"area": "all", "multiplier": 1.1})["proposal"]
    assert any("P2" in st["order_ids"] for r in next_proposal["proposed_plan_serialized"]["routes"] for st in r["stops"])


def test_failed_parcel_without_visit_still_reserves_capacity():
    state, rb, start = _recovery_fixture()
    state.settings = replace(state.settings, rider_capacity_g=3000)
    route = state.active_plan.routes[0]
    route.stops = route.stops[:2]
    ost = state.order_states["P2"]
    ost.status = "failed"
    ost.assigned_visit_id = None
    ost.eta_s = None
    view = settle_and_evaluate_simulation(state)
    r1 = next(r for r in view["riders"] if r["rider_id"] == "R1")
    assert r1["remaining_capacity_g"] == 1000


def test_cancelled_parcel_counts_once_until_depot_return():
    state, rb, start = _recovery_fixture()
    state.settings = replace(state.settings, rider_capacity_g=3000)
    state.rider_states["R2"].available = False
    proposal = trigger_disruption(state, rb, "order_cancellation", {"order_id": "P1"})["proposal"]
    route = next(r for r in proposal["proposed_plan_serialized"]["routes"] if r["rider_id"] == "R1")
    assert route["peak_load_g"] == 2000
    assert route["is_feasible"]
    view = accept_pending_proposal(state, proposal["proposal_id"])["simulation"]
    assert state.order_states["P1"].onboard_physical
    assert next(r for r in view["riders"] if r["rider_id"] == "R1")["remaining_capacity_g"] == 1000
    state.sim_time_s = state.active_plan.routes[0].return_arrival_s
    view = settle_and_evaluate_simulation(state)
    assert not state.order_states["P1"].onboard_physical
    assert next(r for r in view["riders"] if r["rider_id"] == "R1")["remaining_capacity_g"] == 3000


def test_failed_ballast_prevents_overloading_recovery_rider():
    from raahi.live.models import LiveOrderState

    state, rb, _ = _recovery_fixture()
    state.settings = replace(state.settings, rider_capacity_g=3000)
    # R2 has a failed parcel with no route visit, physically still in the bag.
    extra = replace(state.orders[0], order_id="FAILED_BALLAST", weight_g=2500)
    state.orders.append(extra)
    state.order_states[extra.order_id] = LiveOrderState(extra.order_id, status="failed", assigned_rider="R2")
    proposal = trigger_disruption(state, rb, "rider_breakdown", {"rider_id": "R1"})["proposal"]
    assert not proposal["handover_orders"]
    accept_pending_proposal(state, proposal["proposal_id"])
    assert state.rider_states["R2"].remaining_capacity_g == 500
    assert state.order_states["P2"].assigned_rider == "R1"


def test_accept_rejects_overcapacity_even_if_serialized_peak_is_false():
    state, rb, _ = _recovery_fixture()
    proposal = trigger_disruption(state, rb, "urgent_order", _urgent_params())["proposal"]
    # Simulate an outdated proposal calculated under a higher capacity.
    state.settings = replace(state.settings, rider_capacity_g=500)
    before = serialize_sim_state(state)
    with pytest.raises(ValueError, match="capacity"):
        accept_pending_proposal(state, proposal["proposal_id"])
    assert serialize_sim_state(state) == before


def test_scenario_a_is_frozen_before_failure_cost():
    state, rb, start = _recovery_fixture()
    state.sim_time_s = start + 850
    before = settle_and_evaluate_simulation(state)["metrics"]["projected_operating_cost_rs"]
    proposal = trigger_disruption(state, rb, "failed_delivery", {"order_id": "P2"})["proposal"]
    assert proposal["scenario_a"]["total_cost_rs"] == before
    assert proposal["scenario_b"]["expected_retry_rs"] >= state.settings.retry_cost_rs
    assert proposal["scenario_a"]["expected_retry_rs"] == 0


def test_unresolved_active_parcel_cost_in_live_and_both_scenarios():
    state, rb, start = _recovery_fixture()
    state.rider_states["R2"].available = False
    state.orders = [replace(o, window_end_s=start + 800) if o.order_id == "P2" else o for o in state.orders]
    prop = trigger_disruption(state, rb, "traffic_congestion", {"area": "all", "multiplier": 2})["proposal"]
    view = accept_pending_proposal(state, prop["proposal_id"])["simulation"]
    assert view["metrics"]["projected_operating_cost_rs"] == pytest.approx(prop["scenario_c"]["total_cost_rs"])
    later = trigger_disruption(state, rb, "traffic_congestion", {"area": "all", "multiplier": 1.1})["proposal"]
    assert later["scenario_b"]["unassigned_orders"] == 1
    assert later["scenario_c"]["unassigned_orders"] == 1
    assert later["scenario_b"]["unresolved_penalty_rs"] == state.settings.retry_cost_rs


def test_recovery_recalculation_updates_retry_breakdown_and_explanation():
    from raahi.live.replanning import recalculate_proposal_service_recovery

    state, rb, _ = _recovery_fixture()
    prop = trigger_disruption(state, rb, "rider_breakdown", {"rider_id": "R1"})["proposal"]
    updated = recalculate_proposal_service_recovery(prop, 200)
    for key in ("scenario_b", "scenario_c"):
        original, scenario = prop[key], updated[key]
        assert scenario["expected_retry_rs"] == pytest.approx(
            original["expected_retry_rs"] - original["projected_retry_rs"] + scenario["projected_retry_rs"])
        assert scenario["total_cost_rs"] == pytest.approx(scenario["immediate_cost_rs"] + scenario["projected_retry_rs"])
        assert scenario["cost_per_order_rs"] == pytest.approx(round(scenario["total_cost_rs"] / max(1, scenario["assigned_orders"]), 2))
    assert updated["explanation"]["net_expected_benefit_rs"] == updated["cost_analysis"]["estimated_loss_avoided_rs"]
    assert updated["explanation"]["expected_retry_cost_avoided_rs"] == pytest.approx(
        updated["scenario_b"]["expected_retry_rs"] - updated["scenario_c"]["expected_retry_rs"])
    assert updated["explanation"]["additional_operating_cost_rs"] == pytest.approx(
        updated["scenario_c"]["immediate_cost_rs"] - updated["scenario_a"]["immediate_cost_rs"])
    assert prop["service_recovery"]["unresolved_future_cost_rs"] == state.settings.retry_cost_rs


@pytest.mark.parametrize("cost", [-1, float("nan"), float("inf")])
def test_recovery_recalculation_rejects_invalid_cost(cost):
    from raahi.live.replanning import recalculate_proposal_service_recovery

    state, rb, _ = _recovery_fixture()
    prop = trigger_disruption(state, rb, "rider_breakdown", {"rider_id": "R1"})["proposal"]
    with pytest.raises(ValueError, match="cost"):
        recalculate_proposal_service_recovery(prop, cost)


def test_returned_rider_does_not_pay_again_for_return_leg_or_idle_time():
    state, rb, start = _recovery_fixture()
    state.sim_time_s = start + 3600
    settle_and_evaluate_simulation(state)
    prop = trigger_disruption(state, rb, "traffic_congestion", {"area": "all", "multiplier": 2})["proposal"]
    for key in ("scenario_b", "scenario_c"):
        assert prop[key]["distance_km"] == prop["scenario_a"]["distance_km"]
        assert prop[key]["rider_min"] == prop["scenario_a"]["rider_min"]
        assert prop[key]["total_cost_rs"] == prop["scenario_a"]["total_cost_rs"]


def test_recovery_reprice_uses_same_assumption_for_prior_unresolved_parcels():
    from raahi.live.replanning import recalculate_proposal_service_recovery

    state, rb, _ = _recovery_fixture()
    first = trigger_disruption(state, rb, "rider_breakdown", {"rider_id": "R1"})["proposal"]
    accept_pending_proposal(state, first["proposal_id"])
    prop = trigger_disruption(state, rb, "traffic_congestion", {"area": "all", "multiplier": 1.1})["proposal"]
    assert prop["scenario_a"]["unassigned_orders"] == 1
    updated = recalculate_proposal_service_recovery(prop, 200)
    assert updated["scenario_a"]["unresolved_penalty_rs"] == 200
    assert updated["scenario_a"]["total_cost_rs"] == pytest.approx(prop["scenario_a"]["total_cost_rs"] + 140)
    assert updated["cost_analysis"]["disruption_impact_rs"] == pytest.approx(
        updated["scenario_b"]["total_cost_rs"] - updated["scenario_a"]["total_cost_rs"])


def test_repriced_explanation_survives_proposal_decision():
    from raahi.live.replanning import recalculate_proposal_service_recovery

    state, rb, _ = _recovery_fixture()
    prop = trigger_disruption(state, rb, "rider_breakdown", {"rider_id": "R1"})["proposal"]
    state.pending_proposal = recalculate_proposal_service_recovery(prop, 200)
    expected = state.pending_proposal["explanation"]
    view = reject_pending_proposal(state, prop["proposal_id"])["simulation"]
    assert view["timeline"][0]["details"]["explanation"] == expected


def test_snapshot_sequence_is_monotonic_even_at_same_clock_and_after_reset(monkeypatch):
    from raahi.live.models import SimulationSnapshotSequencer

    monkeypatch.setattr("raahi.live.models.time.time_ns", lambda: 1800000000000000000)
    seq = SimulationSnapshotSequencer()
    state, rb, _ = _recovery_fixture()
    first = seq.capture(settle_and_evaluate_simulation(state))
    prop = trigger_disruption(state, rb, "traffic_congestion", {"area": "all", "multiplier": 1.2})["proposal"]
    second = seq.capture(settle_and_evaluate_simulation(state))
    accept_pending_proposal(state, prop["proposal_id"])
    third = seq.capture(settle_and_evaluate_simulation(state))
    reset, _, _ = _recovery_fixture()
    fourth = seq.capture(settle_and_evaluate_simulation(reset))
    assert first["sim_time_s"] == second["sim_time_s"] == third["sim_time_s"]
    assert first["pending_proposal"] is None
    assert second["pending_proposal"]["proposal_id"] == prop["proposal_id"]
    assert third["pending_proposal"] is None
    assert fourth["sim_id"] != first["sim_id"]
    assert [int(v["snapshot_revision"]) for v in (first, second, third, fourth)] == list(range(1800000000000000000, 1800000000000000004))


def test_snapshot_does_not_share_mutable_state_and_reports_order_statuses():
    from raahi.live.models import SimulationSnapshotSequencer

    state, rb, _ = _recovery_fixture()
    seq = SimulationSnapshotSequencer()
    prior = seq.capture(settle_and_evaluate_simulation(state))
    assert prior["order_statuses"]["P1"] == "pending"
    assert prior["disruption_count"] == 0
    trigger_disruption(state, rb, "order_cancellation", {"order_id": "P1"})
    current = seq.capture(settle_and_evaluate_simulation(state))
    assert prior["order_statuses"]["P1"] == "pending"
    assert current["order_statuses"]["P1"] == "cancelled"
    assert current["disruption_count"] == 1
    assert len(current["timeline"]) > len(prior["timeline"])
    state.timeline.clear()
    assert current["timeline"]


def test_overlapping_traffic_uses_max_and_expires_independently(monkeypatch):
    state, rb, start = _recovery_fixture()
    state.sim_time_s = start + 90
    settle_and_evaluate_simulation(state)
    matrices = _capture_replanning_matrix(monkeypatch)
    hub = state.settings.depot_id
    first = trigger_disruption(state, rb, "traffic_congestion",
                               {"area": "all", "multiplier": 1.5, "duration_min": 20})
    reject_pending_proposal(state, first["proposal"]["proposal_id"])
    normal = matrices[-1].dur("CUR_R1", hub)
    second = trigger_disruption(state, rb, "traffic_congestion",
                                {"area": "HSR", "multiplier": 3, "duration_min": 5})
    assert state.effective_matrix.dur(hub, "E1") == 540
    assert state.base_matrix.dur(hub, "E1") == 180
    assert abs(matrices[-1].dur("CUR_R1", hub) - 2 * normal) <= 1
    assert second["simulation"]["active_disruptions"]["traffic_multipliers"][0]["source"] == "dispatcher_simulation"
    reject_pending_proposal(state, second["proposal"]["proposal_id"])
    state.sim_time_s += 300
    settle_and_evaluate_simulation(state)
    assert state.effective_matrix.dur(hub, "E1") == 270
    assert len(state.traffic_multipliers) == 1
    state.sim_time_s += 900
    settle_and_evaluate_simulation(state)
    assert state.effective_matrix.dur(hub, "E1") == 180
    assert not state.traffic_multipliers
