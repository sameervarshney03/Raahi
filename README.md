# Raahi · Intelligent Last-Mile Delivery Optimisation Platform

**Raahi** is a full-stack last-mile logistics optimisation, failure-risk prevention, and live fleet recovery platform designed for high-density Indian urban delivery hubs. It integrates time-windowed vehicle routing (`PyVRP`), shared-gate parcel consolidation, chronological ML first-attempt failure scoring, OpenStreetMap real-road routing (`OSRM` with automatic offline fallback), CARTO vector basemaps (`MapLibre GL JS`), dynamic disruption recovery, and auditable rupee (`INR`) financial accounting.

> **Synthetic Data & Demonstration Scope:** Default Bengaluru order batches (`seed=42`, depot `12.9116, 77.6389`), 90-day attempt histories, customer portal tokens, and simulated notifications use **synthetic prototype data**. You can replace synthetic batches with anonymised logistics logs using [REAL_DATA_GUIDE.md](REAL_DATA_GUIDE.md) or connect a local/external OSRM endpoint.

---

## Key Capabilities & Original Contributions

- **Exact Forward-Slack Route Replay (`raahi/replay.py`) & Risk-Aware Optimisation (`raahi/planning.py`):** Benchmarks sequential time-aware nearest neighbour (`S1`), round-robin (`Plan A`), geographic sweep (`S2`), Clarke-Wright (`S3`), `PyVRP` CVRPTW solvers (`Plan B` / `Plan C`), and greedy risk-aware rescheduling with parcel-level splitting (`Plan D`). Savelsbergh forward-slack departure adjustment eliminates artificial mid-route wait time (`0` s discrepancy vs. `PyVRP`).
- **Payroll-Aware Decisioning (`active_route` vs. `fixed_shift`):** Separates active-route billing from fixed 9-hour fleet payroll (`₹4,320.00` invariant across plans), allowing `Plan D` to preserve shared consolidations when route minutes are billed marginally while aggressively splitting high-risk parcels under fixed-shift payroll (`-₹29.79/batch` over non-split `Plan D`).
- **Shared-Entrance Gate Consolidation (`raahi/grouping.py`):** Merges compatible parcels at verified building entrances (`3 min` shared entry + `2 min × parcels`), logging explicit reasons (`capacity`, `window`, `confirmed_slot`, `distinct_entrance`) for rejected merges.
- **Chronological ML Failure Prevention (`raahi/risk.py`):** Leakage-free `LogisticRegression` pipeline trained on chronological `60 / 15 / 15` day splits (`15.01%` Brier reduction over prevalence baseline on untouched 15-day test data) with slot-level probability comparisons and snapshot-backed pre-dispatch customer confirmations.
- **OSRM Real-Road Routing + CARTO MapLibre Visualisation (`raahi/travel.py`, `frontend/components/RouteMap.tsx`):** Supports live/cached OSRM matrices and multi-point road polylines (`osrm_live`, `osrm_cached`, `osrm_fallback_offline`, `offline_estimated`), CARTO GL vector styles (**Voyager**, **Positron**, **Dark Matter**, and **Offline**), strict 8-level layer ordering (basemap → geo heatmaps → white route casings → 4.5px coloured routes → directional chevrons → markers), and automatic auth/offline fallback.
- **Live Simulation, Physical Handovers & Service Recovery Economics (`raahi/live/`):** Authoritative backend simulation clock (`1x–60x`), smooth route-polyline interpolation, 7 live disruptions, rolling-horizon rescue with `5 min` / `₹25` physical parcel handover modelling, explicit Operational Exceptions (no silent order drops), coverage-guarded cost comparisons, deterministic decision explanations, and token-isolated Customer Portal (`/customer/track/[token]`).
- **Business ROI & Optional Environmental Calculator (`raahi/business.py`):** Conservative/Central/Optimistic ROI projections with full assumption provenance and zero/negative edge guards, plus optional Tailpipe vs. Well-to-Wheel CO₂e accounting requiring user-verified emission factors.

---

## Architecture

```text
Next.js 15 App Router (frontend/)         <--->  FastAPI REST & SSE API (backend/)
 ├─ Operations Dashboard (10 views)              ├─ /api/v1/orders, /scenarios, /optimise, /plans/compare
 ├─ Customer Tracking Portal (/customer/track)   ├─ /api/v1/sim/*, /disruptions/*, /demo-mode/*
 ├─ CARTO GL / MapLibre GL JS + Recharts         ├─ /api/v1/business/roi, /analytics/geo, /templates/*
 └─ TanStack Query State Sync                    └─ Core Engine (raahi/ + raahi/live/) + SQLite
```

### Repository Structure

