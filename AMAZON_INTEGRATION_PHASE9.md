# Priority 1 — Phase 9: Comprehensive testing and performance evaluation

Parent: Phase 8 commit 538ee0c. No Phase 10 work or new priority.

## Confirmed regional integration

Seven real fixture scenarios, 894 total orders, 49 plan configurations.
Each plan passed independent parcel conservation (no duplicates, missing or
double-counted unassigned parcels), cost reconciliation within rounding
tolerance, and capacity checks for feasible routes. Plan D was complete and
feasible in every scenario. Historical screening returned 774 exact-sample
scores for the five US scenarios and none for the two synthetic Bengaluru
scenarios. All scenarios exercised read endpoints, invalid region and stale
preview rejection, invalid traffic parameter rejection, traffic replan,
idempotent duplicate submission, proposal rejection and simulation reset.
Customer-token invalidation was checked across successive batches within
each of two isolated runs, not between the two separate processes.

| Region | Orders | Plan D solver ms | Load all plans ms | Traffic replan ms | Sampled process RSS MiB |
|---|---:|---:|---:|---:|---:|
| Bengaluru | 60 | 29.5 | 1364.83 | 73.01 | 175.6 |
| Bengaluru inspired | 60 | 37.1 | 1354.11 | 83.15 | 176.0 |
| Austin | 156 | 87.9 | 2373.12 | 738.14 | 184.6 |
| Boston | 151 | 78.6 | 2337.94 | 636.54 | 189.7 |
| Chicago | 163 | 80.8 | 2855.97 | 1068.14 | 189.5 |
| Los Angeles | 150 | 59.3 | 2071.21 | 295.61 | 183.4 |
| Seattle | 154 | 64.3 | 2132.84 | 450.85 | 187.8 |

Median all-plan load 2.13 s, maximum 2.86 s. Median traffic replan 451 ms,
maximum 1.07 s. Plan D solver time is only its reported solver runtime, not
full API round-trip. Sampled process RSS max 189.7 MiB, not peak allocation.
Measurements are single sequential local Windows runs using in-process
TestClient and offline routing. No throughput, concurrent production request
rate, internet latency, or frontend paint time claim.

## Regression coverage

195 Python tests collected, 183 unique confirmed passes. The 12 not confirmed
are public-mode tests (11 failed only because offline-finale mode rejected
their expected OSRM configuration; one allowlist case had not been executed).
A first full-suite run and subsequent public-specific retest were interrupted
by a security monitor blocking unrelated Visual Studio telemetry. Seven
specific network-mocked retests passed, including the OSRM mocks and three
previous public-fixture configuration conflicts. No confirmed code regression
was found in completed valid test configurations. The three Node analytics
unit tests, TypeScript and ESLint passed. Prior Phase 8 production build
passed; not rebuilt in this phase. Browser walkthrough was attempted but
local connection refused after the server session was interrupted; unverified.

The offline-finale env and public demo are different configurations. Do not
globally force RAAHI_OFFLINE_DEMO=1 for public OSRM tests. Instead run public
and mocked-routing cases through the isolated HTTPX test transport below;
real HTTPX transport requests are intentionally refused, TestClient and
test-provided OSRM mocks work normally. This tests outage behavior without
external routing requests; it does not test live OSRM.

## Reproduce from project root

    python -m scripts.validate_phase9 --regional /path/to/phase2/data --risk /path/to/phase4 --routing /path/to/phase5 --out /path/to/qa.json

For smaller independent batches add --regions with the desired city IDs.
The script uses temporary isolated SQLite storage and reports only aggregates.

    python -m scripts.run_qa_no_network -q tests/test_csv_upload_public_demo.py tests/test_public_deployment.py tests/test_configurable_demo.py
    cd frontend
    node --test tests/researchAnalytics.test.mjs
    npm run typecheck
    npm run lint

A separate aggregate Phase 9 validation JSON includes detailed results and
unverified test names; no source records, tracking tokens, model binaries
or coordinates are included. No raw private data is committed.

## Remaining before finale

- Complete the 12 public-mode tests on a local environment without the
  unrelated telemetry interruption; do not authorize unspecified external data.
- Manually verify dashboard city switching, assumption validation/report
  export, and other primary workflows in an actual browser.
- Run concurrent load/production deployment checks if production claims are
  needed. Existing measured timing is a local regression benchmark only.

## Follow-up public regression verification (2026-12-31)

All twelve previously unconfirmed cases now pass in isolated public mode:
1 OSRM allowlist test, 3 public/configurable API tests, and 8 public CSV
regressions. This brings cumulative distinct Python coverage to 195/195;
not a single uninterrupted full-suite run. No application code changes
were needed for these tests. Pytest plugin autoload was disabled, HTTPX
real network transport was mocked, and the follow-up process restricted
Python socket connections to loopback (required by Windows asyncio).

To reproduce public tests from the project root with local dependencies:

    python -m scripts.run_public_qa_isolated -q tests/test_csv_upload_public_demo.py tests/test_public_deployment.py tests/test_configurable_demo.py

The local backend restarted and returned HTTP 200 for all four startup
preflight endpoints (health, regions, risk evidence, routing evidence).
Next dev reported ready but the browser connection reset during compilation;
the session was blocked again by unrelated, unspecified Visual Studio telemetry.
No telemetry was authorized. Interactive frontend workflows, production
deployment and real concurrent load remain unverified. This does not
indicate an observed frontend application bug. Phase 10 has not started.


## Pre-merge defect fixes (2026-12-31)

- Preserve exact regional traffic matching when constructing virtual rider edges.
  A congestion zone at E1 no longer changes fresh edges to E10; alias edges
  and existing scaled edges are not multiplied twice.
- Centralize interpretation of RAAHI_PUBLIC_DEMO across API, routing, and
  research loaders; whitespace cannot enable restricted fixtures or evidence.
- Validate Phase 4 report structure, numeric ranges and finite JSON before
  serving; reject malformed reports as unavailable. Make cohort selection safe
  for a malformed legacy response. Existing research artifacts remain compatible.
- Save initial snapshot, batch rows and active pointer within one SQLite
  transaction for regional and original Bengaluru loads. An injected snapshot
  insert failure now returns 503 and rolls back the entire new batch.

Verification after the fixes: 13 newly added backend regressions and 91
existing targeted backend cases passed (104 distinct targeted cases across
separate runs). One existing OSRM-mock test initially rejected the offline
configuration and then passed in the public-mode network-mocked harness;
no real OSRM request was made. Four frontend analytics tests and TypeScript
passed. Existing Phase 4/5 artifacts validated, with 774 sample scores intact.
Two-region smoke (original Bengaluru and Austin) passed regional API, plan
conservation, costs, capacity, stale/invalid controls and traffic checks.
The earlier 195/195 suite was verified before these fixes; no fresh complete
post-fix suite, browser walkthrough, production build or production deployment
is claimed. No redeployment or Phase 10/Priority 2 work.
