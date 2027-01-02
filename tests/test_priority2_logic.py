"""Pure incident regressions, without starting the server or solving routes."""
from dataclasses import replace

from backend.schemas.incidents import Report
from backend.services.incidents import submit, act, finish, public
from backend.schemas.incidents import Decision
from raahi.live.models import (current_stops, init_simulation_state, deserialize_sim_state,
                               serialize_sim_state, planning_manifest_read_only)
from raahi.models import Order, PlanResult, RiderRoute, RouteStop, ScenarioSettings, TravelMatrix


def fixture():
    settings = ScenarioSettings(num_riders=1)
    start = settings.shift_start_s + 600
    coords = {settings.depot_id: (settings.depot_lat, settings.depot_lon), "E1": (12.92, 77.64)}
    matrix = TravelMatrix(list(coords), coords, [[0, 1000], [1000, 0]], [[0, 180], [180, 0]],
                          "fixture", "driving", "metres/seconds", "2026-01-01")
    order = Order("P1", "2026-01-01", "E1", 12.92, 77.64, 1000,
                  start, start + 1200, "prepaid", "home", 1, 0, 0, "morning")
    other = replace(order, order_id="P2")
    stop = RouteStop(1, "V1", "E1", ("P1",), order.lat, order.lon,
                     start + 180, 0, start + 180, start + 480, 1000, 180, 0, 1000,
                     start, start + 900, start + 1200, 0)
    route = RiderRoute("R1", [stop], start, start + 660, 1000, 180, 2000, 360, 0, 300, 660, 1000, True)
    plan = PlanResult("D", "Fixture", [route], [], [], True, True, "", 0)
    return init_simulation_state("fixture", [order, other], plan, settings, matrix)


def report(state, key="key-12345"):
    return Report(batch_id=state.batch_id, simulation_id=state.sim_id, rider_id="R1",
                  category="vehicle_breakdown", idempotency_key=key)


def test_actual_incoming_anchor_is_preserved_but_not_reportable_as_a_road():
    state = fixture()
    stop = state.active_plan.routes[0].stops[0]
    assert current_stops(state)[0]["from_loc"] == state.settings.depot_id
    state.disruption_count = 1
    state.active_plan.routes[0].stops[0] = replace(stop, incoming_from_loc="CUR_R1")
    state = deserialize_sim_state(serialize_sim_state(state))
    row = current_stops(state)[0]
    assert row["incoming_from_loc"] == "CUR_R1"
    assert row["from_loc"] is None
    state.active_plan.routes[0].stops[0] = replace(stop, incoming_from_loc=None)
    assert current_stops(state)[0]["from_loc"] is None


def test_manifest_writable_at_initial_delayed_departure_but_not_in_execution():
    state = fixture()
    assert state.sim_time_s > state.settings.shift_start_s
    assert not planning_manifest_read_only(state)
    submit(state, report(state))
    assert planning_manifest_read_only(state)
    state = fixture()
    state.status = "running"
    assert planning_manifest_read_only(state)
    state = fixture()
    state.sim_time_s += 1
    assert planning_manifest_read_only(state)


def test_dismissed_report_can_be_resubmitted_with_a_new_key():
    state = fixture()
    first = submit(state, report(state))
    act(state, first.incident_id, "dismiss", Decision(), None)
    assert submit(state, report(state)).status == "dismissed"
    second = submit(state, report(state, "key-67890"))
    assert second.incident_id != first.incident_id
    assert second.status == "reported"


def test_current_exceptions_scoped_to_incident_and_clear_without_erasing_history():
    state = fixture()
    incident = submit(state, report(state))
    item = state.incidents[incident.incident_id]
    item.update(status="proposal_pending", proposal_id="proposal")
    # P2 is independently unassigned from the beginning, not part of the report.
    state.rider_states["R1"].available = False
    finish(state, "proposal", False)
    decision = public(item, state)
    assert decision.exceptions == ["P1"]
    assert decision.current_exceptions == ["P1"]
    state.order_states["P1"].status = "delivered"
    later = public(item, state)
    assert later.exceptions == ["P1"]
    assert later.current_exceptions == []
    assert decision.history == later.history
