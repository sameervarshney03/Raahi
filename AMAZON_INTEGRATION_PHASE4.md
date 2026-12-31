# Amazon integration — Phase 4: observed failure-risk research

## Scope
Keep the original synthetic slot model for simulation and route optimization. Train
a separate parcel failure-screening model from historical Amazon Last Mile Routing
Research Challenge 2021 records (2018, five US cities), using only observed fields.
This is retrospective research, not live production risk, Indian validation, or
a causal estimate of what changing delivery slots will accomplish. The Bengaluru
and Bengaluru-inspired scenarios remain explicitly synthetic.

## Training and validation
Source: Phase 2 augmented SQLite database, opened read-only. Synthetic columns,
IDs, station, coordinates, actual route sequence/departure, scan outcome and other
post-outcome information are excluded from predictors. Features: parcel volume,
longest dimension, missing-volume indicator, planned service time, time-window
presence and duration, city and weekday. Target: first recorded attempt failure
within the recorded route, not lifetime first attempt. The primary cohort is
restricted to exportable and internally consistent labeled observations.
1,454,307 parcels and 9,497 failures were eligible. Metadata conflicts (1,400
labeled failures), four anomalous and 32 rejected records are excluded.

| Split | 2018 dates | Parcels | Failures | Routes |
|---|---|---:|---:|---:|
| Train | Jul 19–Aug 6 | 751,922 | 5,164 | 3,097 |
| Tune | Aug 7–8 | 106,471 | 541 | 448 |
| Calibrate | Aug 9–10 | 100,152 | 659 | 431 |
| Test | Aug 11–26 | 495,762 | 3,133 | 2,136 |

Splits are chronological and route-disjoint. All five cities appear in test,
but the last date block contains only Los Angeles and Seattle. Class-weighted
logistic regression and histogram gradient boosting were compared on tuning-set
average precision; the selected model was sigmoid-calibrated on the calibration
split. The review cutoff (calibration 95th percentile, approximately 2.476%)
was fixed before evaluating test. Baselines use only training-set global and
city-specific failure rates. The report includes 300 route-cluster bootstrap
replicates, per-city scores and calibration bands.

## Held-out findings
- Failure prevalence and constant-prior AP: 0.632%; city-prior AP: 0.715%;
  selected model AP: 3.385% (5.36x constant, 4.73x city).
- ROC AUC: 0.7742 versus 0.5511 city prior. Brier: 0.006206 versus 0.006279;
  absolute improvement 0.000073, route-cluster 95% CI 0.0000622–0.0000865.
- At the fixed review threshold: 20,614 parcels flagged (4.16% of test),
  736 actual failures captured (23.49% recall, 3.57% precision).
  19,878 false positives; 2,397 missed failures. Review lift: 5.65x random.
  Do not interpret this lift as failure prevention, savings, or accuracy.
- Including 446 metadata-conflicted labeled holdout failures gives AP 3.592%,
  AUC 0.7708 and recall 22.72%, with failure prevalence 0.721%.
- Removing planned service duration gives AP 2.242%, AUC 0.6478, Brier 0.006247.
- No direct comparison with the synthetic slot model is valid: Amazon records
  lack its required observed customer/behavioral variables and slot responses.
- Retrospective sample-screening is subject to selection on label/metadata
  quality. It is not a deployment-ready prediction system.

## Run locally
From repository root, with the Phase 2 data path and dependencies configured:

    python scripts/train_amazon_risk.py --db PATH_TO_AMAZON_AUGMENTED_SQLITE --out NEW_OUTPUT_DIRECTORY

Set the environment variables (absolute paths) before starting the backend:

    $env:RAAHI_REGIONAL_DATA_DIR = "PATH_TO_PHASE2_HANDOFF_DATA"
    $env:RAAHI_AMAZON_RISK_DIR = "PATH_TO_PHASE4_OUTPUT"
    python -m uvicorn backend.main:app --host 127.0.0.1 --port 8000

Follow the Phase 3 guide to launch the frontend. Open Benchmarks for evaluation
and Risk for exact matching historical sample screening. Austin, Boston,
Chicago and Los Angeles samples are test data; Seattle is calibration data.
No observed screening is offered in Bengaluru. The API reads validated JSON
only; the trusted locally trained joblib is for offline research, not deserialized
by the web server. Keep raw data and artifacts private and respect source license.
Public demo mode disables these optional local data sources.

## Verification
Targeted Python tests: 8 passed (five Amazon risk and three regional tests).
All seven scenario API checks passed; trained artifact SHA-256 and reloaded
predictions matched all 774 saved scores. Typecheck, lint and production build
passed. Full regression and manual browser verification are not confirmed for
Phase 4. Phase 3 had 183 passing Python tests.
