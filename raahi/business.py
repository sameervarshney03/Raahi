"""Business ROI calculator, optional environmental emissions calculator, geo analytics, and CSV data quality report."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from math import ceil
from typing import Any, Literal

from raahi.costs import build_per_order_ledger
from raahi.models import DeliveryAttemptRecord, Order, PlanResult, ScenarioSettings, seconds_to_ist

RoiSourceMode = Literal["current_scenario", "historical_benchmark", "custom"]
RoiPreset = Literal["conservative", "central", "optimistic"]


@dataclass
class BusinessRoiRequestData:
    source_mode: RoiSourceMode = "current_scenario"
    scenario_preset: RoiPreset = "central"
    daily_order_volume: int = 500
    operating_days_per_month: int = 26
    operating_months_per_year: int = 12
    current_cost_per_delivery_rs: float | None = None
    current_failure_rate_pct: float | None = None
    retry_cost_rs: float | None = None
    payment_model: Literal["active_route", "fixed_shift"] = "active_route"
    monthly_subscription_rs: float = 15000.0
    implementation_cost_rs: float = 50000.0
    adoption_pct: float | None = None
    custom_saving_per_order_rs: float | None = None
    # Optional Environmental Inputs (never invented — require user-supplied verified factor)
    env_enabled: bool = False
    vehicle_category: str = ""
    factor_source: str = ""
    publication_date: str = ""
    factor_unit: str = "kg CO2e / km"
    tailpipe_factor_kg_per_km: float | None = None
    total_energy_wtw_factor_kg_per_km: float | None = None


def _scenario_multiplier(preset: RoiPreset) -> tuple[float, float, str]:
    """Return (default_adoption_pct, failure_capture_factor, label)."""
    if preset == "conservative":
        return 70.0, 0.75, "Conservative (70% operational adoption, 75% benchmark realization)"
    if preset == "optimistic":
        return 100.0, 1.15, "Optimistic (100% operational adoption, 115% density realization)"
    return 100.0, 1.0, "Central (100% adoption, 1.0x benchmark realization)"


def plan_comparison_issue(orders: list[Order], baseline: PlanResult, proposed: PlanResult, stale: bool) -> str | None:
    """Savings and distance comparisons require the same complete, feasible batch."""
    if stale:
        return "Recalculate routes before projecting savings from the current scenario."
    expected = {order.order_id for order in orders}
    if not expected or len(expected) != len(orders):
        return "A nonempty batch with unique order IDs is required."
    for plan in (baseline, proposed):
        ids = plan.assigned_order_ids
        if not plan.is_complete or not plan.is_feasible or len(ids) != len(expected) or set(ids) != expected:
            return "Both S1 and D must feasibly serve the same complete batch before projecting savings."
    return None


def compute_business_roi(
    req: BusinessRoiRequestData,
    current_s1_cost_rs: float,
    current_d_cost_rs: float,
    current_order_count: int,
    current_s1_km: float,
    current_d_km: float,
    current_s1_fail_pct: float,
    current_retry_cost_rs: float,
    current_payment_model: str,
    benchmark_s1_d_saving_per_order_rs: float,
    benchmark_s1_cost_per_order_rs: float,
    benchmark_fail_pct: float,
    is_custom_upload: bool = False,
) -> dict[str, Any]:
    """Compute transparent Business ROI metrics with explicit assumption sources and zero/negative guards."""
    preset_adoption, realization_factor, preset_note = _scenario_multiplier(req.scenario_preset)
    adoption = req.adoption_pct if req.adoption_pct is not None else preset_adoption
    adoption = max(0.0, min(100.0, float(adoption)))

    if req.source_mode == "current_scenario":
        base_cost_per_ord = current_s1_cost_rs / max(1, current_order_count)
        raw_saving_per_ord = (current_s1_cost_rs - current_d_cost_rs) / max(1, current_order_count)
        base_fail_pct = current_s1_fail_pct
        base_retry = req.retry_cost_rs if req.retry_cost_rs is not None else current_retry_cost_rs
        if is_custom_upload:
            src_label = (
                f"Current Active Session Uploaded CSV (S1 vs Plan D under {current_payment_model} billing, n={current_order_count}; unverified upload)"
            )
        else:
            src_label = (
                f"Current Active Synthetic Scenario (S1 vs Plan D under {current_payment_model} billing, n={current_order_count})"
            )
        is_synthetic = not is_custom_upload
    elif req.source_mode == "historical_benchmark":
        base_cost_per_ord = benchmark_s1_cost_per_order_rs
        raw_saving_per_ord = benchmark_s1_d_saving_per_order_rs
        # Adjust benchmark saving transparently if user toggles fixed_shift (approx travel + retry fraction)
        if req.payment_model == "fixed_shift":
            raw_saving_per_ord = round(benchmark_s1_d_saving_per_order_rs * 0.55, 2)
        base_fail_pct = benchmark_fail_pct
        base_retry = req.retry_cost_rs if req.retry_cost_rs is not None else current_retry_cost_rs
        src_label = (
            "Synthetic 30-Seed Benchmark (seeds=100..129, 60 orders/batch; scaled for payment model)"
        )
        is_synthetic = True
    else:
        base_cost_per_ord = (
            req.current_cost_per_delivery_rs
            if req.current_cost_per_delivery_rs is not None
            else (current_s1_cost_rs / max(1, current_order_count))
        )
        raw_saving_per_ord = (
            req.custom_saving_per_order_rs
            if req.custom_saving_per_order_rs is not None
            else ((current_s1_cost_rs - current_d_cost_rs) / max(1, current_order_count))
        )
        base_fail_pct = (
            req.current_failure_rate_pct
            if req.current_failure_rate_pct is not None
            else current_s1_fail_pct
        )
        base_retry = req.retry_cost_rs if req.retry_cost_rs is not None else current_retry_cost_rs
        uses_scenario_defaults = any(value is None for value in (
            req.custom_saving_per_order_rs, req.current_cost_per_delivery_rs, req.current_failure_rate_pct,
        ))
        src_label = (
            "Custom assumptions with unverified uploaded scenario defaults" if uses_scenario_defaults and is_custom_upload
            else "Custom assumptions with synthetic scenario defaults" if uses_scenario_defaults
            else "User-Supplied Custom Assumptions"
        )
        is_synthetic = uses_scenario_defaults and not is_custom_upload

    if req.current_cost_per_delivery_rs is not None and req.source_mode != "custom":
        base_cost_per_ord = req.current_cost_per_delivery_rs
    if req.current_failure_rate_pct is not None and req.source_mode != "custom":
        base_fail_pct = req.current_failure_rate_pct

    def _eval_case(case_adoption_pct: float, case_realization: float) -> dict[str, Any]:
        eff_sav_per_ord = raw_saving_per_ord * case_realization * (case_adoption_pct / 100.0)
        daily_sav = req.daily_order_volume * eff_sav_per_ord
        monthly_sav = daily_sav * req.operating_days_per_month
        annual_gross_sav = monthly_sav * req.operating_months_per_year
        annual_sub_cost = req.monthly_subscription_rs * req.operating_months_per_year
        total_yr1_cost = annual_sub_cost + req.implementation_cost_rs
        net_annual_steady = annual_gross_sav - annual_sub_cost
        net_yr1 = annual_gross_sav - total_yr1_cost

        monthly_net_cash = monthly_sav - req.monthly_subscription_rs
        if monthly_sav <= 0 or monthly_net_cash <= 0:
            payback_months: float | None = None
            payback_note = "Not achievable (net monthly savings <= ₹0)"
        elif req.implementation_cost_rs <= 0:
            payback_months = 0.0
            payback_note = "Immediate (₹0 one-time implementation cost)"
        else:
            payback_months = round(req.implementation_cost_rs / monthly_net_cash, 2)
            payback_note = f"{payback_months:.1f} months"

        if total_yr1_cost <= 0:
            roi_pct: float | None = None
            roi_note = "N/A (₹0 software and implementation cost)"
        else:
            roi_pct = round(100.0 * net_yr1 / total_yr1_cost, 1)
            roi_note = f"{roi_pct:.1f}% Year-1 ROI"

        break_even_sub = round(monthly_sav, 2) if monthly_sav > 0 else 0.0
        # Solve for whole orders/day at the exact (unrounded) adopted saving.
        # Zero or negative savings cannot repay a positive fixed cost.
        monthly_per_daily_order = eff_sav_per_ord * req.operating_days_per_month
        annual_per_daily_order = monthly_per_daily_order * req.operating_months_per_year
        recurring_break_even = (
            ceil(req.monthly_subscription_rs / monthly_per_daily_order)
            if monthly_per_daily_order > 0 else None
        )
        first_year_break_even = (
            ceil(total_yr1_cost / annual_per_daily_order)
            if annual_per_daily_order > 0 else None
        )
        return {
            "adoption_pct": round(case_adoption_pct, 1),
            "realization_factor": case_realization,
            "effective_saving_per_order_rs": round(eff_sav_per_ord, 2),
            "daily_savings_rs": round(daily_sav, 2),
            "monthly_savings_rs": round(monthly_sav, 2),
            "annual_gross_savings_rs": round(annual_gross_sav, 2),
            "annual_subscription_cost_rs": round(annual_sub_cost, 2),
            "implementation_cost_rs": round(req.implementation_cost_rs, 2),
            "net_annual_benefit_rs": round(net_annual_steady, 2),
            "first_year_net_benefit_rs": round(net_yr1, 2),
            "break_even_subscription_rs": break_even_sub,
            "recurring_break_even_orders_per_day": recurring_break_even,
            "first_year_break_even_orders_per_day": first_year_break_even,
            "daily_order_volume": req.daily_order_volume,
            "payback_months": payback_months,
            "payback_note": payback_note,
            "roi_pct": roi_pct,
            "roi_note": roi_note,
            "negative_or_zero_warning": eff_sav_per_ord <= 0 or net_annual_steady <= 0,
        }

    selected_metrics = _eval_case(adoption, realization_factor)
    scenarios_comparison = {
        "conservative": _eval_case(*_scenario_multiplier("conservative")[:2]),
        "central": _eval_case(*_scenario_multiplier("central")[:2]),
        "optimistic": _eval_case(*_scenario_multiplier("optimistic")[:2]),
    }

    assumptions = [
        {"parameter": "Source Basis", "value": src_label, "origin": "Synthetic prototype" if is_synthetic else "User input"},
        {"parameter": "Daily Order Volume", "value": f"{req.daily_order_volume:,} orders/day", "origin": "Configured input"},
        {"parameter": "Operating Calendar", "value": f"{req.operating_days_per_month} d/mo × {req.operating_months_per_year} mo/yr", "origin": "Configured input"},
        {"parameter": "Current Delivery Cost", "value": f"₹{base_cost_per_ord:.2f} / order", "origin": src_label},
        {"parameter": "Raw Benchmark Saving / Order", "value": f"₹{raw_saving_per_ord:.2f} / order", "origin": src_label},
        {"parameter": "Baseline First-Attempt Failure", "value": f"{base_fail_pct:.1f}%", "origin": src_label},
        {"parameter": "Retry Penalty Cost", "value": f"₹{base_retry:.2f} / failure", "origin": "Scenario setting / input"},
        {"parameter": "Payment Model", "value": req.payment_model, "origin": "Configured toggle"},
        {"parameter": "Preset & Adoption", "value": preset_note, "origin": f"Adoption {adoption:.1f}%"},
    ]

    env_report = compute_environmental_impact(
        enabled=req.env_enabled,
        baseline_km_per_batch=current_s1_km,
        optimised_km_per_batch=current_d_km,
        batch_order_count=max(1, current_order_count),
        daily_order_volume=req.daily_order_volume,
        operating_days_per_year=req.operating_days_per_month * req.operating_months_per_year,
        vehicle_category=req.vehicle_category,
        factor_source=req.factor_source,
        publication_date=req.publication_date,
        unit=req.factor_unit,
        tailpipe_factor=req.tailpipe_factor_kg_per_km,
        wtw_factor=req.total_energy_wtw_factor_kg_per_km,
    )

    return {
        "source_mode": req.source_mode,
        "scenario_preset": req.scenario_preset,
        "is_synthetic_projection": is_synthetic,
        "disclaimer": (
            "Projections derived from your temporary session CSV upload (unverified scenario estimates, "
            "not verified real-world data or guaranteed financial outcomes)."
            if is_custom_upload and req.source_mode == "current_scenario"
            else (
                "Projections derived from synthetic Bengaluru benchmarks (or custom user rates). "
                "Savings are scenario estimates, not guaranteed contractual financial outcomes."
            )
        ),
        "selected": selected_metrics,
        "scenarios": scenarios_comparison,
        "assumptions": assumptions,
        "environmental": env_report,
    }


def compute_environmental_impact(
    enabled: bool,
    baseline_km_per_batch: float,
    optimised_km_per_batch: float,
    batch_order_count: int,
    daily_order_volume: int,
    operating_days_per_year: int,
    vehicle_category: str,
    factor_source: str,
    publication_date: str,
    unit: str,
    tailpipe_factor: float | None,
    wtw_factor: float | None,
) -> dict[str, Any]:
    """Calculate optional tailpipe (TTW) and total energy-related (WTW) CO2e emissions without inventing factors."""
    scale = daily_order_volume / max(1, batch_order_count)
    daily_base_km = round(baseline_km_per_batch * scale, 2)
    daily_opt_km = round(optimised_km_per_batch * scale, 2)
    daily_delta_km = round(daily_opt_km - daily_base_km, 2)

    has_factor = (tailpipe_factor is not None and tailpipe_factor >= 0) or (
        wtw_factor is not None and wtw_factor >= 0
    )
    has_metadata = bool(vehicle_category.strip() and factor_source.strip() and publication_date.strip())

    if not enabled or not has_factor or not has_metadata:
        return {
            "enabled": False,
            "reason": (
                "No default emission factor is invented by Raahi. Enter a verified numeric Tailpipe and/or Total Energy "
                "(Well-to-Wheel) factor alongside its source, vehicle category, unit, and publication date to compute emissions."
            ),
            "daily_baseline_km": daily_base_km,
            "daily_optimised_km": daily_opt_km,
            "daily_distance_delta_km": daily_delta_km,
            "distance_increased": daily_delta_km > 0,
        }

    tailpipe_daily_base = round(daily_base_km * tailpipe_factor, 3) if tailpipe_factor is not None else None
    tailpipe_daily_opt = round(daily_opt_km * tailpipe_factor, 3) if tailpipe_factor is not None else None
    tailpipe_delta_daily = (
        round(tailpipe_daily_opt - tailpipe_daily_base, 3)
        if tailpipe_daily_base is not None and tailpipe_daily_opt is not None
        else None
    )

    wtw_daily_base = round(daily_base_km * wtw_factor, 3) if wtw_factor is not None else None
    wtw_daily_opt = round(daily_opt_km * wtw_factor, 3) if wtw_factor is not None else None
    wtw_delta_daily = (
        round(wtw_daily_opt - wtw_daily_base, 3)
        if wtw_daily_base is not None and wtw_daily_opt is not None
        else None
    )

    return {
        "enabled": True,
        "vehicle_category": vehicle_category.strip(),
        "factor_source": factor_source.strip(),
        "publication_date": publication_date.strip(),
        "unit": unit.strip() or "kg CO2e / km",
        "daily_baseline_km": daily_base_km,
        "daily_optimised_km": daily_opt_km,
        "daily_distance_delta_km": daily_delta_km,
        "distance_increased": daily_delta_km > 0,
        "tailpipe_tank_to_wheel": {
            "factor_kg_per_km": tailpipe_factor,
            "daily_baseline_kg": tailpipe_daily_base,
            "daily_optimised_kg": tailpipe_daily_opt,
            "daily_delta_kg": tailpipe_delta_daily,
            "annual_delta_kg": round(tailpipe_delta_daily * operating_days_per_year, 2)
            if tailpipe_delta_daily is not None
            else None,
            "emissions_increased": (tailpipe_delta_daily or 0.0) > 0,
        },
        "total_energy_well_to_wheel": {
            "factor_kg_per_km": wtw_factor,
            "daily_baseline_kg": wtw_daily_base,
            "daily_optimised_kg": wtw_daily_opt,
            "daily_delta_kg": wtw_delta_daily,
            "annual_delta_kg": round(wtw_delta_daily * operating_days_per_year, 2)
            if wtw_delta_daily is not None
            else None,
            "emissions_increased": (wtw_delta_daily or 0.0) > 0,
        },
    }


def _hub_sector(lat: float, lon: float) -> str:
    if lon < 77.622:
        return "BTM Layout"
    if lat > 12.922:
        return "Koramangala"
    return "HSR Layout"


def build_geographical_analytics(
    orders: list[Order],
    plan: PlanResult,
    settings: ScenarioSettings,
    attempts: list[DeliveryAttemptRecord],
    rider_filter: str = "all",
    min_sample_size: int = 3,
    data_origin: str = "synthetic",
) -> dict[str, Any]:
    """Compute entrance-node and sector geographical metrics separating predicted risk from observed outcomes."""
    confirmed_ids = {o.order_id for o in orders if o.has_confirmation}
    allocs, _ = build_per_order_ledger(plan, orders, settings, contact_order_ids=confirmed_ids, risk_available=True)
    cost_by_oid = {a.order_id: a.allocated_total_rs for a in allocs}

    assign_rider: dict[str, str] = {}
    consolidation_saved_by_ent: dict[str, int] = {}
    for r in plan.routes:
        for st in r.stops:
            if st.entry_time_saved_s > 0:
                consolidation_saved_by_ent[st.entrance_id] = (
                    consolidation_saved_by_ent.get(st.entrance_id, 0) + st.entry_time_saved_s // 60
                )
            for oid in st.order_ids:
                assign_rider[oid] = r.rider_id

    attempts_by_oid: dict[str, list[DeliveryAttemptRecord]] = {}
    for a in attempts:
        attempts_by_oid.setdefault(a.order_id, []).append(a)

    by_ent: dict[str, dict[str, Any]] = {}
    for o in orders:
        rid = assign_rider.get(o.order_id, "Unassigned")
        if rider_filter != "all" and rid != rider_filter:
            continue
        ent = by_ent.setdefault(
            o.entrance_id,
            {
                "entrance_id": o.entrance_id,
                "sector": _hub_sector(o.lat, o.lon),
                "lat": o.lat,
                "lon": o.lon,
                "rider_ids": set(),
                "order_ids": [],
                "order_count": 0,
                "pred_risks": [],
                "observed_attempts": 0,
                "observed_failed": 0,
                "reattempt_orders": 0,
                "total_cost_rs": 0.0,
                "consolidation_saved_min": consolidation_saved_by_ent.get(o.entrance_id, 0),
            },
        )
        ent["rider_ids"].add(rid)
        ent["order_ids"].append(o.order_id)
        ent["order_count"] += 1
        pr = plan.parcel_risks.get(o.order_id)
        if pr is not None:
            ent["pred_risks"].append(pr.failure_prob)
        ent["total_cost_rs"] += cost_by_oid.get(o.order_id, 0.0)
        hist = attempts_by_oid.get(o.order_id, [])
        if hist:
            ent["observed_attempts"] += len(hist)
            ent["observed_failed"] += sum(1 for h in hist if h.status == "failed")
            if len(hist) >= 2:
                ent["reattempt_orders"] += 1

    nodes: list[dict[str, Any]] = []
    sectors: dict[str, dict[str, Any]] = {}

    for ent in sorted(by_ent.values(), key=lambda x: x["entrance_id"]):
        obs_att = ent["observed_attempts"]
        obs_fail = ent["observed_failed"]
        suff_pred = ent["order_count"] >= min_sample_size
        suff_obs = obs_att >= min_sample_size
        avg_pred = sum(ent["pred_risks"]) / len(ent["pred_risks"]) if ent["pred_risks"] else 0.0
        obs_rate = (obs_fail / obs_att) if suff_obs and obs_att > 0 else None

        node_rec = {
            "entrance_id": ent["entrance_id"],
            "sector": ent["sector"],
            "lat": ent["lat"],
            "lon": ent["lon"],
            "rider_ids": sorted(ent["rider_ids"]),
            "order_count": ent["order_count"],
            "avg_predicted_risk": round(avg_pred, 4),
            "predicted_sample_sufficient": suff_pred,
            "observed_attempts": obs_att,
            "observed_failed": obs_fail,
            "observed_failure_rate": round(obs_rate, 4) if obs_rate is not None else None,
            "observed_sample_sufficient": suff_obs,
            "reattempt_count": ent["reattempt_orders"],
            "consolidation_saved_min": ent["consolidation_saved_min"],
            "total_cost_rs": round(ent["total_cost_rs"], 2),
        }
        nodes.append(node_rec)

        sec = sectors.setdefault(
            ent["sector"],
            {
                "sector": ent["sector"],
                "entrances": 0,
                "orders": 0,
                "pred_sum": 0.0,
                "pred_n": 0,
                "observed_attempts": 0,
                "observed_failed": 0,
                "reattempt_count": 0,
                "consolidation_saved_min": 0,
                "total_cost_rs": 0.0,
            },
        )
        sec["entrances"] += 1
        sec["orders"] += ent["order_count"]
        sec["pred_sum"] += sum(ent["pred_risks"])
        sec["pred_n"] += len(ent["pred_risks"])
        sec["observed_attempts"] += obs_att
        sec["observed_failed"] += obs_fail
        sec["reattempt_count"] += ent["reattempt_orders"]
        sec["consolidation_saved_min"] += ent["consolidation_saved_min"]
        sec["total_cost_rs"] += ent["total_cost_rs"]

    sector_rows = []
    for sec in sorted(sectors.values(), key=lambda x: x["sector"]):
        s_obs = sec["observed_attempts"]
        suff_o = s_obs >= min_sample_size
        sector_rows.append(
            {
                "sector": sec["sector"],
                "entrances": sec["entrances"],
                "orders": sec["orders"],
                "avg_predicted_risk": round(sec["pred_sum"] / max(1, sec["pred_n"]), 4),
                "observed_attempts": s_obs,
                "observed_failed": sec["observed_failed"],
                "observed_failure_rate": round(sec["observed_failed"] / s_obs, 4) if suff_o and s_obs > 0 else None,
                "observed_sample_sufficient": suff_o,
                "reattempt_count": sec["reattempt_count"],
                "consolidation_saved_min": sec["consolidation_saved_min"],
                "total_cost_rs": round(sec["total_cost_rs"], 2),
            }
        )

    return {
        "planning_date": orders[0].date if orders else "",
        "data_origin": data_origin,
        "rider_filter": rider_filter,
        "min_sample_size": min_sample_size,
        "nodes": nodes,
        "sectors": sector_rows,
        "note": (
            f"Predicted risk scores come from the ML pipeline at scheduled Plan {plan.plan_name} ETAs. "
            f"Observed failure rates require >= {min_sample_size} recorded handover attempts; smaller areas are flagged as insufficient sample."
        ),
    }


def build_upload_data_quality_report(orders: list[Order], filename: str) -> dict[str, Any]:
    """Generate a structured post-upload data quality and readiness summary."""
    n = len(orders)
    if n == 0:
        return {"row_count": 0, "warnings": ["Empty order set."]}

    cod_n = sum(1 for o in orders if o.payment == "COD")
    inc_addr_n = sum(1 for o in orders if o.address_complete == 0)
    cold_n = sum(1 for o in orders if o.prior_attempts == 0)
    unknown_pref_n = sum(1 for o in orders if o.preferred_slot == "unknown")
    weights = [o.weight_g for o in orders]
    min_ws = min(o.window_start_s for o in orders)
    max_we = max(o.window_end_s for o in orders)
    unique_ent = len({o.entrance_id for o in orders})

    warnings: list[str] = []
    if cold_n / n > 0.50:
        warnings.append(
            f"{100.0 * cold_n / n:.1f}% cold-start parcels (prior_attempts = 0); risk model relies on population prior & slot/address signals."
        )
    if inc_addr_n / n > 0.25:
        warnings.append(f"{100.0 * inc_addr_n / n:.1f}% orders have incomplete addresses (address_complete = 0).")
    if unknown_pref_n / n > 0.40:
        warnings.append(f"{100.0 * unknown_pref_n / n:.1f}% orders have unknown preferred_slot.")

    return {
        "filename": filename,
        "data_origin": "User-Uploaded CSV (Real-World / External Intake — Not Synthetic Seed-42)",
        "planning_date": orders[0].date,
        "row_count": n,
        "unique_entrances": unique_ent,
        "avg_parcels_per_entrance": round(n / max(1, unique_ent), 2),
        "cod_share_pct": round(100.0 * cod_n / n, 1),
        "address_incomplete_pct": round(100.0 * inc_addr_n / n, 1),
        "cold_start_pct": round(100.0 * cold_n / n, 1),
        "unknown_preferred_slot_pct": round(100.0 * unknown_pref_n / n, 1),
        "weight_min_g": min(weights),
        "weight_max_g": max(weights),
        "window_span_ist": f"{seconds_to_ist(min_ws)}–{seconds_to_ist(max_we)} IST",
        "warnings": warnings,
    }
