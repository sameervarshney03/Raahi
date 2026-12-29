"""Deterministic seed-42 fixtures: 60-parcel Bengaluru demo, stress test, 3-parcel fixture, and 90-day history."""

from __future__ import annotations

import datetime as dt
import math
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from raahi.inputs import dataframe_to_safe_csv_bytes, orders_to_csv_bytes, parse_orders_csv_text, template_csv_bytes
from raahi.models import Order, ist_to_seconds, seconds_to_ist, slot_for_time

FIXTURE_SEED = 42
DEMO_PLANNING_DATE = "2026-12-15"
HISTORY_START_DATE = "2026-09-16"
HISTORY_DAYS = 90
ATTEMPTS_PER_DAY = 100

HISTORY_GENERATION_METADATA: dict[str, Any] = {
    "seed": FIXTURE_SEED,
    "planning_date": DEMO_PLANNING_DATE,
    "history_start_date": HISTORY_START_DATE,
    "history_end_date": "2026-12-14",
    "history_days": HISTORY_DAYS,
    "target_attempts_per_day": ATTEMPTS_PER_DAY,
    "process": (
        "Synthetic Bengaluru logistics process: slot preference by address type, "
        "chronological customer attempt/failure counters strictly prior to each timestamp, "
        "latent logistic failure risk based on slot, address_type x slot interaction, "
        "address_complete, payment, prior failure rate, weekday, and slot mismatch, "
        "realised via a hidden Bernoulli draw. ~4% pre-dispatch cancellations / unknown outcomes."
    ),
}

# Realistic synthetic Bengaluru entrances across HSR Layout, BTM Layout, and Koramangala
# (No names, no phone numbers)
_ENTRANCES: list[tuple[str, float, float, str]] = [
    # HSR Layout
    ("E17", 12.9121, 77.6446, "home"),      # Regression fixture shared entrance
    ("E01", 12.9102, 77.6378, "home"),
    ("E02", 12.9144, 77.6412, "home"),
    ("E03", 12.9088, 77.6465, "office"),
    ("E04", 12.9158, 77.6502, "home"),
    ("E05", 12.9182, 77.6384, "office"),
    ("E06", 12.9065, 77.6421, "home"),
    ("E07", 12.9132, 77.6518, "home"),
    ("E08", 12.9195, 77.6455, "office"),
    ("E09", 12.9078, 77.6345, "home"),
    # BTM Layout
    ("E10", 12.9162, 77.6104, "home"),
    ("E11", 12.9135, 77.6152, "home"),
    ("E12", 12.9190, 77.6188, "office"),
    ("E13", 12.9104, 77.6195, "home"),
    ("E14", 12.9221, 77.6122, "home"),
    ("E15", 12.9092, 77.6075, "office"),
    ("E16", 12.9175, 77.6245, "home"),
    # Koramangala
    ("E18", 12.9278, 77.6224, "office"),
    ("E19", 12.9315, 77.6268, "home"),
    ("E20", 12.9348, 77.6305, "office"),
    ("E21", 12.9292, 77.6352, "home"),
    ("E22", 12.9372, 77.6214, "home"),
    ("E23", 12.9254, 77.6385, "office"),
    ("E24", 12.9332, 77.6175, "home"),
    ("E25", 12.9396, 77.6275, "home"),
    ("E26", 12.9265, 77.6295, "home"),
]


def three_parcel_fixture_orders() -> list[Order]:
    """Return the isolated 3-parcel regression fixture from Antigravity-Build.md."""
    return [
        Order(
            order_id="A101",
            date=DEMO_PLANNING_DATE,
            entrance_id="E17",
            lat=12.9121,
            lon=77.6446,
            weight_g=800,
            window_start_s=ist_to_seconds("14:00"),
            window_end_s=ist_to_seconds("18:00"),
            payment="COD",
            address_type="home",
            address_complete=1,
            prior_attempts=4,
            prior_failures=2,
            preferred_slot="evening",
        ),
        Order(
            order_id="A102",
            date=DEMO_PLANNING_DATE,
            entrance_id="E17",
            lat=12.9121,
            lon=77.6446,
            weight_g=600,
            window_start_s=ist_to_seconds("15:00"),
            window_end_s=ist_to_seconds("18:00"),
            payment="prepaid",
            address_type="home",
            address_complete=1,
            prior_attempts=2,
            prior_failures=0,
            preferred_slot="afternoon",
        ),
        Order(
            order_id="A103",
            date=DEMO_PLANNING_DATE,
            entrance_id="E17",
            lat=12.9121,
            lon=77.6446,
            weight_g=900,
            window_start_s=ist_to_seconds("16:00"),
            window_end_s=ist_to_seconds("17:00"),
            payment="prepaid",
            address_type="home",
            address_complete=1,
            prior_attempts=0,
            prior_failures=0,
            preferred_slot="evening",
        ),
    ]


