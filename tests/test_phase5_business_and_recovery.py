"""Phase 5 regression tests: ROI edge cases, environmental factor guards, service recovery economics, geo analytics sample guard, data quality, and templates."""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from backend.main import create_app
from backend.services.engine import RaahiService
from raahi.business import BusinessRoiRequestData, compute_business_roi
from raahi.live.disruptions import trigger_disruption
from raahi.live.movement import settle_and_evaluate_simulation
from raahi.live.replanning import recalculate_proposal_service_recovery


def test_business_roi_calculations_and_edge_cases() -> None:
    # 1. Normal positive case + Conservative/Central/Optimistic ordering
    pos = compute_business_roi(
        BusinessRoiRequestData(
            source_mode="custom",
            scenario_preset="central",
            daily_order_volume=1000,
            operating_days_per_month=25,
            operating_months_per_year=12,
            monthly_subscription_rs=15000.0,
            implementation_cost_rs=60000.0,
            custom_saving_per_order_rs=10.0,
        ),
        current_s1_cost_rs=2400.0,
        current_d_cost_rs=1800.0,
        current_order_count=60,
        current_s1_km=50.0,
        current_d_km=40.0,
        current_s1_fail_pct=33.0,
        current_retry_cost_rs=60.0,
        current_payment_model="active_route",
        benchmark_s1_d_saving_per_order_rs=13.85,
        benchmark_s1_cost_per_order_rs=40.26,
        benchmark_fail_pct=33.19,
    )
    sel = pos["selected"]
    assert sel["daily_savings_rs"] == 10000.0
    assert sel["monthly_savings_rs"] == 250000.0
    assert sel["annual_gross_savings_rs"] == 3000000.0
    assert sel["net_annual_benefit_rs"] == 3000000.0 - 180000.0
    assert sel["break_even_subscription_rs"] == 250000.0
    assert sel["recurring_break_even_orders_per_day"] == 60
    assert sel["first_year_break_even_orders_per_day"] == 80
    assert sel["daily_order_volume"] == 1000
    assert pos["is_synthetic_projection"]  # missing custom cost/failure inputs use synthetic defaults
    assert abs(sel["payback_months"] - round(60000.0 / 235000.0, 2)) < 1e-6
    assert pos["scenarios"]["conservative"]["annual_gross_savings_rs"] < pos["scenarios"]["central"]["annual_gross_savings_rs"]
    assert pos["scenarios"]["optimistic"]["annual_gross_savings_rs"] > pos["scenarios"]["central"]["annual_gross_savings_rs"]

    # 2. Zero savings & negative savings must not divide by zero and mark payback unachievable
    neg = compute_business_roi(
        BusinessRoiRequestData(
            source_mode="custom",
            daily_order_volume=100,
            monthly_subscription_rs=10000.0,
            implementation_cost_rs=25000.0,
            custom_saving_per_order_rs=-2.5,
        ),
        current_s1_cost_rs=2400.0,
        current_d_cost_rs=1800.0,
        current_order_count=60,
        current_s1_km=50.0,
        current_d_km=40.0,
        current_s1_fail_pct=33.0,
        current_retry_cost_rs=60.0,
        current_payment_model="active_route",
        benchmark_s1_d_saving_per_order_rs=13.85,
        benchmark_s1_cost_per_order_rs=40.26,
        benchmark_fail_pct=33.19,
    )
    assert neg["selected"]["payback_months"] is None
    assert neg["selected"]["negative_or_zero_warning"]
    assert neg["selected"]["break_even_subscription_rs"] == 0.0
    assert neg["selected"]["recurring_break_even_orders_per_day"] is None
    assert neg["selected"]["first_year_break_even_orders_per_day"] is None

    # 3. Zero subscription and implementation cost -> ROI is cleanly None ("N/A")
    zero_cost = compute_business_roi(
        BusinessRoiRequestData(
            source_mode="custom",
            daily_order_volume=100,
            monthly_subscription_rs=0.0,
            implementation_cost_rs=0.0,
            custom_saving_per_order_rs=5.0,
        ),
        current_s1_cost_rs=2400.0,
        current_d_cost_rs=1800.0,
        current_order_count=60,
        current_s1_km=50.0,
        current_d_km=40.0,
        current_s1_fail_pct=33.0,
        current_retry_cost_rs=60.0,
        current_payment_model="active_route",
        benchmark_s1_d_saving_per_order_rs=13.85,
        benchmark_s1_cost_per_order_rs=40.26,
        benchmark_fail_pct=33.19,
    )
    assert zero_cost["selected"]["roi_pct"] is None
    assert zero_cost["selected"]["payback_months"] == 0.0
    assert zero_cost["selected"]["first_year_break_even_orders_per_day"] == 0


