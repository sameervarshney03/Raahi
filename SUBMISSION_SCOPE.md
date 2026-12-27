# Submission scope and grand-finale backlog

Submission deadline: **2026-12-30** (time not supplied), with a working demo required and no mandated feature list. Target a tested release by **2026-12-29 IST**, leaving December 30 for submission and unexpected fixes. A feature is not called complete just because a prototype route or UI exists.

## Submission: one reliable story

Demonstrate an anonymized, deterministic Bengaluru order batch moving through CSV review, route planning, shared-entrance consolidation, risk-aware decisions, simulated disruption recovery, and cost/ROI reporting. Label all outcomes and model results as synthetic demonstration results. Keep the public demo safe, reproducible, and independent of a real rider, phone number, dataset, or provider key.

| Area | Submission treatment | Acceptance before submission |
| --- | --- | --- |
| Feature 1: deployment and demo readiness | Include the verified public demo foundation. | Recheck live configuration and short end-to-end demo; do not imply a new deployment has been verified. |
| Feature 2: CSV intake and validation | Include strict anonymized CSV import, rider-manifest preflight, quality summary, and corrections. Keep the synthetic batch as default; public research data does not supply the complete operational fields. | Focused API/frontend checks, one upload/review/export/manual demo, and clear validation errors. Do not claim a real Indian pilot or that rider CSV settings alter route planning. |
| Feature 3: real rider GPS | Private prototype only; public demo stays disabled. Include in the submission demo **only if** a private HTTPS phone-to-dispatcher test passes. Otherwise show the already-implemented synthetic Live Operations view and list real GPS as later work. | Phone permission, actual position on dispatcher screen, stop/offline behavior, current-batch guard, and restricted access tested with synthetic orders. |
| Feature 4: address handling | Include the bounded anonymized pin review and staged CSV correction as an advisory workflow. Do not claim verified address geocoding or full street-address intelligence. | Review flags, manual correction, import/export persistence and map fallback demonstrated; unresolved pins remain visibly unverified. |
| Existing core: route planning, grouping, risk, recovery, costs and ROI | Demonstrate existing working capabilities in one connected story; avoid expanding them into new feature projects before submission. | Check a route plan and recovery result against the displayed order counts and cost assumptions. |

## Grand-finale backlog

After submission, develop and separately verify real operational data/roster integration, production identity and role controls, private durable address correction and governed geocoding, expanded failed-delivery intervention and slot recommendations, traffic integration, deeper dashboard and ROI work, collection points, workload balancing, and walking/parking decisions. Retain individual statuses in `FEATURE_PROGRESS.md`; the original 14-feature list is not being claimed as delivered at submission.

## Three-day execution order

1. **December 27:** Freeze the submission story and verify that the existing synthetic route, recovery, risk, and cost outputs are coherent. Keep public GPS disabled. Resolve only defects affecting this story.
2. **December 28:** If the user has Tailscale on both devices, conduct the private HTTPS phone-to-dispatcher GPS check. If setup or verification fails, omit real GPS from the submitted demo without delaying the stable synthetic path.
3. **December 29:** Run available release checks, rehearse the end-to-end demo, and publish the verified feature branch through an authorized route. Record any checks still blocked by automatic review accurately.
4. **December 30:** Submit the last verified build and evidence. Do not add new features on submission day.

## Release gate

Before presenting a new release, resolve the currently blocked full Python-suite/Next-build/browser verification through an approved path; automatic execution review detected an unidentified outbound Visual Studio telemetry request. Do not bypass that review. Local feature commits also need an authorized push route; the existing Git credential helper cannot launch in this workspace. These are release checks, not claims that Raahi failed its focused tests.

The focused offline end-to-end smoke test (`tests/test_end_to_end_smoke.py`) passed on December 27. It checks 60-order planning, risk review and confirmation, cost ledger reconciliation, CSV export/re-import, rider outcome persistence, and snapshot undo. It does not substitute for a browser rehearsal or full release suite.

## Additional local demo enhancements

Dispatcher-entered traffic assumptions, break-even daily order volume, and route workload review are now available locally. Traffic is simulated, workload review is advisory rather than automatic rebalancing, and ROI is modeled rather than observed. Include only after browser acceptance; no external providers or private identities are required. Real GPS remains omitted until physical phone acceptance.

Latest focused release checks: 54 recovery tests, 5 business/ROI API and calculation tests, 22 frontend helper tests, sample CSV upload/reset, offline end-to-end smoke, TypeScript and modified-file lint passed. Production build and complete browser rehearsal remain unverified.


## December 27 additional feature batch

All roadmap feature areas now have an implementation or prototype. The public demo can show the new Delivery Alternatives page: prepaid collection-point scenario, constrained walking/parking segment comparison, and automatic workload-balancing preview. All are read-only; do not claim real facility availability, actual consents, or live transfers. The private workspace gate is optional and must remain off on the public demo. Its HTTPS deployment and phone GPS tests are still pending.

Use the synthetic route/recovery story as the primary demo; show the alternatives only after browser acceptance. The new focused backend suite covers 74 tests, two public CSV/demo regressions passed, and the frontend helper suite covers 22 tests; TypeScript and modified-file lint passed. Production build and browser walkthrough remain unverified.