```text
raahi/                 Core optimisation, ML risk, travel matrices, replay verification, cost ledger & ROI
raahi/live/            Simulation clock, polyline interpolation, 7 disruptions, rolling-horizon rescue & portal
backend/               FastAPI REST/SSE API, Pydantic v2 schemas, SQLite service orchestration
frontend/              Next.js 15 + React 19 + TypeScript (strict) + Tailwind CSS + MapLibre GL JS + Recharts
data/demo/             Deterministic seed-42 demo orders, 90-day synthetic attempts & malformed fixtures
data/templates/        Clean anonymised CSV schemas for real-world data onboarding
scripts/               OSRM diagnostic utility (verify_osrm.py) & 30-seed benchmark runner
tests/                 46 pytest unit, API integration, reconciliation & live-simulation tests
docs/final_screenshots/ Desktop (1440×900) and mobile (390×844) application captures
app.py                 Preserved standalone Streamlit prototype
```

---

## Technology Stack

| Layer | Technologies |
|---|---|
| **Frontend** | Next.js `15.2+` (App Router), React `19`, TypeScript (`strict`), Tailwind CSS `4`, MapLibre GL JS `5.1`, Recharts `2.15`, TanStack Query `5.66`, Lucide React |
| **Maps & Routing** | CARTO Vector GL Styles (`Voyager`, `Positron`, `Dark Matter`), OpenStreetMap OSRM (`Table v1` + `Route v1`) |
| **Backend & DB** | FastAPI `0.168`, Uvicorn `0.56`, Pydantic `2.14`, HTTPX `0.29`, SQLite |
| **Optimisation & ML** | Python `3.11+`, PyVRP `0.14.1`, scikit-learn `1.10.0`, NumPy `2.5.5`, SciPy `1.18.1`, Pandas `3.1.2` |
| **Verification** | pytest `9.2`, FastAPI `TestClient`, Playwright `1.66` (Chromium), `tsc --noEmit`, ESLint `9` |

---

## Screenshots

| Dispatch Overview | Route Planner & Geo Analytics |
|---|---|
| ![Dispatch Overview](docs/final_screenshots/01_overview_desktop.png) | ![Route Planner](docs/final_screenshots/02_route_planner_geo_desktop.png) |

| Live Operations & Recovery | Business Impact & ROI |
|---|---|
| ![Live Operations](docs/final_screenshots/03_live_operations_desktop.png) | ![Business Impact](docs/final_screenshots/08_business_impact_desktop.png) |

---

## Installation & Quick Start (Windows PowerShell)

For Vercel and Render setup, see [DEPLOYMENT.md](DEPLOYMENT.md). Private, opt-in real rider location tracking is described in [GPS_TRACKING.md](GPS_TRACKING.md); it is disabled on the public synthetic demo.

### 1. Environment Configuration

```powershell
Copy-Item frontend\.env.example frontend\.env.local
```

Configure `frontend/.env.local` (never committed to Git):

```env
NEXT_PUBLIC_CARTO_API_KEY=your_carto_api_key_here
NEXT_PUBLIC_API_BASE_URL=http://127.0.0.1:8000
```

*(If `NEXT_PUBLIC_CARTO_API_KEY` is omitted or unreachable, the map automatically falls back to offline schematic rendering without losing routes or markers.)*

### 2. Backend Server (`http://127.0.0.1:8000`)

```powershell
cd E:\lastmile
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt

.\.venv\Scripts\python.exe -m uvicorn backend.main:app --reload --host 127.0.0.1 --port 8000
```

OpenAPI documentation is available at `http://127.0.0.1:8000/docs`.

### 3. Frontend Server (`http://127.0.0.1:3000`)

```powershell
cd E:\lastmile\frontend
npm install
npm run dev
```

Open `http://127.0.0.1:3000` in your browser. See [SETUP.md](SETUP.md) for local Docker OSRM setup and [DEMO.md](DEMO.md) for the live walkthrough.

### 4. Verification Commands

```powershell
# Complete Python backend, solver, and API test suite (46 tests)
.\.venv\Scripts\python.exe -m pytest -v

# Standalone real-road OSRM diagnostic verification
.\.venv\Scripts\python.exe scripts\verify_osrm.py --endpoint https://router.project-osrm.org

# Frontend TypeScript check, ESLint, and production build
cd E:\lastmile\frontend
npm run typecheck; npm run lint; npm run build
```

---

## Empirical Benchmark & Real-Road Results

### Synthetic 30-Seed Benchmark (`seeds 100..129`, 60 Orders/Seed, Offline Haversine × `1.30`)