def generate_demo_orders(seed: int = FIXTURE_SEED, order_count: int = 60) -> list[Order]:
    """Generate a deterministic Bengaluru batch; the original 60-order fixture is unchanged."""
    if not 20 <= order_count <= 100:
        raise ValueError("Demo order count must be between 20 and 100.")
    rng = np.random.default_rng(seed)
    orders: list[Order] = three_parcel_fixture_orders()

    # Window templates (start_hhmm, end_hhmm) with realistic spread across 09:00-18:00 IST
    home_windows = [
        ("09:00", "18:00"),  # Flexible full-day (allows Plan D slot shifts)
        ("09:00", "17:30"),
        ("10:00", "18:00"),
        ("09:00", "13:00"),
        ("10:00", "14:00"),
        ("12:00", "16:30"),
        ("13:00", "17:30"),
        ("14:00", "18:00"),
        ("15:00", "18:00"),
        ("16:00", "18:00"),
        ("11:00", "12:30"),  # Narrow window
        ("16:15", "17:30"),  # Narrow evening window
    ]
    office_windows = [
        ("09:30", "17:30"),
        ("09:30", "14:00"),
        ("10:00", "16:00"),
        ("10:00", "13:30"),
        ("11:00", "15:00"),
        ("12:00", "17:00"),
        ("09:30", "18:00"),
    ]

    # Pre-assign 57 remaining parcels across E01..E26 with several multi-parcel shared entrances
    shared_pool = [
        "E01", "E01", "E01",
        "E02", "E02",
        "E03", "E03", "E03",
        "E04", "E04", "E04",
        "E06", "E06",
        "E07", "E07",
        "E10", "E10", "E10",
        "E11", "E11",
        "E12", "E12", "E12",
        "E13", "E13",
        "E16", "E16",
        "E18", "E18", "E18",
        "E19", "E19",
        "E20", "E20",
        "E21", "E21",
        "E22", "E22",
        "E24", "E24",
        "E26", "E26",
    ]
    # Add remaining singletons to reach 57
    other_entrances = [e[0] for e in _ENTRANCES if e[0] != "E17"]
    while len(shared_pool) < 57:
        shared_pool.append(other_entrances[len(shared_pool) % len(other_entrances)])

    entrance_lookup = {eid: (lat, lon, atype) for eid, lat, lon, atype in _ENTRANCES}

    # Ensure shared-entrance subsets share overlapping windows in deterministic bands
    entrance_band_cache: dict[str, int] = {}

    for idx in range(4, order_count + 1):
        order_id = f"A{100 + idx}"
        pool_index = idx - 4
        eid = shared_pool[pool_index] if pool_index < len(shared_pool) else other_entrances[pool_index % len(other_entrances)]
        lat, lon, default_atype = entrance_lookup[eid]

        # Small realistic variation: mostly entrance's primary type
        atype = default_atype
        if eid not in entrance_band_cache:
            entrance_band_cache[eid] = int(rng.integers(0, 3))
        band = entrance_band_cache[eid]

        if atype == "home":
            # Pick window aligned with entrance band for realistic groupability + some wide windows
            if idx % 5 == 0:
                w_start_s, w_end_s = "09:00", "18:00"
            elif band == 0:
                w_start_s, w_end_s = home_windows[int(rng.choice([0, 3, 4, 10]))]
            elif band == 1:
                w_start_s, w_end_s = home_windows[int(rng.choice([1, 5, 6, 7]))]
            else:
                w_start_s, w_end_s = home_windows[int(rng.choice([2, 7, 8, 9, 11]))]
        else:
            if idx % 4 == 0:
                w_start_s, w_end_s = "09:30", "17:30"
            else:
                w_start_s, w_end_s = office_windows[int(rng.integers(0, len(office_windows)))]

        weight_g = int(rng.integers(3, 13)) * 100  # 300g to 1200g -> total ~43kg <= 60kg
        payment = "COD" if rng.random() < 0.42 else "prepaid"
        address_complete = 0 if rng.random() < 0.14 else 1

        # Customer history
        if rng.random() < 0.22:
            prior_attempts = 0
            prior_failures = 0
        else:
            prior_attempts = int(rng.integers(1, 9))
            fail_p = 0.30 if payment == "COD" else 0.14
            prior_failures = int(rng.binomial(prior_attempts, fail_p))

        # Preferred slot
        if atype == "home":
            pref_choices = ["evening", "morning", "afternoon", "unknown"]
            pref_probs = [0.48, 0.24, 0.16, 0.12]
        else:
            pref_choices = ["morning", "afternoon", "evening", "unknown"]
            pref_probs = [0.42, 0.42, 0.04, 0.12]
        preferred_slot = str(rng.choice(pref_choices, p=pref_probs))

        orders.append(
            Order(
                order_id=order_id,
                date=DEMO_PLANNING_DATE,
                entrance_id=eid,
                lat=lat,
                lon=lon,
                weight_g=weight_g,
                window_start_s=ist_to_seconds(w_start_s),
                window_end_s=ist_to_seconds(w_end_s),
                payment=payment,  # type: ignore[arg-type]
                address_type=atype,  # type: ignore[arg-type]
                address_complete=address_complete,
                prior_attempts=prior_attempts,
                prior_failures=prior_failures,
                preferred_slot=preferred_slot,  # type: ignore[arg-type]
            )
        )

    return orders


