# Raahi · Real-World Anonymised Dataset Readiness Guide

Raahi currently ships with deterministic synthetic data (`seed=42`, Bengaluru HSR Hub) for offline prototyping and verification. **Synthetic data is never labeled as real-world data.** Public research dataset fit is assessed in [PUBLIC_DATASET_FIT.md](PUBLIC_DATASET_FIT.md); none is imported as a default operational batch because required fields cannot be honestly mapped. To operate Raahi on anonymised operational logistics data, prepare CSV files conforming strictly to the schemas below.

Downloadable templates and a 20-order synthetic Bengaluru test file are located in `data/templates/`, `data/demo/`, and via `/api/v1/orders/sample` or `/api/v1/templates/{orders|historical_attempts|riders|delivery_outcomes}`:
- [sample_20_orders.csv](data/demo/sample_20_orders.csv) (20 validated synthetic Bengaluru orders for controlled upload demos)
- [orders_template.csv](data/templates/orders_template.csv)
- [historical_attempts_template.csv](data/templates/historical_attempts_template.csv)
- [riders_template.csv](data/templates/riders_template.csv)
- [delivery_outcomes_template.csv](data/templates/delivery_outcomes_template.csv)

---

## 1. Daily Dispatch Orders (`orders_template.csv`)

Before upload, the Orders page can run a read-only [address pin review](ADDRESS_REVIEW.md). It flags incomplete address metadata, likely placeholder pins, and different entrance IDs within 15 m; it does not verify a pin or merge entrances. Edit the source CSV and repeat review to correct a destination before planning.

### Required Fields & Validation Rules
Use one unique, non-empty header name per column and exactly one cell per header in every row. Only the template columns are supported; unknown columns (including volume, priority, rider assignment, and raw address fields) are rejected rather than silently ignored. `delivery_status` may be omitted for older files; if present, every row must say `pending`. Keep a trailing comma for a blank `preferred_slot` or any other empty final column; missing cells and extra cells are rejected with row-specific errors. Unbalanced CSV quotes return a file/row validation error without an unreliable record count. Dates must use the exact `YYYY-MM-DD` form.

| Field | Type | Validation Rules & Missing-Data Handling |
|---|---|---|
| `order_id` | string | Unique non-empty pseudonymised ID per batch (`ORD_ANON_001`). Duplicate IDs rejected. Never store customer phone/email/name here. |
| `date` | `YYYY-MM-DD` | Valid ISO date. Mixed dates within one single-day planning batch are rejected. |
| `entrance_id` | string | Anonymised physical gate/building ID (`ENT_BLR_017`). Parcels sharing `entrance_id` MUST have matching WGS84 coordinates within `1e-6` deg (~0.1 m); mismatches fail validation so incompatible drops cannot consolidate. |
| `lat`, `lon` | float | Valid WGS84 latitude `[-90, 90]` and longitude `[-180, 180]`. Missing values rejected. |
| `weight_g` | integer | Strict positive integer grams (`> 0`). Zero/negative weights rejected. |
| `window_start`, `window_end` | `HH:MM` (IST) | Same-day IST window (`00:00–23:59`) with `window_end > window_start` and duration `>=` minimum single-parcel service (`5 min`). |
| `payment` | enum | Exact case-sensitive `COD` or `prepaid`. |
| `address_type` | enum | Exact lowercase `home` or `office`. |
| `address_complete` | `0` or `1` | Binary address completeness flag (`1` complete pin/flat, `0` missing/ambiguous). |
| `prior_attempts` | integer | Non-negative integer (`>= 0`) of historical customer attempts before planning date (set `0` for new/cold-start customers). |
| `prior_failures` | integer | Non-negative integer satisfying `0 <= prior_failures <= prior_attempts`. |
| `preferred_slot` | enum | `morning`, `afternoon`, `evening`, or `unknown` (missing preferences should map to `unknown`, never silently imputed as a match). |
| `delivery_status` | optional enum | `pending` only when supplied. Completed, failed, cancelled and blank statuses are rejected because this endpoint creates a new dispatch plan; older files without the column remain supported. |
| `postal_code` | optional string | Indian PIN format: six digits with first digit 1–9. Blank or omitted is allowed. This checks syntax only; it does not verify locality or that the coordinates are inside the postal area. Existing CSV templates remain valid without the column. |
| `building_ref`, `floor_ref`, `landmark_ref` | optional strings | Pseudonymous references, up to 64 letters/digits/underscores/hyphens. Blank or omitted is allowed. Do not include names, phone numbers, or verbatim address text. References are retained in the batch and export; they do not alter entrance-based consolidation, routing coordinates, or geocode accuracy. |

### Post-Upload Data Quality Report
For parseable CSVs, `POST /api/v1/orders/upload` returns a validation summary with total, valid, invalid, duplicate-ID, and manual-correction record counts. A rejected batch may contain individually valid rows, but **no rows are imported** until the complete batch passes validation. File-wide header or mixed-date errors mark every row as needing correction. Invalid records are counted once even if a row has several errors; duplicate records are a subset of invalid records. The response also gives row-specific causes and remedies.

