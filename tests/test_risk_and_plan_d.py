"""Tests for chronological risk modeling, leakage prevention, Plan D trade-offs, and fallback."""

from __future__ import annotations

import json
from dataclasses import replace

import pandas as pd

from raahi.fixtures import generate_demo_orders, generate_historical_attempts
from raahi.models import Order, ScenarioSettings, ist_to_seconds
from raahi.planning import run_all_plans, run_plan_c, run_plan_d
from raahi.replay import verify_plan_coverage
from raahi.risk import build_feature_dataframe, train_risk_model
from raahi.travel import build_travel_matrix, load_local_matrix_json


def test_risk_model_chronological_splits_and_brier_beats_baseline() -> None:
    hist = generate_historical_attempts(seed=42)
    rb = train_risk_model(hist, review_threshold=0.40)

    assert rb.available
    train_ev = rb.split_evaluations["train"]
    val_ev = rb.split_evaluations["val"]
    test_ev = rb.split_evaluations["test"]

    assert train_ev.sample_size > 0 and val_ev.sample_size > 0 and test_ev.sample_size > 0
    # Verify strict chronological ordering: train end < val start <= val end < test start
    train_end = train_ev.date_range.split(" to ")[1]
    val_start, val_end = val_ev.date_range.split(" to ")
    test_start = test_ev.date_range.split(" to ")[0]
    assert train_end < val_start <= val_end < test_start

    # Cancelled & unknown rows (~4.2% of 9000) excluded from total samples
    assert (train_ev.sample_size + val_ev.sample_size + test_ev.sample_size) < len(hist)

    # Model Brier score strictly improves over training-prevalence constant baseline
    assert val_ev.brier_score is not None and val_ev.baseline_brier_score is not None
    assert val_ev.brier_score < val_ev.baseline_brier_score
    assert test_ev.brier_score is not None and test_ev.baseline_brier_score is not None
    assert test_ev.brier_score < test_ev.baseline_brier_score


def test_risk_no_outcome_leakage_unknown_categories_and_eta_sensitivity() -> None:
    hist = generate_historical_attempts(seed=42)
    rb = train_risk_model(hist, review_threshold=0.40)
    assert rb.available

    # Feature frame ignores outcome/future columns even if present
    sample_row = pd.DataFrame(
        [
            {
                "proposed_slot": "morning",
                "weekday": "HolidaySpecial",  # Unseen category
                "address_type": "home",
                "payment": "COD",
                "preferred_slot": "evening",
                "prior_attempts": 0,  # Cold-start customer
                "prior_failures": 0,
                "address_complete": 1,
                "failed_first_attempt": 1,
                "outcome_status": "completed",
                "true_prob": 0.99,
            }
        ]
    )
    X1 = build_feature_dataframe(sample_row, rb.train_prior_rate)
    X2 = build_feature_dataframe(
        sample_row.assign(failed_first_attempt=0, true_prob=0.01), rb.train_prior_rate
    )
    assert X1.equals(X2)
    assert "failed_first_attempt" not in X1.columns
    assert "true_prob" not in X1.columns
    assert X1["cold_start"].iloc[0] == 1.0

    # Unseen category scores cleanly in [0, 1]
    assert rb.pipeline is not None
    p = float(rb.pipeline.predict_proba(X1)[:, 1][0])
    assert 0.0 <= p <= 1.0

    # Changing ETA slot changes predicted risk for a home evening-preferring COD parcel
    order = Order(
        order_id="T1", date="2026-12-15", entrance_id="E1", lat=12.91, lon=77.64,
        weight_g=500, window_start_s=ist_to_seconds("09:00"), window_end_s=ist_to_seconds("18:00"),
        payment="COD", address_type="home", address_complete=1, prior_attempts=4, prior_failures=2,
        preferred_slot="evening",
    )
    r_aft = rb.score_order_at_eta(order, ist_to_seconds("13:30"))
    r_eve = rb.score_order_at_eta(order, ist_to_seconds("16:30"))
    assert 0.0 <= r_aft.failure_prob <= 1.0
    assert 0.0 <= r_eve.failure_prob <= 1.0
    assert r_aft.slot == "afternoon" and r_eve.slot == "evening"
    assert r_eve.failure_prob < r_aft.failure_prob


