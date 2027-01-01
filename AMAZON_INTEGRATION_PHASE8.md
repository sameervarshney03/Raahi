# Priority 1 — Phase 8: Improve the frontend and analytics dashboard

Phase 8 starts from Phase 7 commit bb6dbb7. This phase adds a consolidated
Research Analytics screen at /analytics; it does not alter the solver,
train a new model, or begin Priority 2.

## Workflow

- Open Research Analytics from the sidebar or Dispatch Overview.
- Use the existing app-wide Scenario selector to actually switch operational
  datasets. The active planning card shows batch, date, snapshot, model,
  order coverage, simulated savings, and exact-sample historical screening.
- The saved-batch metadata selector is intentionally read-only; it never
  silently changes the planning data or presents historical batch analytics
  as current metrics. The API does not expose arbitrary saved-batch activation.
- Select All available cities or one US city in the historical research filter.
  This independently filters risk and routing cohorts. Austin has historical
  risk evidence but no matched Phase 5 routing cohort; it must show unavailable
  rather than all-city data. City-level matched cohorts can be very small.
- Compare recorded, nearest-neighbour and Raahi estimated travel hours on the
  identical matched travel-only cohort; locate full constrained replay detail
  in Benchmarks. This is not an actual trip map or measured road/time comparison.
- Compare ML average precision, ROC-AUC, parcel counts, prevalence, review
  precision/recall and false positives; full calibration remains in Benchmarks.
- Change distance multiplier, fuel economy, CO2 factor and hourly time value.
  Invalid or blank inputs disable export rather than creating fabricated savings.
- Export a JSON report with aggregate evidence, cohort, assumptions, computed
  differences and limitations. Raw parcel rows, identifiers and coordinates
  are not included.
- The data provenance table and attribution distinguish observed, derived,
  synthetic and illustrative data. Bengaluru is synthetic in both variants.

## Verification (cloud environment)

- Recovered Phase 7 bundle and verified prerequisite commit against main.
- Recovered original Phase 2, 4 and 5 artifacts privately; no research data,
  model binaries or sample sidecar records are tracked in Git.
- TypeScript, targeted ESLint checks and full Next.js production build passed. /analytics is emitted as a static frontend route (8.09 kB page, 136 kB first-load JS).
- Three new Node tests passed: cohort selection, signed and bounded impact
  math, aggregate report privacy and missing-cohort behavior.
- Fourteen focused Python regressions passed. Real evidence API smoke checks
  passed for Bengaluru and Austin, including active batch/plan correlation,
  156 retrospective Austin scores and saved batch metadata.
- Actual aggregate helper checks across all six filters: all cities 495,762
  held-out / 11 matched routes; Austin 11,891 / unavailable; Boston 65,560 / 1;
  Chicago 68,965 / 2; Los Angeles 221,971 / 5; Seattle 127,375 / 3.
- Local browser execution was blocked by missing Chromium binaries and a
  denied browser download; interactive browser verification remains pending.
  Comprehensive cross-feature and performance testing belongs to Phase 9.

Activate local evidence as documented in FINALE_PLAYBOOK.md. Public mode does
not expose private research artifacts; the dashboard shows unavailable states.
