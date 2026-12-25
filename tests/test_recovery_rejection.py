"""Regression coverage for a rejected breakdown recovery proposal."""

import pytest

from raahi.costs import compute_labour_cost_rs
from raahi.live.disruptions import reject_pending_proposal, trigger_disruption
from raahi.live.models import init_simulation_state, serialize_sim_state, deserialize_sim_state
from raahi.live.movement import settle_and_evaluate_simulation
from raahi.models import Order, PlanResult, RiderRoute, RouteStop, ScenarioSettings, TravelMatrix
from raahi.risk import RiskModelBundle


@pytest.mark.parametrize("payment_model", ["active_route", "fixed_shift"])
def test_rejected_breakdown_reports_stranded_parcels_and_cost(payment_model):
    settings = ScenarioSettings(num_riders=1, payment_model=payment_model)
    start = settings.shift_start_s
    coords = {settings.depot_id: (settings.depot_lat, settings.depot_lon), "E1": (12.92, 77.64)}
    matrix = TravelMatrix(list(coords), coords, [[0, 1000], [1000, 0]], [[0, 180], [180, 0]],
                          "fixture", "driving", "metres/seconds", "2026-01-01")
    order = Order("P1", "2026-01-01", "E1", 12.92, 77.64, 1000,
                  start, start + 1200, "prepaid", "home", 1, 0, 0, "morning")
    stop = RouteStop(1, "V1", "E1", ("P1",), order.lat, order.lon,
                     start + 180, 0, start + 180, start + 480, 1000, 180, 0, 1000,
                     start, start + 900, start + 1200, 0)
    route = RiderRoute("R1", [stop], start, start + 660, 1000, 180,
                       2000, 360, 0, 300, 660, 1000, True)
    plan = PlanResult("D", "Fixture", [route], [], [], True, True, "", 0)
    state = init_simulation_state("fixture", [order], plan, settings, matrix)
    normal = settle_and_evaluate_simulation(state)
    assert normal["metrics"]["stranded_orders"] == 0
    assert normal["stranded_order_ids"] == []

    rb = RiskModelBundle(False, "fixture", None, 0.0, settings.review_threshold)
    event = trigger_disruption(state, rb, "rider_breakdown", {"rider_id": "R1"})
    assert event["simulation"]["metrics"]["stranded_orders"] == 1
    view = reject_pending_proposal(state, event["proposal"]["proposal_id"])["simulation"]
    assert not state.rider_states["R1"].available
    assert state.active_plan.routes[0].stops[0].order_ids == ("P1",)
    assert state.order_states["P1"].assigned_rider == "R1"
    assert state.order_states["P1"].onboard_physical
    assert state.order_states["P1"].status == "pending"
    assert state.order_states["P1"].eta_s is None
    assert view["pending_proposal"] is None
    assert view["metrics"]["pending_parcels"] == 1
    assert view["metrics"]["unassigned_orders"] == 0
    assert view["metrics"]["stranded_orders"] == 1
    assert view["metrics"]["delayed_deliveries"] == 0
    assert view["stranded_order_ids"] == ["P1"]
    assert view["stop_markers"][0]["eta_ist"] == "—"
    assert view["metrics"]["stranded_retry_exposure_rs"] == settings.retry_cost_rs
    assert view["metrics"]["projected_operating_cost_rs"] == pytest.approx(
        compute_labour_cost_rs(0, settings) + settings.retry_cost_rs
    )
    assert view["metrics"]["incurred_retry_rs"] == 0
    assert view["timeline"][0]["details"]["stranded_orders"] == ["P1"]

    # Advancing beyond the promise and round-tripping persistence must not
    # deliver, lose custody of, or repeatedly charge the stranded parcel.
    state = deserialize_sim_state(serialize_sim_state(state))
    state.sim_time_s = start + 1300
    for _ in range(2):
        view = settle_and_evaluate_simulation(state)
        assert view["metrics"]["completed_deliveries"] == 0
        assert view["metrics"]["delayed_deliveries"] == 1
        assert view["metrics"]["stranded_orders"] == 1
        assert view["metrics"]["stranded_retry_exposure_rs"] == settings.retry_cost_rs
        assert state.order_states["P1"].assigned_rider == "R1"
