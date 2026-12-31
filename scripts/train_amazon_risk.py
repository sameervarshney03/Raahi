"""Train/evaluate Amazon retrospective first-observed failure screening locally.

Usage: python scripts/train_amazon_risk.py --db ... --out ...
Outputs are research artifacts; no customer fields, timestamps of attempts, or
post-outcome route characteristics are used in fitting. Never load untrusted pickle files.
"""
from __future__ import annotations
import argparse
import hashlib
import json
import math
import os
from pathlib import Path
import sqlite3
import sys
import time
import joblib
import numpy as np
import pandas as pd
import sklearn
from sklearn.ensemble import HistGradientBoostingClassifier
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import average_precision_score, roc_auc_score, brier_score_loss, log_loss
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler
from threadpoolctl import threadpool_limits

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from raahi.amazon_risk import (CITIES, FEATURES, FEATURE_SQL, SPLIT_ENDS, SPLITS,
                              observed_features, split_for_date, calibrated_prob)

FROM = """FROM packages p JOIN routes r USING(route_id)
JOIN outcome_labels l USING(route_id,package_id)"""
ELIGIBLE = """l.label IS NOT NULL AND p.metadata_consistent=1
AND l.quality IN ('single_observed','consistent_retry')"""


def open_db(path):
    return sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)


def read_data(conn, where):
    query = f"SELECT p.route_id,{FEATURE_SQL},l.label {FROM} WHERE {where}"
    xs, ys, routes, dates, cities = [], [], [], [], []
    for frame in pd.read_sql_query(query, conn, chunksize=100_000):
        xs.append(observed_features(frame))
        ys.append(frame["label"].to_numpy(dtype=np.uint8))
        routes.append(frame["route_id"].to_numpy())
        dates.append(frame["local_date"].to_numpy())
        cities.append(frame["city"].to_numpy())
    return (np.concatenate(xs), np.concatenate(ys), np.concatenate(routes),
            np.concatenate(dates), np.concatenate(cities))


def metrics(y, score, threshold=None):
    out = dict(n=int(len(y)), failures=int(y.sum()), prevalence=float(y.mean()),
               average_precision=float(average_precision_score(y, score)) if y.any() else None,
               roc_auc=float(roc_auc_score(y, score)) if len(np.unique(y)) == 2 else None,
               brier=float(brier_score_loss(y, score)), log_loss=float(log_loss(y, score, labels=[0,1])),
               mean_score=float(score.mean()))
    if threshold is not None:
        mask = score >= threshold
        tp = int(y[mask].sum())
        n = int(mask.sum())
        out["review"] = dict(threshold=float(threshold), reviewed=n, review_pct=n/len(y),
                             true_positives=tp, false_positives=n-tp,
                             precision=tp/n if n else None, recall=tp/int(y.sum()) if y.any() else None,
                             lift=(tp/n)/y.mean() if n and y.any() else None)
    return out


def calibration_bands(y, scores):
    cuts = np.unique(np.quantile(scores, np.linspace(0,1,11)))
    idx = np.searchsorted(cuts[1:-1], scores, side="right")
    return [dict(band=int(i)+1,n=int((idx==i).sum()),mean_predicted=float(scores[idx==i].mean()),
                 observed_rate=float(y[idx==i].mean()))
            for i in np.unique(idx)]


def group_ci(y, score, baseline, route, threshold):
    # Bootstrap complete route clusters, not independent packages.
    _, group = np.unique(route, return_inverse=True)
    n = np.bincount(group)
    reviewed = np.bincount(group, weights=score>=threshold)
    tp = np.bincount(group, weights=(score>=threshold)*y)
    failures = np.bincount(group, weights=y)
    diff = np.bincount(group, weights=(baseline-y)**2-(score-y)**2)
    gen = np.random.default_rng(42)
    samples = []
    for _ in range(300):
        ix = gen.integers(0,len(n),len(n))
        N, rev, pos, fail = n[ix].sum(), reviewed[ix].sum(), tp[ix].sum(), failures[ix].sum()
        samples.append((diff[ix].sum()/N, pos/rev if rev else np.nan, pos/fail if fail else np.nan))
    a = np.asarray(samples)
    return {key:[float(x) for x in np.nanquantile(a[:,i],[.025,.975])]
            for i,key in enumerate(("brier_improvement_over_city_prior","review_precision","review_recall"))}


def city_prior(y, cities):
    prior = float(y.mean())
    return prior, {c:float((y[cities==c].sum()+1000*prior)/((cities==c).sum()+1000)) for c in CITIES}


def city_scores(cities, priors):
    return np.array([priors[c] for c in cities])


def raw_score(model, X):
    return np.clip(model.predict_proba(X)[:,1],1e-7,1-1e-7)


