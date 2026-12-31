"""Tests for observed-risk features and exact-sample evidence isolation."""
from dataclasses import replace
import json

import numpy as np
import pandas as pd
from fastapi.testclient import TestClient

from backend.main import create_app
from raahi.amazon_risk import FEATURES, observed_features, split_for_date
from raahi.amazon_evidence import amazon_evidence
from raahi.fixtures import three_parcel_fixture_orders
from raahi.models import ScenarioSettings


def test_observed_feature_allowlist_and_invariance():
    rows = pd.DataFrame([dict(city="Austin", local_date="2018-08-12",
        depth_cm=10, height_cm=20, width_cm=30, volume_cm3=6000,
        planned_service_seconds=45, window_hours=4, first_observed_failure=0,
        payment="COD", order_id="private", sequence_rank=20, prior_failures=5)])
    a = observed_features(rows)
    rows.loc[0,["first_observed_failure","payment","order_id","sequence_rank","prior_failures"]] = [1,"prepaid","different",999,0]
    assert np.array_equal(a, observed_features(rows))
    assert a.shape == (1,len(FEATURES))
    assert all(not any(s in f for s in ["payment","failure","rank","attempt","order_id","route_id"]) for f in FEATURES)


def test_missing_windows_and_features_are_finite():
    row = dict(city="Seattle", local_date="2018-08-10",depth_cm=0,height_cm=np.nan,
               width_cm=0, volume_cm3=np.nan, planned_service_seconds=np.nan, window_hours=np.nan)
    result = observed_features(pd.DataFrame([row]))
    assert np.isfinite(result).all()
    assert result[0,FEATURES.index("has_window")]==0
    assert result[0,FEATURES.index("volume_missing")]==1


def test_temporal_boundaries():
    assert [split_for_date(d) for d in ["2018-08-06","2018-08-07","2018-08-09","2018-08-11"]]==["train","tuning","calibration","test"]


def _write_artifacts(tmp_path, orders, eligible=True):
    # Valid but entirely fabricated research metadata for testing the schema gate.
    metric = {"n": 3, "failures": 1, "prevalence": 1/3, "average_precision": .6,
              "roc_auc": .7, "brier": .2, "log_loss": .5, "mean_score": .3}
    report={"schema_version":1,"model_version":"test-model", "dataset":"fictional test",
            "selected_model":"test", "source_candidate_count":3,"source_failures":1,
            "split_counts":{},"test":{k:metric for k in ("global_prior","city_prior","selected_model")},
            "by_city":{"Austin":{"model":metric,"city_prior":metric}},
            "threshold":.02,"screening_status":"research_only" if eligible else "benchmark_only",
            "screening_eligible":eligible,"notes":[],"calibration_bands":[],
            "sensitivity":{"excluded_metadata_conflicts":0,"holdout_conflicts":0,"holdout_with_conflicts":metric}}
    (tmp_path/"amazon_risk_evaluation.json").write_text(json.dumps(report),encoding="utf8")
    side={"schema_version":1,"model_version":"test-model","samples":{"Austin":{
        "date":orders[0].date,"split":"test","total":len(orders),
        "unavailable_ids":[orders[-1].order_id],
        "rows":[{"order_id":o.order_id,"probability":p,"review":False}
                for o,p in zip(orders[:-1],[.03,.01])]}}}
    (tmp_path/"amazon_sample_screening.json").write_text(json.dumps(side),encoding="utf8")


def test_evidence_exact_match_and_fail_closed(monkeypatch,tmp_path):
    orders=three_parcel_fixture_orders()
    settings=ScenarioSettings(region_id="austin",city="Austin",timezone="America/Chicago")
    monkeypatch.setenv("RAAHI_AMAZON_RISK_DIR",str(tmp_path))
    monkeypatch.setenv("RAAHI_PUBLIC_DEMO","0")
    _write_artifacts(tmp_path,orders)
    result=amazon_evidence(settings,orders,"active")
    assert result["available"] and result["screening"]["unavailable"]==1
    assert result["screening"]["rows"][0]["review"] is True # recomputed by threshold
    assert amazon_evidence(settings,[replace(orders[0],order_id="different"),*orders[1:]],"active")["screening"] is None
    assert amazon_evidence(ScenarioSettings(),orders,"blr")["screening"] is None
    _write_artifacts(tmp_path,orders,eligible=False)
    assert amazon_evidence(settings,orders,"active")["screening"] is None
    monkeypatch.setenv("RAAHI_PUBLIC_DEMO","1")
    assert amazon_evidence(settings,orders,"active")["available"] is False


def test_api_without_configuration(monkeypatch,tmp_path):
    monkeypatch.delenv("RAAHI_AMAZON_RISK_DIR",raising=False)
    with TestClient(create_app(tmp_path/"test.sqlite")) as client:
        initial=client.get("/api/v1/health").json()
        r=client.get("/api/v1/risk/amazon-evidence")
        assert r.status_code==200
        assert r.json()["available"] is False and r.json()["batch_id"]==initial["active_batch_id"]
        assert client.get("/api/v1/risk/predictions").status_code==200