def generate_stress_orders(seed: int = FIXTURE_SEED) -> list[Order]:
    """Generate a stress fixture with excess demand, overweight parcel, and tight incompatible windows."""
    rng = np.random.default_rng(seed + 100)
    orders = generate_demo_orders(seed=seed)

    # Add 25 heavy/tight orders including an overweight parcel (16,500 g > 15,000 g) and narrow 10-min windows
    extra: list[Order] = []
    for i in range(1, 26):
        eid, lat, lon, atype = _ENTRANCES[i % len(_ENTRANCES)]
        if i == 1:
            weight_g = 16500  # Overweight for a 15 kg rider
            w_start, w_end = "10:00", "14:00"
        elif i <= 6:
            weight_g = 2400
            w_start, w_end = "09:05", "09:15"  # Tight early burst exceeding 4 riders at once
        else:
            weight_g = int(rng.integers(12, 26)) * 100
            w_start, w_end = "17:40", "17:55"  # Tight end-of-shift burst that cannot return by 18:00
        extra.append(
            Order(
                order_id=f"S{200 + i}",
                date=DEMO_PLANNING_DATE,
                entrance_id=eid,
                lat=lat,
                lon=lon,
                weight_g=weight_g,
                window_start_s=ist_to_seconds(w_start),
                window_end_s=ist_to_seconds(w_end),
                payment="COD" if i % 2 == 0 else "prepaid",
                address_type=atype,  # type: ignore[arg-type]
                address_complete=1 if i % 3 else 0,
                prior_attempts=2,
                prior_failures=1 if i % 2 == 0 else 0,
                preferred_slot="evening" if atype == "home" else "afternoon",
            )
        )
    return orders + extra


