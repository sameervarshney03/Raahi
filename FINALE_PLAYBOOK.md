# Raahi — Grand Finale Playbook (Phase 6)

## Before the event: run the local fallback

Use the original repository https://github.com/sameervarshney03/Raahi.
The Phase 6 branch extends the original main commit 13ce951 and includes
Phases 3–6. No data or private credentials are included in the Git bundle.

Extract the Phase 2 handoff ZIP and the Phase 4 and 5 artifact ZIPs into
private local directories. The regional directory must be the extracted
Phase 2 **data** directory; the risk and routing directories are the roots
containing their corresponding evaluation JSON files. The offline demo does
not need the full SQLite research dataset, raw matrices or model retraining.

Install pinned Python packages from requirements.txt in a virtual environment
and run npm ci from frontend while online before travelling. Use compatible
Python/Node versions already used on the team laptops. Run from the repo root:

    python scripts/run_finale.py --regional "PATH_TO_PHASE2/data" --risk "PATH_TO_PHASE4" --routing "PATH_TO_PHASE5" --warm

For the current workspace, the verified data directories are:

    python scripts/run_finale.py --regional ../amazon-phase2/data --risk ../amazon-phase4/final --routing ../amazon-phase5 --run-dir ../amazon-phase6

If needed, include the workspace's locally installed pinned packages via
PowerShell: $env:PYTHONPATH="$pwd/.phase3-deps;$pwd".
The supervised launcher checks files, ports, seven scenario availability,
health and both evaluation endpoints before reporting READY. It binds two
servers to 127.0.0.1 (8000 and 3000), creates a fresh isolated database, disables
GPS, external OSRM, map tiles and Next telemetry. Keep the terminal open.
Ctrl+C stops both child processes; logs and demo DB remain in its unique
run directory. Use http://127.0.0.1:3000. Do not expose this private research
instance publicly or use it with real customer data. The schematic map shows
geometry but is not a verified road network.

Optional --production builds a separate local-only production frontend.
The HTTPS requirement on public deployment remains enforced. This production
mode still needs a full successful build and rehearsal on the finale laptop;
dev mode is the verified fallback.

## Five-minute live demonstration (adapt to the actual time allowed)

| Time | Speaker action | Message |
|---|---|---|
| 0:00–0:35 | Start on Overview, Bengaluru Seed 42 | Delivery failure, repeated stops and inefficient routes cost time and resources. Raahi helps dispatchers make better planning decisions. |
| 0:35–1:20 | Route Planner: Plan A vs D; select a rider and visit | Priority, capacity, time windows, entrance consolidation and slot risk combine in an explainable plan. This is the synthetic Indian simulation. |
| 1:20–2:10 | Benchmarks -> Historical routing | Same 11 valid route sequences and same supplied travel matrix: 9.66% less estimated driving time vs recorded order and 13.38% vs nearest neighbour. Explain why this is not measured operating savings. |
| 2:10–2:55 | Benchmarks -> Observed ML risk | 1.45 million eligible records, separate chronological holdout; AUC 0.774 and 5.65x review lift, not accuracy or prevented failures. |
| 2:55–3:35 | Switch to Austin, wait for optimized plan; open Risk | Show actual historical sample attributes, synthetic operational fields, 156 parcels, retrospective screening. Slot model and observed model are separate. |
| 3:35–4:35 | Return Bengaluru; Live Operations; use scripted demo disruption and recovery | Simulate a rider breakdown, inspect proposed revision and accept only after checking feasibility, unassigned stops and costs. |
| 4:35–5:00 | End on Benchmarks or Overview | Research-backed prototype, offline resilience, transparent cost assumptions. Next step: Indian delivery partner pilot with consent, field validation and measured outcomes. |

The advanced navigation includes Benchmarks & ML. The Benchmark page has
direct section links. Use the preflight and warmup first; do not start
large retraining/builds during judging. If switching stalls, show the verified
benchmark and original Bengaluru simulation instead. Never use screenshots as
if they were live output. Keep a separate labeled backup recording if required.

## Architecture in 30 seconds

Next.js/React dispatcher, rider and customer screens call FastAPI REST APIs.
SQLite stores isolated dispatch batches and live simulation state. CSV
validation, travel matrices, grouping and PyVRP solve capacity/time-window
constrained planning; independent replay checks coverage, timing and feasibility.
Synthetic slot-dependent risk feeds the original risk-aware optimization.
A distinct observed-feature Amazon classifier is trained offline; the web app
loads validated JSON evaluation and retrospective sample scores, not pickle.
The matched historical routing benchmark reuses the solver in a single-vehicle
travel-only subproblem and serves aggregate JSON. Neither research result is
presented as actual Amazon operations or guaranteed Indian savings.

## Evidence card (memorize precise claims)