def test_environmental_impact_never_invents_factors_and_reports_increases() -> None:
    # Default: disabled without verified factor & metadata
    disabled = compute_business_roi(
        BusinessRoiRequestData(env_enabled=True, tailpipe_factor_kg_per_km=None),
        2400.0, 1800.0, 60, 40.0, 50.0, 33.0, 60.0, "active_route", 13.85, 40.26, 33.19,
    )
    assert not disabled["environmental"]["enabled"]
    assert disabled["environmental"]["distance_increased"]

    # Verified factor provided: shows emission increase when optimised distance > baseline
    enabled = compute_business_roi(
        BusinessRoiRequestData(
            daily_order_volume=60,
            env_enabled=True,
            vehicle_category="Petrol 2W BS-VI",
            factor_source="User Verified ARAI Test Factor",
            publication_date="2024-06",
            tailpipe_factor_kg_per_km=0.035,
            total_energy_wtw_factor_kg_per_km=0.044,
        ),
        2400.0, 1800.0, 60, 35.0, 42.0, 33.0, 60.0, "active_route", 13.85, 40.26, 33.19,
    )
    env = enabled["environmental"]
    assert env["enabled"]
    assert env["tailpipe_tank_to_wheel"]["emissions_increased"]
    assert env["total_energy_well_to_wheel"]["daily_delta_kg"] > env["tailpipe_tank_to_wheel"]["daily_delta_kg"]


def test_service_recovery_economics_and_configurable_future_cost(tmp_path: Path) -> None:
    svc = RaahiService(db_path=tmp_path / "rec.sqlite3")
    state = svc.get_or_init_simulation()
    state.sim_time_s = 10 * 3600 + 15 * 60
    settle_and_evaluate_simulation(state)
    rb, _ = svc.get_risk_bundle(None, state.settings.review_threshold)

    res = trigger_disruption(state, rb, "rider_breakdown", {"rider_id": "R2"})
    prop = res["proposal"]
    sr = prop["service_recovery"]

    assert sr["unassigned_before_recovery"] > 0
    assert sr["rescued_orders"] == sr["unassigned_before_recovery"] - sr["remaining_unassigned_orders"]
    assert sr["lower_coverage_plan_suppressed"]
    if sr["rescued_orders"] > 0:
        assert abs(
            sr["additional_cost_per_rescued_parcel_rs"]
            - round(sr["additional_recovery_expenditure_rs"] / sr["rescued_orders"], 2)
        ) < 1e-6

    # Recalculate with higher unresolved future cost (Rs 150) — immediate cost stays invariant while future exposure increases
    recalc = recalculate_proposal_service_recovery(prop, unresolved_future_cost_rs=150.0)
    sr2 = recalc["service_recovery"]
    assert sr2["immediate_cost_b_rs"] == sr["immediate_cost_b_rs"]
    assert sr2["immediate_cost_c_rs"] == sr["immediate_cost_c_rs"]
    assert sr2["estimated_future_retry_expenditure_b_rs"] > sr["estimated_future_retry_expenditure_b_rs"]


