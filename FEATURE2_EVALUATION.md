# Feature 2 — dataset and route evaluation

## Scope and provenance

This is a comparison of **existing synthetic benchmark results**, not a new run or a real-world pilot. Source: `data/final_benchmark_30seed.json` (`active_route`, 30 generated 60-order batches, seeds 100–129), with methodology described in section 4 of `BENCHMARK_REPORT.md`. The compared plans share each batch's orders, planning assumptions and payment model. S1 is the sequential time-aware nearest-neighbour baseline; Plan D uses grouping, risk-aware planning and parcel splitting. Both report complete batches in all 30 seeds. Costs include modeled operating and expected retry costs in INR.

| Measure (mean over 30 synthetic batches) | S1 baseline | Plan D, parcel split | Difference |
| --- | ---: | ---: | ---: |
| Total modeled cost per batch | INR 2,415.71 | INR 1,584.65 | INR 831.06 lower (34.40%) |
| Modeled cost per order | INR 40.26 | INR 26.41 | INR 13.85 lower, using rounded source values |
| Total route distance per batch | 50.38 km | 38.56 km | 11.82 km lower (23.46%) |
| Mean modeled first-attempt failure rate | 33.19% | 22.98% | 10.21 percentage points lower |
| Fully planned batches | 30/30 | 30/30 | Equal coverage at batch level |
| Recorded mean end-to-end plan computation | 185.5 ms | 350.5 ms | Plan D takes 165.0 ms longer |

The cost and distance percentages are differences of the reported means, not means of per-batch percentages. The failure rate is a model expectation, **not observed failed deliveries**. `complete_batches` establishes that all orders were planned in these runs; it does not prove that deliveries were completed on the road. The benchmark summary does not provide per-rider workload, actual riders required, observed failed or unserved deliveries, or time-window violation counts. Those outcomes are therefore **not measured here**. The source report describes a four-rider scenario, but that configuration is not evidence of the minimum riders required.

## What the CSV intake can establish

`POST /api/v1/orders/upload` validates the current order schema, rejects the whole batch on errors and returns row-specific remedies plus a total/valid/invalid/duplicate/manual-correction summary for parseable CSVs. The Orders page previews rows before submission. The accepted-batch data-quality report describes input completeness, COD share, cold-start history, preference gaps, weight range and time span. These checks do not validate that a coordinate matches a street address or prove the historical risk model transfers to a new city or fleet.

The current order model requires an anonymized entrance ID, coordinates, parcel weight, payment, address completeness, historical attempts and a same-day delivery window. An optional incoming delivery-status column admits only `pending` orders; it is not a persisted status history. The model does not represent parcel volume, a street address, creation timestamp, priority, or a rider manifest in this order-upload path. The separate rider preflight validates a roster file but does not apply it to planning. These unsupported order fields should not be claimed as validated by the present order CSV endpoint. `REAL_DATA_GUIDE.md` describes the supported templates and privacy preparation.

## Real-data evaluation needed

No user-provided anonymized operational batch or observed handover log is available in this project. To evaluate one, obtain permission and a de-identified, legally usable dataset; preserve the same orders, rider constraints, road matrix, time windows, cost rates and payment model for S1 and Plan D. Record input validation counts, route distance, modeled and then actual operating cost, assigned versus unserved orders, riders used, rider workload, time-window violations and optimization time. Link observed first-attempt outcomes separately from model probabilities. Report missing values rather than substituting synthetic outcomes, and compare equivalent delivery obligations so an unserved parcel cannot look like a saving.
