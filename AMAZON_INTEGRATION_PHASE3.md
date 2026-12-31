# Amazon integration — Phase 3: Multi-region planning

This is an opt-in, **local/non-public research simulation**. The original Seed-42
Bengaluru scenario is still the default. The application reads the Phase 2
handoff folder, not the 1.70 GB full database. No Amazon sample records or
raw data are checked into this repository.

## Run the demo

1. Download/build the Phase 2 data package (see the Phase 2 report and license).
   The data directory must contain `all_cities/manifest.json`, the five city
   CSVs referenced there, and `bengaluru/bengaluru_amazon_informed_SYNTHETIC_orders.csv`.
2. Install the repository requirements in a Python virtual environment.
   Use the pinned scikit-learn version for the bundled model.
3. In PowerShell, from the root of this repository:

       $env:RAAHI_PUBLIC_DEMO = "0"
       $env:RAAHI_REGIONAL_DATA_DIR = "C:\path\to\amazon-phase2\data"
       python -m uvicorn backend.main:app --host 127.0.0.1 --port 8000

4. In another terminal:

       cd frontend
       npm ci
       $env:NEXT_PUBLIC_API_BASE_URL = "http://127.0.0.1:8000"
       npm run dev

5. Open http://localhost:3000/routes. Use the **Scenario** dropdown to switch.
   Missing data remains disabled. Public demo mode disables regional files.

## Design / limitations

- New settings fields region_id, city and timezone persist with batch and plan
  snapshots. Legacy data defaults to Bengaluru/Asia/Kolkata.
- GET /api/v1/regions lists configured scenarios; POST /api/v1/regions/{id}/load
  validates the corresponding local fixture, computes all seven plans and
  activates the new batch. Failed CSV validation/solver computation keeps the
  existing batch active. The selector refreshes cached data after switching.
- Schedule seconds are local wall-clock seconds (the legacy *_ist JSON keys
  remain for compatibility). Audit timestamps remain IST. No live GPS is enabled
  for Amazon scenarios; guided Seed-42 demo is Bengaluru-only.
- US scenarios use the selected route's obfuscated depot, preserved local date
  and windows, with illustrative 8 riders, 60 kg capacity, 07:00–22:00 local
  shift and 30 km/h estimated speed. Mass and fleet assumptions are not the
  source vehicle's measured capacity; the observed Amazon capacity is volume.
- Costs remain illustrative INR values, not US operating costs. The synthetic
  Bengaluru model continues to drive risk scoring. No Amazon-trained model,
  real-world savings claim, actual Amazon delivery outcomes in the active
  simulation, or verified road-network benchmark is included.
- Basemap/geometry follows the active plan. US default is offline estimated
  Haversine; actual Amazon historical travel matrices and OSRM comparisons
  are deferred. US area analytics use relative hub quadrants. Custom CSV
  uploads require switching back to the original Bengaluru scenario.
- The full 1.45M-record database remains an offline research artifact; the app
  loads one route per city (150–163 parcels), preserving its existing 200-order
  workload boundary. No arbitrary worldwide custom-region input yet.
- Source: Amazon Last Mile Routing Research Challenge 2021, noncommercial
  research data. Refer to the source license and Phase 2 provenance manifest.

## Verification

All seven configured scenario runs were exercised with the Phase 2 exports:
Austin 156, Boston 151, Chicago 163, Los Angeles 150, Seattle 154,
Bengaluru-inspired 60, original Bengaluru 60. For every scenario Plan D
assigned every parcel and was complete/feasible under the simulation inputs.
All plans were checked for duplicate, missing or doubly-assigned/unassigned
parcels and regional travel-matrix depot coordinates.
The regional API tests use fabricated small fixtures (no Amazon data) and verify
invalid-switch preservation, depot geometry, geographic analytics, reversion
to Bengaluru and unavailable public-demo inputs.
Full Python suite: 183 passed. Frontend: typecheck, lint and production build
passed; live browser switch from Bengaluru to Austin showed 156/156 parcels,
the Austin depot marker and America/Chicago timezone.