| Billing Model | Method | Mean Total Cost | 95% CI (₹) | Est. Fail Rate | Coverage | E2E Runtime | Neg. Savings vs `S1` |
|---|---|---:|---|---:|---:|---:|---:|
| **Active-Route** (`₹2/min` + `₹4/km` + `₹60/fail`) | **S1** *(Baseline)* | `₹2,415.71` | `[2,351.63, 2,479.79]` | `33.19%` | `30/30` | `185.5 ms` | `—` |
| **Active-Route** | **Plan C** *(Grouped)* | `₹1,754.59` | `[1,704.06, 1,805.13]` | `29.42%` | `30/30` | `268.8 ms` | `0/30 (0.0%)` |
| **Active-Route** | **Plan D** *(Parcel Split)* | `₹1,584.65` | `[1,545.61, 1,623.69]` | `22.98%` | `30/30` | `350.5 ms` | `0/30 (0.0%)` |
| **Fixed-Shift** (`₹4,320` shift + `₹4/km` + `₹60/fail`) | **S1** *(Baseline)* | `₹5,670.74` | `[5,616.02, 5,725.45]` | `32.21%` | `30/30` | `195.7 ms` | `—` |
| **Fixed-Shift** | **Plan C** *(Grouped)* | `₹5,594.79` | `[5,551.14, 5,638.44]` | `32.11%` | `30/30` | `157.8 ms` | `9/30 (30.0%)` |
| **Fixed-Shift** | **Plan D** *(Parcel Split)* | **`₹5,235.07`** | `[5,201.33, 5,268.82]` | **`21.10%`** | `30/30` | `241.0 ms` | `0/30 (0.0%)` |

### Real-Road OSRM 60-Order Bengaluru Demonstration (`osrm_cached`)

On the cached OSRM Table + Route road network for the 60-order HSR Layout batch (`R1: 863`, `R2: 408`, `R3: 124`, `R4: 338` road polyline points):
- **Baseline `S1`:** `61.43 km`, `523.8` paid min (`119.3 min` wait), `17.44` exp. failures → **`₹2,339.47`**
- **Plan D:** `59.40 km`, `280.9` paid min (`0.0 min` wait), `22` visits, `14.11` exp. failures → **`₹1,646.27`** (`+₹693.20` saved, **`₹11.55/order`**, **`29.63%`** cost reduction)

---

## Dataset Methodology & Limitations

- **Synthetic Dataset Generation (`raahi/fixtures.py`):** Entrance coordinates represent synthetic gate clusters in HSR Layout (`E01–E09`, `E17`), BTM Layout (`E10–E16`), and Koramangala (`E18–E26`). The 90-day history (`9,000` attempts) is generated via a documented logistic failure process and hidden Bernoulli draw with strict pre-attempt historical counters and zero PII.
- **Static Road Speeds & Sandbox Limits:** OSRM models static OpenStreetMap road distances and nominal car speeds rather than live two-wheeler traffic; Traffic Scenario presets scale offline Haversine simulation and fallback only. Live external OSRM/CARTO CDN calls remain unverified inside network-isolated sandboxes and should be checked directly on a networked host or local Docker OSRM container.
- **Local MVP Deployment:** Runs locally with SQLite persistence (`data/raahi.sqlite3`, excluded from Git) and simulated customer portal notifications (`SIMULATED_PORTAL`).

---

## References and Data Sources

- **Conceptual Research Reference:** [Millimetre Last-Mile Routing](https://github.com/rajatk2001/millimetre-last-mile-routing) (`rajatk2001/millimetre-last-mile-routing`) — studied conceptually for baseline condition comparison; no code, assets, or performance metrics from Millimetre are copied or included (repository specifies no licence).
- **Optimisation Solver:** [PyVRP](https://github.com/PyVRP/PyVRP) (MIT Licence); forward-slack schedule replay derived from Savelsbergh (1992), *ORSA Journal on Computing*.
- **Geospatial & Routing Infrastructure:** OpenStreetMap contributors (`© OpenStreetMap contributors`, ODbL), [Project OSRM (`osrm-backend`)](https://github.com/Project-OSRM/osrm-backend) (BSD-2-Clause), CARTO Basemaps (`© CARTO · © OpenStreetMap contributors`), and MapLibre GL JS (BSD-3-Clause).
- **ML & Full-Stack Dependencies:** `scikit-learn` (BSD-3-Clause), `FastAPI` / `Pydantic` / `Uvicorn` (MIT), `Next.js` / `React` / `Recharts` / `TanStack Query` (MIT), `Streamlit` (Apache-2.0).

Detailed technical reports: [FINAL_BENCHMARK_REPORT.md](FINAL_BENCHMARK_REPORT.md) · [BENCHMARK_REPORT.md](BENCHMARK_REPORT.md) · [REAL_DATA_GUIDE.md](REAL_DATA_GUIDE.md) · [SETUP.md](SETUP.md) · [DEMO.md](DEMO.md).

Custom order CSVs have a pre-upload address pin review for incomplete metadata, possible placeholder coordinates, and nearby but distinct entrance IDs. See [ADDRESS_REVIEW.md](ADDRESS_REVIEW.md) for evidence and limitations.


### Optional private workspace and delivery alternatives

The public synthetic demo remains available without sign-in. See [Private workspace access](PRIVATE_ACCESS.md) for opt-in, privately provisioned dispatcher and rider role access, and [Delivery alternatives](DELIVERY_ALTERNATIVES.md) for read-only collection-point, park-and-walk and workload-balancing scenario comparisons. These are locally tested prototype workflows, not verified real-world operations.