def train(db, out):
    out.mkdir(parents=True, exist_ok=True)
    if (out/"amazon_risk_model.joblib").exists():
        raise FileExistsError("Choose a fresh output directory; existing artifact is preserved.")
    with open_db(db) as c:
        print("Extracting observed features and labels only...",flush=True)
        X,y,routes,dates,cities = read_data(c, ELIGIBLE)
        assert len(y)==1_454_307 and int(y.sum())==9497, (len(y),int(y.sum()))
        ix = np.searchsorted(np.asarray(SPLIT_ENDS), dates, side="right")
        route_sets = [set(routes[ix==i]) for i in range(4)]
        assert all(not (route_sets[i]&route_sets[j]) for i in range(4) for j in range(i+1,4))
        counts = {s:dict(start=str(dates[ix==i].min()),end=str(dates[ix==i].max()),n=int((ix==i).sum()),
                          failures=int(y[ix==i].sum()),routes=len(route_sets[i])) for i,s in enumerate(SPLITS)}
        print(json.dumps(counts),flush=True)
        train_idx,tune_idx,cal_idx,test_idx = [ix==i for i in range(4)]
        global_prior,priors = city_prior(y[train_idx],cities[train_idx])
        candidates = {
            "balanced_logistic": make_pipeline(StandardScaler(), LogisticRegression(
                class_weight="balanced",max_iter=200, random_state=42)),
            "balanced_hist_gradient_boosting": HistGradientBoostingClassifier(
                max_iter=90,max_leaf_nodes=15,min_samples_leaf=120,learning_rate=.08,
                l2_regularization=1.,class_weight="balanced",random_state=42,early_stopping=False)
        }
        tuning = {"global_prior":metrics(y[tune_idx],np.full(tune_idx.sum(),global_prior)),
                  "city_prior":metrics(y[tune_idx],city_scores(cities[tune_idx],priors))}
        for name, m in candidates.items():
            print("Fitting",name,flush=True)
            t=time.monotonic()
            m.fit(X[train_idx],y[train_idx])
            tuning[name]=metrics(y[tune_idx],raw_score(m,X[tune_idx]))
            tuning[name]["fit_seconds"]=round(time.monotonic()-t,2)
            print(name,tuning[name],flush=True)
        selected=max(candidates,key=lambda k:tuning[k]["average_precision"])
        model=candidates[selected]
        rawcal=raw_score(model,X[cal_idx]); logits=np.log(rawcal/(1-rawcal)).reshape(-1,1)
        # Platt calibration on untouched calibration dates at natural prevalence.
        calibrator=LogisticRegression(C=1e6,max_iter=200).fit(logits,y[cal_idx])
        cal_score=calibrated_prob(model,calibrator,X[cal_idx])
        threshold=float(np.quantile(cal_score,.95))
        Xt=X[test_idx]; yt=y[test_idx]; ct=cities[test_idx]; rt=routes[test_idx]
        test_score=calibrated_prob(model,calibrator,Xt)
        city_test=city_scores(ct,priors)
        test={
            "global_prior":metrics(yt,np.full(len(yt),global_prior)),
            "city_prior":metrics(yt,city_test),
            "selected_model":metrics(yt,test_score,threshold)
        }
        by_city={city:{"model":metrics(yt[ct==city],test_score[ct==city],threshold),
                       "city_prior":metrics(yt[ct==city],city_test[ct==city])} for city in CITIES if (ct==city).any()}
        # Sensitivity: add previously excluded metadata-conflicting but labelled retries.
        # Their retrospectively resolved attributes are uncertain, so they are never fitted.
        Xc,yc,rc,dc,cc=read_data(c,"l.label IS NOT NULL AND p.metadata_consistent=0")
        pc=calibrated_prob(model,calibrator,Xc)
        mh=dc>=SPLIT_ENDS[2]
        sensitivity=dict(excluded_metadata_conflicts=int(len(yc)),excluded_failures=int(yc.sum()),
                         holdout_conflicts=int(mh.sum()),holdout_conflict_failures=int(yc[mh].sum()),
                         holdout_with_conflicts=metrics(np.concatenate([yt,yc[mh]]),
                             np.concatenate([test_score,pc[mh]]),threshold))
        # Post-selection robustness audit only: remove the source planned service
        # field (known as planned seconds, but prospective collection not proven).
        # No model/threshold selection is changed based on this holdout sensitivity.
        print("Running planned-service ablation...",flush=True)
        keep=[i for i,name in enumerate(FEATURES) if name!="log_service_seconds"]
        from sklearn.base import clone
        ablated=clone(model).fit(X[train_idx][:,keep],y[train_idx])
        ac=raw_score(ablated,X[cal_idx][:,keep])
        acal=LogisticRegression(C=1e6,max_iter=200).fit(np.log(ac/(1-ac)).reshape(-1,1),y[cal_idx])
        ap=calibrated_prob(ablated,acal,X[cal_idx][:,keep])
        ath=float(np.quantile(ap,.95))
        ablation=metrics(yt,calibrated_prob(ablated,acal,Xt[:,keep]),ath)
        ci=group_ci(yt,test_score,city_test,rt,threshold)
        # Retrospective scores only; no labels included in the UI sidecar. Get all
        # records of the five exact phase-2 route samples, including no-score cases.
        manifest=json.loads((db.parent/"all_cities"/"manifest.json").read_text(encoding="utf8"))
        sample_scores={}
        for route in manifest["sample_routes"]:
            frame=pd.read_sql_query(f"""SELECT p.order_id,{FEATURE_SQL},p.metadata_consistent,l.quality
                {FROM} WHERE p.route_id=? AND p.exportable=1""",c,params=[route["route_id"]])
            ok=frame["metadata_consistent"].eq(1)&frame["quality"].isin(["single_observed","consistent_retry"])
            pred=calibrated_prob(model,calibrator,observed_features(frame[ok])) if ok.any() else []
            sample_scores[route["city"]]=dict(date=route["local_date"],split=split_for_date(route["local_date"]),
                rows=[dict(order_id=str(oid),probability=float(p),review=bool(p>=threshold))
                      for oid,p in zip(frame.loc[ok,"order_id"],pred)],
                unavailable=int((~ok).sum()),unavailable_ids=frame.loc[~ok,"order_id"].tolist(),total=int(len(frame)))
        better_ap=test["selected_model"]["average_precision"]>test["city_prior"]["average_precision"]
        better_brier=test["selected_model"]["brier"]<test["city_prior"]["brier"]
        eligible=bool(calibrator.coef_[0,0]>0 and better_ap and better_brier and ci["brier_improvement_over_city_prior"][0]>0)
        report=dict(schema_version=1,model_version="amazon-observed-v1-"+selected,
            dataset="Amazon Last Mile Routing Research Challenge 2021",
            feature_names=list(FEATURES),selected_model=selected,split_counts=counts,
            source_candidate_count=len(y),source_failures=int(y.sum()),
            train_global_prior=global_prior,train_city_priors=priors,tuning=tuning,
            tuning_note="Class-weighted candidates are uncalibrated in tuning; selection uses average precision only.",
            calibration=metrics(y[cal_idx],cal_score,threshold),calibration_slope=float(calibrator.coef_[0,0]),test=test,by_city=by_city,
            calibration_bands=calibration_bands(yt,test_score),route_cluster_bootstrap_95=ci,
            sensitivity=sensitivity,without_planned_service_sensitivity=ablation,threshold=threshold,screening_eligible=eligible,
            screening_status="research_only" if eligible else "benchmark_only",
            notes=["No synthetic fields, package IDs, coordinates, station IDs, route departure time, actual rank or scan outcomes as predictors.",
                   "Train/tuning/calibration/test are chronological and route-disjoint. Test covers all five cities; late dates only Los Angeles and Seattle.",
                   "First-observed attempt within recorded route; not lifetime first attempt. Conflicting metadata excluded from primary estimates; sensitivity is retrospective.",
                   "No delivery-slot response, causal benefit, calibrated US deployment performance, or Indian generalization established.",
                   "Compare with train-only constant and city priors; old synthetic model requires unobserved customer attributes so same-cohort comparison is not valid."],
            sklearn_version=sklearn.__version__)
        # Store fitted artifact locally only, with explicit schema and feature names.
        artifact={"model":model,"calibrator":calibrator,"feature_names":FEATURES,
                  "threshold":threshold,"model_version":report["model_version"]}
        file=out/"amazon_risk_model.joblib";joblib.dump(artifact,file,compress=3)
        report["artifact_sha256"]=hashlib.sha256(file.read_bytes()).hexdigest()
        (out/"amazon_risk_evaluation.json").write_text(json.dumps(report,indent=2,allow_nan=False),encoding="utf8")
        if eligible:
            (out/"amazon_sample_screening.json").write_text(json.dumps(
                dict(schema_version=1,model_version=report["model_version"],samples=sample_scores),indent=2,allow_nan=False),encoding="utf8")
        print("RESULT", json.dumps(dict(selected=selected,eligible=eligible,test=test,ci=ci,sensitivity=sensitivity)),flush=True)


if __name__=="__main__":
    p=argparse.ArgumentParser();p.add_argument("--db",type=Path,required=True);p.add_argument("--out",type=Path,required=True)
    a=p.parse_args()
    with threadpool_limits(limits=4):
        train(a.db,a.out)