def test_plan_d_rejects_wait_when_waiting_cost_exceeds_retry_benefit() -> None:
    """Construct a route where shifting stop 2 into a later safer slot adds huge wait cost
    exceeding expected retry savings -> Plan D must reject the shift and keep Plan C."""
    hist = generate_historical_attempts(seed=42)
    rb = train_risk_model(hist, review_threshold=0.40)

    # Stop 1 is fixed 09:00-09:15; Stop 2 is open 09:15-18:00 on the same 1-rider route.
    # Waiting from 09:25 until 16:00 is ~395 minutes = ₹790 labour cost, far exceeding <= ₹60 retry benefit!
    orders = [
        Order(
            order_id="W1", date="2026-12-15", entrance_id="E1", lat=12.912, lon=77.640,
            weight_g=500, window_start_s=ist_to_seconds("09:00"), window_end_s=ist_to_seconds("09:15"),
            payment="prepaid", address_type="office", address_complete=1, prior_attempts=3, prior_failures=0,
            preferred_slot="morning",
        ),
        Order(
            order_id="W2", date="2026-12-15", entrance_id="E2", lat=12.913, lon=77.641,
            weight_g=500, window_start_s=ist_to_seconds("09:15"), window_end_s=ist_to_seconds("18:00"),
            payment="COD", address_type="home", address_complete=1, prior_attempts=4, prior_failures=2,
            preferred_slot="evening",
        ),
    ]
    settings = ScenarioSettings(num_riders=1, labour_rate_per_min=2.0, retry_cost_rs=60.0)
    matrix = build_travel_matrix(orders, settings, generated_date="2026-12-15")

    plan_c = run_plan_c(orders, matrix, settings, risk_bundle=rb)
    plan_d = run_plan_d(plan_c, orders, matrix, settings, risk_bundle=rb)

    # Shifting W2 to evening would add >380 min wait (₹760+) for <₹30 retry saving -> Plan D keeps C
    assert plan_d.solver_status == "kept_c"
    assert [st.order_ids for st in plan_d.routes[0].stops] == [st.order_ids for st in plan_c.routes[0].stops]


def test_missing_risk_model_fallback_disables_retry_cleanly() -> None:
    orders = generate_demo_orders(seed=42)[:10]
    settings = ScenarioSettings()
    matrix = build_travel_matrix(orders, settings, generated_date=orders[0].date)
    empty_rb = train_risk_model(pd.DataFrame(), review_threshold=0.40)
    assert not empty_rb.available

    plans = run_all_plans(orders, matrix, settings, empty_rb, contact_count=0)
    assert plans["D"].solver_status == "risk_unavailable_kept_c"
    assert plans["D"].parcel_risks == {}
    assert verify_plan_coverage(plans["D"], orders) == []



def test_slot_review_prefers_feasible_alternative_over_blocked_lowest_risk(monkeypatch):
    from types import SimpleNamespace as NS
    from raahi import planning
    from raahi.fixtures import three_parcel_fixture_orders

    order = replace(three_parcel_fixture_orders()[0], window_start_s=9*3600, window_end_s=18*3600)
    stop = NS(visit_id="V1", order_ids=[order.order_id], service_start_s=9*3600)
    route = NS(stops=[stop], rider_id="R1")
    plan = NS(routes=[route], parcel_risks={order.order_id: NS(
        slot="morning", failure_prob=0.6, top_factors=())})
    model = NS(available=True, precompute_slot_scores=lambda orders: {
        order.order_id: {"afternoon": (0.3,), "evening": (0.1,)}})
    visit = planning.VisitGroup(
        visit_id="V1", entrance_id=order.entrance_id, lat=order.lat, lon=order.lon,
        order_ids=(order.order_id,), total_weight_g=500, service_duration_s=420,
        earliest_start_s=9*3600, latest_start_s=15*3600, effective_window_end_s=16*3600,
        entry_time_saved_s=0)
    monkeypatch.setattr(planning, "_route_to_visit_groups", lambda route: [visit])
    monkeypatch.setattr(planning, "_route_cost_rs", lambda route, settings: 10)
    monkeypatch.setattr(planning, "replay_route", lambda *args: NS(is_feasible=True))
    item, = planning.build_review_queue(plan, [order], model, None, ScenarioSettings())
    assert item.suggested_slot == "afternoon"
    assert item.fit_status == "fits_route"
    assert item.alternatives[1]["status"] == "blocked_by_group_window"
    assert item.alternatives[1]["slot"] == "evening"

    # A confirmation may reduce the score below the review threshold. Keep it
    # in the queue so the confirmed count and filter reflect the saved plan.
    confirmed = replace(order, confirmed_start_s=9*3600, confirmed_end_s=11*3600)
    plan.parcel_risks[order.order_id] = NS(slot="morning", failure_prob=0.1, top_factors=())
    item, = planning.build_review_queue(plan, [confirmed], model, None, ScenarioSettings())
    assert item.confirmed and item.current_prob == 0.1
    assert item.suggested_slot is None
    assert "confirmed" in item.fit_reason