| Claim | Evidence and qualification |
|---|---|
| 1,454,307 eligible records | Historical 2018 Amazon Last Mile Routing Research Challenge 2021; 1,454,307 eligible parcel observations, 9,497 recorded failures; five US cities. |
| 495,762 test observations | Chronological route-disjoint holdout, 3,133 failures; selected balanced histogram gradient boosting, separate sigmoid calibration. |
| 0.774 ROC-AUC / 3.38% AP | Rare failure prevalence 0.632%; city-prior AP 0.715%. AP 4.73x city baseline, 5.36x constant baseline. Not accuracy. |
| 5.65x screening lift | 20,614 flagged (4.16%), 736 failures captured (23.49% recall); precision 3.57%, 19,878 false positives and 2,397 missed. Retrospective advisory review, not prevention. |
| 9.66% / 13.38% | Driving-time reduction versus recorded / nearest-neighbour on 11 complete matched routes (1,746 stops, 2,674 entries). All 13 source routes investigated; two excluded because of duplicate parcel IDs. Fixed vehicle, stops, depot return, source directed times; service/windows/capacity relaxed. |
| 9.29% / 2.00% | Driving/total planned elapsed time reduction on 10 mutually feasible recorded-vs-Raahi routes with planned service and conservative windows; actual capacity/shift not validated. |
| 1.70 s at 192 stops | Median local solver timing, three runs, all complete. Not server SLA. |
| India | Original Bengaluru synthetic fixture and Amazon-informed synthetic Bengaluru fixture. No Indian real-world validation claimed. |

## Likely judge questions and defensible answers

**Why Amazon data if your target is India?**
We could not obtain the needed paired Indian history and customer attributes
within the event schedule. Public research data gives real historical
operational attributes for a limited research test; Indian workflows are
simulated. We want a consent-based Indian pilot before making deployment claims.

**Is the whole dataset real?**
No. We preserve identifiable provenance: original Amazon observed fields,
generated customer preferences/payment/weights and operational assumptions,
and separate Indian synthetic scenarios. The observed risk model excludes
synthetic predictors, identifiers, and outcome/post-outcome fields.

**Why not replace the original slot model?**
The Amazon data cannot establish how changing delivery slots changes
customer availability. The original risk-aware optimization uses a synthetic
slot model; the observed model scores historical failure risk only. This is
an intentional distinction rather than combining incompatible predictions.

**Why is precision low despite 0.774 AUC?**
Failure prevalence is only 0.632%. AUC describes ranking, not certainty.
We use a calibrated advisory review threshold and show false positives,
recall and lift. Only a prospective pilot can measure decision benefit.

**Is 9.66% a proven business saving?**
No. This is a controlled estimated-driving-time comparison under relaxed
constraints using historical source matrices. In the stricter sensitivity
total modeled elapsed time fell only 2.00%. The business calculator uses
editable assumptions, not actual Amazon finance/fuel data.

**Why only 11 routes?**
Only 13 matching local matrices were available. Two sources contain duplicate
parcel IDs, invalidating independent replay. Exclusion was based on data
quality, not improvement. The research cohort is not representative of all
Amazon routes, and no Austin matrix was available for this experiment.

**What is original?**
The integrated dispatch workflow: compatible entrances, capacity and
delivery-window constrained route optimization, explainable simulation slot
risk, data validation, auditable cost ledger and live disruption recovery.
PyVRP and other open-source components are acknowledged; the contribution
is orchestration, domain constraints, integration, and evaluation.

**What would you do next in a real pilot?**
Obtain consented, anonymized Indian records; define a baseline; collect route
travel, delivery outcomes and true costs; validate on future time periods;
measure a controlled intervention and monitor false positives/fairness.
Use real road matrices and measured fuel/shift parameters when available.
Do not claim revenue, customer adoption or operational savings from simulation.

## Git synchronization
Remote main remained 13ce951 during the Phase 6 read-only check; previous write
credentials/permissions did not permit push. Use the verified Git bundle on
a laptop with authenticated contributor rights. From a clone containing the
base commit, run:

    git bundle verify "PATH_TO/Raahi_Phase6.bundle"
    git fetch "PATH_TO/Raahi_Phase6.bundle" feature/finale-readiness-phase6:feature/finale-readiness-phase6
    git switch feature/finale-readiness-phase6
    git push -u origin feature/finale-readiness-phase6

Review changes with the team before any merge to main. Do not push Amazon
raw data, private sidecars, credentials or runtime databases. Use the
local-only mode for judging. Source dataset license: CC BY-NC 4.0.

## Phase 6 verification status
- 184 distinct Python tests passed across bounded local regression batches;
  9 CSV-upload/data-audit tests in the remaining batch are not confirmed
  (session result collection blocked by a security check for unexpected
  external execution telemetry; no telemetry authorized).
- All seven real local regional fixtures passed backend replay/coverage:
  Austin 156, Boston 151, Chicago 163, Los Angeles 150, Seattle 154,
  Bengaluru-inspired 60, Bengaluru original 60. All Plan D complete/feasible,
  source screening counts equal each of the five US sample counts; no observed
  screening in Bengaluru. Source data and models unchanged.
- Live browser: Benchmarks rendered actual Phase 4/5 evidence; changing
  fuel economy 8 to 16 km/L changed modeled fuel 3.2 to 1.6 L and modeled
  emissions 7.3 to 3.7 kg. Offline Route Planner rendered Bengaluru
  60/60 parcels and 24 visits. Supervised launcher preflight received HTTP
  200 from both servers and both research evidence endpoints.
- Temporary local server connections ended before browser city switching,
  full live-disruption/customer/rider rehearsal and mobile verification
  completed. API/regression validation does not replace that rehearsal.
- Final TypeScript and ESLint passed. Local production build not rerun to
  completion in Phase 6; use the verified dev launcher. Public deployment
  and push pending; no changes were made to remote main.
