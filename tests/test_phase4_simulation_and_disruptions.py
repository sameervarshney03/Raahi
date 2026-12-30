"""Regression & API tests for Phase 4: simulation engine, movement interpolation, disruptions, rolling replan, customer isolation, and OSRM caching distinction."""

from __future__ import annotations

import concurrent.futures
import copy
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from backend.main import create_app
from backend.services.engine import RaahiService
from raahi.fixtures import three_parcel_fixture_orders
from raahi.live.disruptions import (
    accept_pending_proposal,
    reject_pending_proposal,
    restore_previous_plan,
    trigger_disruption,
)
from raahi.live.movement import settle_and_evaluate_simulation
from raahi.models import ScenarioSettings
from raahi.travel import build_travel_matrix, classify_routing_mode, clear_matrix_cache, get_route_geometry


def test_step1_osrm_live_vs_cached_distinction(monkeypatch, tmp_path: Path) -> None:
    clear_matrix_cache()
    orders = three_parcel_fixture_orders()
    settings = ScenarioSettings(routing_provider="osrm", osrm_base_url="http://mock-osrm.phase4", osrm_profile="driving")

    class _Resp:
        def __init__(self, payload: dict):
            self._payload = payload

        def raise_for_status(self) -> None:
            return None

        def json(self) -> dict:
            return self._payload

    calls = {"table": 0, "route": 0}

    class _Client:
        def __init__(self, *args, **kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def get(self, url: str, params=None):
            if "/table/v1/" in url:
                calls["table"] += 1
                return _Resp({"code": "Ok", "distances": [[0.0, 1510.0], [1690.0, 0.0]], "durations": [[0.0, 270.0], [310.0, 0.0]]})
            calls["route"] += 1
            return _Resp(
                {
                    "code": "Ok",
                    "routes": [
                        {
                            "geometry": {
                                "type": "LineString",
                                "coordinates": [[77.6389, 12.9116], [77.6405, 12.9118], [77.6428, 12.9120], [77.6446, 12.9121]],
                            }
                        }
                    ],
                }
            )

    monkeypatch.setattr(httpx, "Client", _Client)
    mat_live = build_travel_matrix(orders, settings, generated_date="2026-12-15", cache_dir=tmp_path)
    assert not mat_live.cache_hit
    assert classify_routing_mode("osrm", mat_live.is_estimated, mat_live.fallback_used, mat_live.cache_hit) == "osrm_live"

    mat_cached = build_travel_matrix(orders, settings, generated_date="2026-12-15", cache_dir=tmp_path)
    assert mat_cached.cache_hit
    assert classify_routing_mode("osrm", mat_cached.is_estimated, mat_cached.fallback_used, mat_cached.cache_hit) == "osrm_cached"
    assert calls["table"] == 1

    wps = [(12.9116, 77.6389), (12.9121, 77.6446)]
    g1 = get_route_geometry(wps, settings, cache_dir=tmp_path)
    g2 = get_route_geometry(wps, settings, cache_dir=tmp_path)
    assert g1["geometry_source"] == "osrm_road" and not g1["cache_hit"]
    assert g2["geometry_source"] == "osrm_road" and g2["cache_hit"]
    assert calls["route"] == 1
    assert len(g1["coordinates"]) == 4


def test_simulation_lifecycle_clock_interpolation_and_persistence(tmp_path: Path) -> None:
    db_file = tmp_path / "sim.sqlite3"
    svc = RaahiService(db_path=db_file)
    s0 = svc.get_simulation_snapshot()
    sim_id = s0["sim_id"]
    assert s0["status"] == "idle"

    s1 = svc.control_simulation("start")
    assert s1["status"] == "running"
    s2 = svc.control_simulation("set_speed", speed=60)
    assert s2["speed"] == 60
    s_next = svc.control_simulation("next_event")
    assert s_next["sim_time_s"] > s0["sim_time_s"]

    # Advance into mid-route to verify smooth movement without teleporting and stopping during service
    svc.control_simulation("tick", tick_seconds=600)
    s_mid = svc.control_simulation("pause")
    assert s_mid["status"] == "paused"
    t_mid = s_mid["sim_time_s"]

    # Verify browser reload / fresh service instance restores exact sim_id and time
    svc2 = RaahiService(db_path=db_file)
    restored = svc2.get_simulation_snapshot()
    assert restored["sim_id"] == sim_id
    assert restored["status"] == "paused"
    assert restored["sim_time_s"] == t_mid

    # Check stop freeze during servicing interval
    sim_obj = svc2.get_or_init_simulation()
    first_r = next(r for r in sim_obj.active_plan.routes if r.stops)
    st0 = first_r.stops[0]
    sim_obj.sim_time_s = st0.service_start_s + 30
    snap_svc = settle_and_evaluate_simulation(sim_obj)
    r_tel = next(r for r in snap_svc["riders"] if r["rider_id"] == first_r.rider_id)
    assert abs(r_tel["lat"] - st0.lat) < 1e-5 and abs(r_tel["lon"] - st0.lon) < 1e-5
    assert r_tel["status"] in ("servicing", "waiting")

    # Reset restores start time cleanly
    s_reset = svc2.control_simulation("reset")
    assert s_reset["status"] == "idle"
    assert s_reset["metrics"]["completed_deliveries"] == 0


def test_completed_order_immutability_capacity_handover_and_reconciliation(tmp_path: Path) -> None:
    svc = RaahiService(db_path=tmp_path / "disrupt.sqlite3")
    # Advance to 10:45 IST so early stops on R2 are completed while R2 still carries pending stops
    state = svc.get_or_init_simulation()
    state.sim_time_s = 10 * 3600 + 45 * 60
    snap_pre = settle_and_evaluate_simulation(state)
    delivered_before = {oid for oid, ost in state.order_states.items() if ost.status == "delivered"}
    assert len(delivered_before) > 0, "Expected early stops to be completed by 11:30 IST"

    rb, _ = svc.get_risk_bundle(None, state.settings.review_threshold)

    # Duplicate event guard
    dup_key = "EVT_DUP_GUARD_1"
    r_a = trigger_disruption(state, rb, "rider_breakdown", {"rider_id": "R2"}, idempotency_key=dup_key)
    r_b = trigger_disruption(state, rb, "rider_breakdown", {"rider_id": "R2"}, idempotency_key=dup_key)
    assert not r_a["deduplicated"]
    assert r_b["deduplicated"]

    prop = r_a["proposal"]
    ca = prop["cost_analysis"]
    # Exact Scenario A/B/C equations
    assert abs(ca["disruption_impact_rs"] - round(prop["scenario_b"]["total_cost_rs"] - prop["scenario_a"]["total_cost_rs"], 2)) < 1e-6
    assert abs(ca["estimated_loss_avoided_rs"] - round(prop["scenario_b"]["total_cost_rs"] - prop["scenario_c"]["total_cost_rs"], 2)) < 1e-6
    assert abs(ca["residual_disruption_cost_rs"] - round(prop["scenario_c"]["total_cost_rs"] - prop["scenario_a"]["total_cost_rs"], 2)) < 1e-6
    assert ca["coverage_differs"] and ca["savings_suppressed"]

    # Accept rescue proposal and check capacity + completed immutability + physical handover surcharge
    acc = accept_pending_proposal(state, prop["proposal_id"])
    assert acc["status"] == "accepted"
    for oid in delivered_before:
        assert state.order_states[oid].status == "delivered"
    for r in state.active_plan.routes:
        assert r.peak_load_g <= state.settings.rider_capacity_g
    if prop["handover_orders"]:
        assert sum(rs.transfer_cost_rs for rs in state.rider_states.values()) > 0

    # An accepted physical handover must not be undone by restoring a route.
    if prop["handover_orders"]:
        with pytest.raises(ValueError, match="handover"):
            restore_previous_plan(state)
    else:
        restored = restore_previous_plan(state)
        assert restored["status"] == "restored"
    for oid in delivered_before:
        assert state.order_states[oid].status == "delivered"


def test_all_other_disruptions_infeasible_and_cancelled_ballast(tmp_path: Path) -> None:
    svc = RaahiService(db_path=tmp_path / "all_disrupt.sqlite3")
    state = svc.get_or_init_simulation()
    rb, _ = svc.get_risk_bundle(None, state.settings.review_threshold)

    # 1. Traffic congestion + road closure
    t_res = trigger_disruption(state, rb, "traffic_congestion", {"area": "HSR", "multiplier": 1.8, "duration_min": 30})
    assert t_res["proposal"]["scenario_b"]["rider_min"] >= t_res["proposal"]["scenario_a"]["rider_min"]
    reject_pending_proposal(state)

    rc_res = trigger_disruption(state, rb, "road_closure", {"from_loc": "HUB_HSR", "to_loc": "E01", "bidirectional": True})
    assert "Simulated" in state.road_closures[0]["mode_note"]
    accept_pending_proposal(state)

    # 2. Customer unavailable
    pend_o = next(o for o in state.orders if state.order_states[o.order_id].status == "pending" and o.window_end_s >= 17 * 3600)
    cu_res = trigger_disruption(state, rb, "customer_unavailable", {"order_id": pend_o.order_id, "new_start_ist": "16:30", "new_end_ist": "18:00"})
    assert cu_res["explanation"]["triggering_event"].startswith("Customer Unavailable")
    accept_pending_proposal(state)

    # 3. Urgent order feasible insertion
    urg_res = trigger_disruption(
        state,
        rb,
        "urgent_order",
        {"order_id": "URG99", "entrance_id": "E_URG99", "lat": 12.914, "lon": 77.640, "weight_g": 900, "window_start_ist": "14:00", "window_end_ist": "17:45"},
    )
    assert urg_res["proposal"]["scenario_b"]["unassigned_orders"] >= 1
    assert urg_res["proposal"]["scenario_c"]["unassigned_orders"] == 0
    accept_pending_proposal(state)

    # 4. Mid-route order cancellation keeps physical ballast on rider until return
    r1_route = next(r for r in state.active_plan.routes if r.rider_id == "R1" and r.stops)
    state.sim_time_s = r1_route.departure_s + 60
    cancel_oid = next(oid for st in r1_route.stops for oid in st.order_ids if state.order_states[oid].status == "pending")
    trigger_disruption(state, rb, "order_cancellation", {"order_id": cancel_oid})
    assert cancel_oid in state.rider_states["R1"].carried_cancelled_order_ids
    accept_pending_proposal(state)

    # 5. Failed delivery attempt history preserved
    fail_oid = next(oid for oid, ost in state.order_states.items() if ost.status == "pending")
    trigger_disruption(state, rb, "failed_delivery", {"order_id": fail_oid, "failure_reason": "Gate locked", "evaluate_same_day_reattempt": False})
    assert state.order_states[fail_oid].attempt_count == 1
    assert state.order_states[fail_oid].failure_reason == "Gate locked"

    # 6. Infeasible urgent order triggers operational exception instead of silent drop
    inf_res = trigger_disruption(
        state,
        rb,
        "urgent_order",
        {"order_id": "URG_IMPOSSIBLE", "entrance_id": "E_FAR", "lat": 13.45, "lon": 78.25, "weight_g": 14900, "window_start_ist": "12:00", "window_end_ist": "13:00"},
    )
    assert inf_res["proposal"]["operational_exception"] is not None
    assert inf_res["proposal"]["scenario_c"]["unassigned_orders"] >= 1


def test_customer_confirmation_has_accurate_replan_label(tmp_path: Path) -> None:
    with TestClient(create_app(db_path=tmp_path / "confirmed.sqlite3")) as client:
        token = client.get("/api/v1/customer/tokens").json()["tokens"][0]["token"]
        res = client.post(f"/api/v1/customer/track/{token}/action", json={"action": "confirm_availability"})
        assert res.status_code == 200
        state = client.get("/api/v1/sim/state").json()
        assert "Customer Availability Confirmed" in str(state["pending_proposal"])
        assert "Customer Unavailable" not in str(state["pending_proposal"])


def test_api_customer_token_isolation_concurrency_and_demo_mode(tmp_path: Path) -> None:
    app = create_app(db_path=tmp_path / "api_p4.sqlite3")
    with TestClient(app) as client:
        # Customer tokens list & strict isolation
        toks_r = client.get("/api/v1/customer/tokens")
        assert toks_r.status_code == 200
        toks = toks_r.json()["tokens"]
        assert len(toks) == 60
        first_tok = toks[0]["token"]
        first_oid = toks[0]["order_id"]

        bad = client.get("/api/v1/customer/track/invalid_token_xyz")
        assert bad.status_code == 404

        cview = client.get(f"/api/v1/customer/track/{first_tok}")
        assert cview.status_code == 200
        cdata = cview.json()
        assert cdata["order_id"] == first_oid
        # Ensure zero cross-customer leakage or full rider route exposure
        dumped = str(cdata)
        other_oid = toks[5]["order_id"]
        assert other_oid not in dumped
        assert "routes" not in cdata

        # Customer actions update backend & dispatcher inbox
        act1 = client.post(
            f"/api/v1/customer/track/{first_tok}/action",
            json={"action": "add_landmark", "landmark": "Near HSR Sector 2 Park Gate"},
        )
        assert act1.status_code == 200
        act2 = client.post(
            f"/api/v1/customer/track/{first_tok}/action",
            json={"action": "authorize_security_desk", "authorized": True},
        )
        assert act2.status_code == 200 and act2.json()["customer_view"]["security_desk_authorized"]

        # Dispatcher simulation sees incoming customer requests
        sim_state = client.get("/api/v1/sim/state").json()
        assert len(sim_state["customer_requests"]) >= 2

        # Concurrent dispatcher control / state requests stay thread-safe
        with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
            futs = [
                pool.submit(client.get, "/api/v1/sim/state"),
                pool.submit(client.post, "/api/v1/sim/control", json={"action": "set_speed", "speed": 10}),
                pool.submit(client.get, "/api/v1/demo-mode/state"),
                pool.submit(client.get, "/api/v1/sim/state"),
            ]
            for f in futs:
                assert f.result().status_code == 200

        # Guided consolidation describes the actual plan rather than fixed demo numbers.
        consolidation = client.get("/api/v1/consolidation?plan=D").json()
        d4 = client.post("/api/v1/demo-mode/step", json={"step": 4})
        assert d4.status_code == 200
        assert f"{consolidation['assigned_parcel_count']} assigned parcels" in d4.json()["note"]
        assert f"{consolidation['resulting_visits']} delivery stops" in d4.json()["note"]
        assert f"{consolidation['total_entry_saved_min']} min" in d4.json()["note"]

        # Hackathon Demo Mode sequence (steps 6 -> 8 -> 9 -> 10)
        d6 = client.post("/api/v1/demo-mode/step", json={"step": 6})
        assert d6.status_code == 200
        d8 = client.post("/api/v1/demo-mode/step", json={"step": 8})
        assert d8.status_code == 200 and d8.json()["simulation"]["pending_proposal"] is not None
        broken = next(r for r in d8.json()["simulation"]["riders"] if not r["available"])
        assert f"Rider {broken['rider_id']} broke down" in d8.json()["note"]
        assert "(R2)" not in d8.json()["demo_mode"]["steps"][7]["title"]
        held_time = d8.json()["simulation"]["sim_time_s"]
        for action in ("tick", "next_event", "resume"):
            blocked = client.post("/api/v1/sim/control", json={"action": action})
            assert blocked.status_code == 400
        assert client.get("/api/v1/sim/state").json()["sim_time_s"] == held_time
        d10 = client.post("/api/v1/demo-mode/step", json={"step": 10})
        assert d10.status_code == 200 and d10.json()["simulation"]["pending_proposal"] is None
        d_rst = client.post("/api/v1/demo-mode/reset")
        assert d_rst.status_code == 200 and d_rst.json()["simulation"]["status"] == "idle"


def test_service_snapshot_revisions_across_controls_reset_and_customer_tracking(tmp_path):
    svc = RaahiService(db_path=tmp_path / "snapshot_revision.sqlite3")
    try:
        first = svc.get_simulation_snapshot()
        started = svc.control_simulation("start")
        paused = svc.control_simulation("pause")
        reset = svc.control_simulation("reset")
        assert first["sim_id"] == started["sim_id"] == paused["sim_id"]
        assert reset["sim_id"] != first["sim_id"]
        assert reset["status"] == "idle"
        revisions = [int(s["snapshot_revision"]) for s in (first, started, paused, reset)]
        assert revisions == sorted(set(revisions))
        token = svc.list_customer_demo_tokens()[0]["token"]
        customer = svc.get_customer_track_view(token)
        assert customer is not None
        assert int(customer["snapshot_revision"]) > revisions[-1]
        assert "order_statuses" not in customer  # Single-order portal must remain isolated.
        new_snapshot = svc.get_simulation_snapshot()
        assert int(new_snapshot["snapshot_revision"]) > int(customer["snapshot_revision"])
    finally:
        svc.close()