def generate_historical_attempts(
    seed: int = FIXTURE_SEED,
    days: int = HISTORY_DAYS,
    attempts_per_day: int = ATTEMPTS_PER_DAY,
    end_date_exclusive: str = DEMO_PLANNING_DATE,
    base_logit: float = -1.75,
) -> pd.DataFrame:
    """Generate 90 days of synthetic first-attempt history strictly before the planning date.

    Includes chronological per-customer prior_attempts/prior_failures derived strictly before each row,
    and ~4% pre-dispatch cancellations / unknown outcomes excluded from supervised training.
    Hidden probabilities are never returned as model features.
    """
    rng = np.random.default_rng(seed)
    plan_date = dt.date.fromisoformat(end_date_exclusive)
    start_date = plan_date - dt.timedelta(days=days)

    num_customers = 1600
    cust_home_pref = rng.choice(
        ["evening", "morning", "afternoon", "unknown"],
        size=num_customers,
        p=[0.50, 0.22, 0.16, 0.12],
    )
    cust_office_pref = rng.choice(
        ["morning", "afternoon", "evening", "unknown"],
        size=num_customers,
        p=[0.44, 0.42, 0.04, 0.10],
    )
    cust_address_type = rng.choice(["home", "office"], size=num_customers, p=[0.70, 0.30])
    cust_base_cod_prob = rng.uniform(0.20, 0.65, size=num_customers)
    cust_addr_complete = rng.choice([0, 1], size=num_customers, p=[0.13, 0.87])
    cust_latent_propensity = rng.normal(0.0, 0.35, size=num_customers)

    # Track strictly chronological completed prior physical attempts per customer
    cust_attempts = np.zeros(num_customers, dtype=int)
    cust_failures = np.zeros(num_customers, dtype=int)

    rows: list[dict[str, Any]] = []
    attempt_seq = 1

    for day_offset in range(days):
        cur_date = start_date + dt.timedelta(days=day_offset)
        weekday = cur_date.weekday()  # 0=Mon .. 6=Sun
        is_weekend = 1 if weekday >= 5 else 0

        # Sample random attempt minutes within 09:05 - 17:55 IST and sort chronologically within day
        attempt_minutes = np.sort(rng.integers(9 * 60 + 5, 17 * 60 + 55, size=attempts_per_day))

        for m_idx, minute_of_day in enumerate(attempt_minutes):
            cid = int(rng.integers(0, num_customers))
            atype = str(cust_address_type[cid])
            pref = str(cust_home_pref[cid] if atype == "home" else cust_office_pref[cid])
            addr_complete = int(cust_addr_complete[cid])
            payment = "COD" if rng.random() < cust_base_cod_prob[cid] else "prepaid"

            sec_of_day = int(minute_of_day) * 60 + int(rng.integers(0, 60))
            hh = sec_of_day // 3600
            mm = (sec_of_day % 3600) // 60
            ss = sec_of_day % 60
            ts_str = f"{cur_date.isoformat()}T{hh:02d}:{mm:02d}:{ss:02d}+05:30"
            slot = slot_for_time(sec_of_day)

            # Strictly prior counts before this timestamp
            prior_att = int(cust_attempts[cid])
            prior_fail = int(cust_failures[cid])

            # Check for cancellation before dispatch or unknown outcome (~4%)
            status_draw = rng.random()
            if status_draw < 0.025:
                outcome_status = "cancelled_before_dispatch"
                failed_val: Any = ""
            elif status_draw < 0.042:
                outcome_status = "unknown"
                failed_val = ""
            else:
                outcome_status = "completed"
                # Documented latent log-odds process (never exported as feature)
                logit = base_logit
                if payment == "COD":
                    logit += 0.55
                if addr_complete == 0:
                    logit += 0.85
                if atype == "home":
                    if slot == "afternoon":
                        logit += 0.70
                    elif slot == "morning":
                        logit += 0.25
                    elif slot == "evening":
                        logit -= 0.45
                else:  # office
                    if slot == "evening":
                        logit += 1.25
                    elif slot == "morning":
                        logit -= 0.35
                    elif slot == "afternoon":
                        logit -= 0.25

                if pref != "unknown" and pref != slot:
                    logit += 0.90
                elif pref != "unknown" and pref == slot:
                    logit -= 0.30

                if is_weekend:
                    logit += 0.80 if atype == "office" else -0.20

                if prior_att > 0:
                    hist_rate = prior_fail / prior_att
                    logit += 1.15 * (hist_rate - 0.22)

                logit += float(cust_latent_propensity[cid])
                prob = 1.0 / (1.0 + math.exp(-logit))
                failed = int(rng.random() < prob)
                failed_val = failed

                # Update customer history AFTER current attempt outcome is realised
                cust_attempts[cid] += 1
                cust_failures[cid] += failed

            rows.append(
                {
                    "attempt_id": f"HIST_{attempt_seq:06d}",
                    "customer_id": f"CUST_{cid + 1:04d}",
                    "attempt_timestamp": ts_str,
                    "date": cur_date.isoformat(),
                    "proposed_slot": slot,
                    "weekday": cur_date.strftime("%A"),
                    "address_type": atype,
                    "address_complete": addr_complete,
                    "payment": payment,
                    "prior_attempts": prior_att,
                    "prior_failures": prior_fail,
                    "preferred_slot": "" if pref == "unknown" else pref,
                    "outcome_status": outcome_status,
                    "failed_first_attempt": failed_val,
                }
            )
            attempt_seq += 1

    return pd.DataFrame(rows)


SUPPORTED_FAILURE_PREVALENCES: tuple[float, ...] = (0.10, 0.15, 0.20, 0.30, 0.40)