Accepted uploads additionally return a data-quality report checking:
- Explicit origin badge: `"User-Uploaded CSV (Real-World / External Intake — Not Synthetic Seed-42)"`
- Row count, unique entrances, average consolidation density (`parcels / entrance`)
- COD share %, incomplete address %, cold-start (`prior_attempts = 0`) %, unknown preference %
- Weight range (`g`) and active IST window span, surfacing warnings when cold-start or missing metadata rates are high.

---

## 2. Historical Attempts (`historical_attempts_template.csv`)

Used by `train_risk_model()` (`raahi/risk.py`) for first-attempt failure risk modeling.

| Field | Required | Type / Rule |
|---|---|---|
| `date` | Yes | `YYYY-MM-DD` attempt date (or `attempt_timestamp` prefix). Enables strict **chronological whole-date splits**: earliest ~67% train, next ~16% validation, final ~17% untouched test (60/15/15 dates in the 90-day fixture) — preventing future outcome leakage. |
| `proposed_slot` | Yes | `morning` (`<12:00`), `afternoon` (`12:00–15:59`), or `evening` (`>=16:00`). |
| `weekday` | Yes | English weekday string (`Monday`..`Sunday`). |
| `address_type`, `payment`, `preferred_slot` | Yes | Categorical strings; missing values are handled via explicit `unknown` / `SimpleImputer(strategy="most_frequent")` fit **only** on the training split. |
| `prior_attempts`, `prior_failures`, `address_complete` | Yes | Pre-dispatch numeric features computed **strictly prior to dispatch** (`cold_start = (prior_attempts <= 0)`, `smoothed_failure_rate = (prior_failures + 2 * train_prior) / (prior_attempts + 2)`). |
| `outcome_status` | Optional (Recommended) | Must equal `completed` to enter training/evaluation; `cancelled_before_dispatch` and unknown outcomes are automatically excluded. |
| `failed_first_attempt` | Yes (for `completed`) | `1` if first handover attempt failed, `0` if delivered on attempt 1. Never populate from subsequent retries. |

---

## 3. Fleet & Riders (`riders_template.csv`)

Reference fleet manifest schema for preparing future roster integration (`rider_id`, shift bounds `HH:MM` IST, vehicle capacity `capacity_g`, `vehicle_category`, `payment_model` = `active_route | fixed_shift`, rates in INR, and assigned `depot_id`). `POST /api/v1/riders/validate` checks CSV structure, unique pseudonymous IDs in the planner's `R1`, `R2`, ... format, same-day shifts, capacities from 1000 to 100000 g, non-negative finite rates, and required fields. It returns total/valid/invalid/duplicate/manual-correction counts and row-specific errors. The Orders page offers this preflight when CSV access is enabled. **Validation does not import the roster or apply individual rider shifts/capacities**; planning still uses scenario-level fleet settings. Pseudonymise rider names before preparing a manifest. The same 2 MB limit and public upload rate guard apply.

---

## 4. Realised Delivery Outcomes (`delivery_outcomes_template.csv`)

Persisted transactional handover log (`delivery_attempts` SQLite table). Records `attempt_number` (`1` or `2` max 1 retry per failed first attempt), `status` (`delivered` or `failed`), `failure_reason` (required when `failed`), and `recorded_at_ist`. Realised outcomes drive **Geographical Analytics Observed Layers** (with minimum sample-size guard `n >= 3`) and **Actual Batch Metrics** independently of ML model forecasts.

---

## 5. Privacy & Formula Safety Standards
- **Zero PII Policy:** Do not include customer names, phone numbers, email addresses, Aadhaar/ID numbers, or verbatim street flat strings in `order_id` or `entrance_id`; hash or map IDs via an external lookup before CSV export. The importer rejects obvious email addresses and contiguous Indian mobile numbers in these two ID fields, but this limited check cannot establish that a dataset is anonymized. Review and de-identify it before upload.
- **Validation messages:** Row-specific errors identify a column and remedy without echoing invalid cell contents, which may accidentally contain private data. Uploaded CSV bytes still reach the configured backend and must be anonymized before transfer.
- **Spreadsheet Formula Injection Protection:** All Raahi CSV exports escape cells starting with `=`, `+`, `-`, `@`, `\t`, or `\r`.

## Local historical model evaluation (Priority 3)

No upload or model activation is necessary. Keep authorized anonymized files outside the repository. Use exactly the 11 fields in `data/templates/historical_attempts_template.csv` (all headers required). Strict validation rejects unknown categories other than the documented blank/unknown preference, invalid date/weekday pairs, missing completed labels, labels on excluded outcomes, extra columns/identifiers, invalid prior counts and files exceeding 8 MiB or 50,000 records. Earlier histories must have been calculated before each attempted delivery. For 90 observed dates the model retains the original 60/15/15-day chronological split; other histories use approximately 67/16/17 percent including all eligible dates. No real operational data has been supplied or evaluated yet.

```powershell
python scripts/evaluate_history.py --synthetic-demo --provenance synthetic
python scripts/evaluate_history.py C:\private\historical_attempts.csv --provenance anonymized_operational
```

Results are aggregate JSON with chronological held-out metrics, baseline comparisons, excluded record counts and data quality warnings. Provenance is self-declared; the tool does not attest that data is real or representative. The existing synthetic model remains active. Real-data adoption requires independent provenance, leakage review, held-out calibration, pilot evaluation and a separate model promotion decision.