def test_api_phase5_roi_geo_templates_and_upload_data_quality(tmp_path: Path) -> None:
    app = create_app(db_path=tmp_path / "p5_api.sqlite3")
    with TestClient(app) as client:
        # 1. Geo analytics sample guard (0 observed attempts -> observed_sample_sufficient = False)
        geo = client.get("/api/v1/analytics/geo?plan=D&min_sample_size=3").json()
        assert len(geo["nodes"]) > 0
        assert all(n["observed_sample_sufficient"] is False for n in geo["nodes"])
        assert all(n["observed_failure_rate"] is None for n in geo["nodes"])

        # 2. All 4 real-data CSV templates downloadable
        for kind in ("orders", "historical_attempts", "riders", "delivery_outcomes"):
            tr = client.get(f"/api/v1/templates/{kind}")
            assert tr.status_code == 200
            assert "text/csv" in tr.headers["content-type"]

        # 3. Business ROI endpoints
        roi_def = client.get("/api/v1/business/roi")
        assert roi_def.status_code == 200 and roi_def.json()["is_synthetic_projection"]
        conflicting = client.post("/api/v1/business/roi", json={
            "source_mode": "current_scenario", "payment_model": "fixed_shift",
            "retry_cost_rs": 999, "current_cost_per_delivery_rs": 999,
            "current_failure_rate_pct": 99, "custom_saving_per_order_rs": 999,
        }).json()
        assert conflicting["selected"] == roi_def.json()["selected"]
        assert conflicting["assumptions"] == roi_def.json()["assumptions"]
        roi_post = client.post(
            "/api/v1/business/roi",
            json={
                "source_mode": "historical_benchmark",
                "daily_order_volume": 800,
                "payment_model": "fixed_shift",
                "monthly_subscription_rs": 20000,
                "implementation_cost_rs": 80000,
            },
        )
        assert roi_post.status_code == 200 and roi_post.json()["selected"]["daily_savings_rs"] > 0

        # A stale scenario must not show lower cost as a valid projection.
        batch = client.get("/api/v1/scenarios").json()["active_batch_id"]
        assert client.patch(f"/api/v1/scenarios/{batch}/settings", json={"travel_rate_per_km": 6.0}).status_code == 200
        stale = client.get("/api/v1/business/roi").json()
        assert stale["selected"] is None and stale["scenarios"] is None
        assert "Recalculate" in stale["projection_unavailable_reason"]
        custom = client.post("/api/v1/business/roi", json={"source_mode": "custom", "custom_saving_per_order_rs": 5}).json()
        assert custom["selected"]["effective_saving_per_order_rs"] == 5

        # 4. Data quality report on real CSV upload
        csv_bytes = Path("data/demo/three_parcel_fixture.csv").read_bytes()
        up = client.post("/api/v1/orders/upload", files={"file": ("client_real_batch.csv", csv_bytes, "text/csv")})
        assert up.status_code == 200
        dq = up.json()["data_quality_report"]
        assert dq["row_count"] == 3 and dq["data_origin"] == "User-Uploaded CSV (Unverified source)"


def test_roi_comparison_rejects_wrong_or_duplicate_coverage():
    from types import SimpleNamespace
    from raahi.business import plan_comparison_issue
    from raahi.fixtures import three_parcel_fixture_orders

    orders = three_parcel_fixture_orders()
    expected = [order.order_id for order in orders]
    baseline = SimpleNamespace(is_complete=True, is_feasible=True, assigned_order_ids=expected)
    assert plan_comparison_issue(orders, baseline, baseline, False) is None
    for ids in (expected[:-1], expected[:-1] + [expected[0]], expected[:-1] + ["wrong-order"]):
        proposed = SimpleNamespace(is_complete=True, is_feasible=True, assigned_order_ids=ids)
        assert "same complete batch" in plan_comparison_issue(orders, baseline, proposed, False)
    infeasible = SimpleNamespace(is_complete=True, is_feasible=False, assigned_order_ids=expected)
    assert "same complete batch" in plan_comparison_issue(orders, baseline, infeasible, False)