def generate_historical_attempts_for_prevalence(
    target_prevalence: float,
    seed: int = FIXTURE_SEED,
    days: int = HISTORY_DAYS,
    attempts_per_day: int = ATTEMPTS_PER_DAY,
    end_date_exclusive: str = DEMO_PLANNING_DATE,
) -> tuple[pd.DataFrame, dict[str, float]]:
    """Calibrate the synthetic logistic intercept via bisection so completed first-attempt
    failure prevalence matches target_prevalence (e.g. 0.10, 0.15, 0.20, 0.30, 0.40)
    while preserving all structural slot, payment, address, and history effects.
    """
    if not (0.02 <= target_prevalence <= 0.80):
        raise ValueError("target_prevalence must be between 0.02 and 0.80.")

    lo, hi = -5.5, 1.0
    best_df: pd.DataFrame | None = None
    best_diff = 999.0
    best_logit = -1.75
    best_prev = 0.0

    for _ in range(18):
        mid = 0.5 * (lo + hi)
        df = generate_historical_attempts(
            seed=seed,
            days=days,
            attempts_per_day=attempts_per_day,
            end_date_exclusive=end_date_exclusive,
            base_logit=mid,
        )
        completed = df[df["outcome_status"] == "completed"]
        prev = float(pd.to_numeric(completed["failed_first_attempt"]).mean())
        diff = abs(prev - target_prevalence)
        if diff < best_diff:
            best_diff = diff
            best_df = df
            best_logit = mid
            best_prev = prev
        if diff < 0.002:
            break
        if prev < target_prevalence:
            lo = mid
        else:
            hi = mid

    assert best_df is not None
    return best_df, {
        "target_prevalence": float(target_prevalence),
        "achieved_prevalence": float(best_prev),
        "calibrated_base_logit": float(best_logit),
    }


def calibrate_orders_for_prevalence(
    orders: list[Order],
    target_prevalence: float | None,
    seed: int = FIXTURE_SEED,
) -> list[Order]:
    """Scale synthetic prior failure counts consistently when evaluating a target prevalence scenario."""
    if target_prevalence is None:
        return orders
    from dataclasses import replace

    rng = np.random.default_rng(seed + int(round(target_prevalence * 1000)))
    out: list[Order] = []
    for o in orders:
        if o.prior_attempts <= 0:
            out.append(o)
            continue
        p = target_prevalence * (1.25 if o.payment == "COD" else 0.78)
        p = max(0.02, min(0.85, p))
        new_fails = int(rng.binomial(o.prior_attempts, p))
        out.append(replace(o, prior_failures=new_fails))
    return out


def malformed_csv_examples() -> dict[str, str]:
    """Return distinct malformed CSV snippets kept separate from valid orders."""
    header = (
        "order_id,date,entrance_id,lat,lon,weight_g,window_start,window_end,"
        "payment,address_type,address_complete,prior_attempts,prior_failures,preferred_slot\n"
    )
    return {
        "duplicate_id.csv": (
            header
            + "M101,2026-12-15,E17,12.9121,77.6446,800,14:00,18:00,COD,home,1,2,1,evening\n"
            + "M101,2026-12-15,E18,12.9278,77.6224,600,10:00,14:00,prepaid,office,1,1,0,morning\n"
        ),
        "conflicting_entrance.csv": (
            header
            + "M201,2026-12-15,E17,12.9121,77.6446,800,14:00,18:00,COD,home,1,1,0,evening\n"
            + "M202,2026-12-15,E17,12.9310,77.6210,600,15:00,18:00,prepaid,home,1,0,0,afternoon\n"
        ),
        "invalid_windows.csv": (
            header
            + "M301,2026-12-15,E17,12.9121,77.6446,800,22:00,02:00,COD,home,1,1,0,evening\n"
        ),
        "bad_categories_weights.csv": (
            header
            + "M401,2026-12-15,E17,12.9121,77.6446,-50,14:00,18:00,crypto,villa,2,1,3,midnight\n"
        ),
    }


def write_demo_data_files(base_dir: Path) -> None:
    """Write reproducible demo, template, stress, 3-parcel, malformed, and history files to disk."""
    demo_dir = base_dir / "data" / "demo"
    malformed_dir = demo_dir / "malformed_examples"
    demo_dir.mkdir(parents=True, exist_ok=True)
    malformed_dir.mkdir(parents=True, exist_ok=True)

    (demo_dir / "orders_template.csv").write_bytes(template_csv_bytes())
    (demo_dir / "demo_orders.csv").write_bytes(orders_to_csv_bytes(generate_demo_orders()))
    (demo_dir / "stress_orders.csv").write_bytes(orders_to_csv_bytes(generate_stress_orders()))
    (demo_dir / "three_parcel_fixture.csv").write_bytes(orders_to_csv_bytes(three_parcel_fixture_orders()))

    hist_df = generate_historical_attempts()
    (demo_dir / "historical_attempts.csv").write_bytes(dataframe_to_safe_csv_bytes(hist_df))

    for fname, content in malformed_csv_examples().items():
        (malformed_dir / fname).write_text(content, encoding="utf-8")

    # Sanity-check generated valid files pass parser cleanly
    for fname in ("orders_template.csv", "demo_orders.csv", "stress_orders.csv", "three_parcel_fixture.csv"):
        parsed, errs = parse_orders_csv_text((demo_dir / fname).read_text(encoding="utf-8"))
        if errs or not parsed:
            raise RuntimeError(f"Generated fixture {fname} failed validation: {errs}")

