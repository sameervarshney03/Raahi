# Priority 2 · Simulated rider incidents and recovery

Base 42422ea (Priority 1, PR #7). Use branch `feature/rider-incident-recovery` for review. The feature uses the existing FastAPI service, simulation SQLite JSON, optimiser and Next.js dashboard. No Render or Vercel configuration change, new API key, migration or GPS permission is required.

## Local review on Windows

Use a separate checkout and a fresh temporary database. Start in the project root. The following commands use PowerShell.

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
$env:RAAHI_PUBLIC_DEMO="1"
$env:RAAHI_GPS_ENABLED="0"
$env:RAAHI_PRIVATE_ACCESS="0"
$env:RAAHI_OFFLINE_DEMO="0"
$env:RAAHI_CORS_ORIGINS="http://127.0.0.1:3000"
$env:RAAHI_DB_PATH=Join-Path (New-Item -ItemType Directory -Path (Join-Path $env:TEMP ([guid]::NewGuid()))).FullName "demo.sqlite3"
.\.venv\Scripts\python.exe -m uvicorn backend.main:app --host 127.0.0.1 --port 8000 --workers 1
```

In another terminal from the root:

```powershell
cd frontend
npm ci
$env:NEXT_PUBLIC_API_BASE_URL="http://127.0.0.1:8000"
$env:NEXT_TELEMETRY_DISABLED="1"
npm run dev -- --hostname 127.0.0.1 --port 3000
```

If Windows reserves port 8000, use another available loopback port for Uvicorn and the matching frontend API URL.

Use the same browser profile and origin for both tabs. Open [Rider View](http://127.0.0.1:3000/rider) and [Live Operations](http://127.0.0.1:3000/live). Verify 60 orders and select R2. Use **Simulated current route** for reports. The regular manifest records delivery outcomes against the original plan.

## Three review scenarios

1. Choose **Report an operational issue**, select **Vehicle breakdown**, then submit. Watch the new count on Live Operations. Open **View details**, acknowledge and calculate recovery. Review parcel changes, proposed handovers, unassigned orders and the A/B/C comparison. Accept the revised plan. R2 goes offline. Check the receiving riders and decision history. Physical handover is a simulated requirement.
2. Restart the simulation. Report **Customer unavailable** for R2's first eligible order with 16:00–17:30 local time. Verify the window in the dispatcher form and tick the simulated verification box. Calculate recovery. Check the proposed ETA, accept and select the receiving rider if the parcel moved. The original rider's instructions should drop a transferred parcel.
3. Restart, report another breakdown and reject the proposal. Review the remaining stranded parcels. The original route stays active but the reported disruption remains in force. Check that an independent browser profile has an empty inbox. Restart the original simulation and confirm the 60-order demo and clean inbox.

Road closures use an incoming leg from the current route. Failed attempts use the existing retry rules. Use only short operational notes without personal details. The customer window is a suggestion until dispatch explicitly verifies it. An unknown window can be supplied at review time.

## API and storage

All routes use the `/api/v1` prefix. Public incident calls require the existing `X-Raahi-Session` header. Same-origin tabs share it through browser storage. Public roles are demonstration roles. Private access restrictions still apply. Custom CSV batches are excluded from simulated reports.

- `POST /incidents` accepts batch_id, simulation_id, rider_id, category, idempotency_key, optional description and category fields. Categories are vehicle_breakdown, customer_unavailable (order_id, optional new_start_ist and new_end_ist), road_closure (from_loc and to_loc), failed_delivery (order_id and failure_reason).
- `GET /incidents` and `GET /incidents/{id}` return the active simulation's records and history.
- `POST /incidents/{id}/acknowledge`, `/dismiss` and `/propose-recovery` use the same incident ID. Customer recovery requires confirmed=true and a valid local window.
- The existing `POST /disruptions/proposal/{id}/accept` and `/reject` decide the linked proposal. The engine stages changes under the service lock and persists the decision with the simulation. An accepted proposal can still have exceptions. The inbox records the decision and exceptions at that time.
- `GET /sim/state` and the simulation stream expose current_stops from eligible scheduled stops. The rider and dispatcher use the existing snapshot revision checks. The inbox polls every three seconds while mounted. The original Plan D stays separate.

The simulation JSON carries the incident history and private deduplication data. Older snapshots default to an empty inbox. Reset or batch replacement starts a new simulation. Expired public sessions are cleaned up using the existing session lifecycle. The limits are 2 KB per request, 160 characters per note, 64 reports per simulation and 10 public submissions per minute per session. Public recovery shares the existing 12 calculations per minute process limit.

## Verification and rollback

The isolated Python suite passed all 220 tests, including 12 incident cases, with four existing dependency warnings. The suite checks the original solver, delivery outcomes, public restrictions and regional compatibility alongside incident validation, persistence, handovers, recovery decisions and session isolation.

The local Chrome run passed the three demonstrations with two tabs, a separate browser context, mobile form validation, a simulated API error and a page refresh. The full browser regression also checked ten dashboard routes, Orders pagination and filtering, connectivity and map fallbacks. The 13 frontend unit tests, typecheck, lint and production build passed. The regional test used the synthetic Austin fixture. The private research bundle, physical GPS and deployed services still require separate checks. Team acceptance is pending.

The incident history records proposal decisions and outstanding exceptions at decision time. Approval does not attest to a real handover. For a rejected breakdown, the rider remains unavailable. Use the active simulation state to inspect current stranded orders. Pending reports are revalidated at recovery time, so an obsolete report may need dismissal and a new submission.

Run from the root with the test dependencies installed. The isolated Python harness blocks external sockets. The browser script starts its own local services with a synthetic database and requires Python Playwright and installed Chrome. Stop local dev before running it.

```powershell
.\.venv\Scripts\python.exe -m scripts.run_public_qa_isolated -q tests
.\.venv\Scripts\python.exe -m scripts.browser_regression --incidents-only
node --experimental-strip-types --test frontend/lib/simSnapshot.test.mjs frontend/lib/batchCache.test.mjs frontend/tests/researchAnalytics.test.mjs
cd frontend
npm run typecheck
npm run lint
$env:NEXT_PUBLIC_API_BASE_URL="https://raahi-api-r1n8.onrender.com"
npm run build
```

For a local rollback use `git switch --detach 42422ea` in a clean checkout and restart both services. If deployed later, roll both services back to the same commit. Use a fresh demo database for the previous version. No production deployment is needed for review.


## Audit follow-up

The original Plan D planning ledger is read-only once simulated execution has started or an incident has been reported. Reset the simulation to return to the planning workflow. The custom CSV and authenticated GPS outcome paths remain separate. The simulation does not silently write outcomes to the planning ledger.

Road closure options use stable from/to identifiers. Route replay stores the actual incoming anchor. Temporary current-position and handover nodes are not supported as closure endpoints (they are not base road-graph locations), and old rolling snapshots without origin metadata do not invent a segment. Reset old simulations to refresh their route metadata. Dispatcher-verified availability appears in the customer portal as a simulated dispatcher action, not as customer confirmation. Incident history retains its decision-time exceptions; the live unresolved count is computed only for affected parcels still needing recovery. Identical network retries retain a submission key, while a new submission after success gets a fresh key.

Fast isolated logic and frontend unit tests:

```powershell
python -m pytest -q tests/test_priority2_logic.py
node --experimental-strip-types --test frontend/lib/simSnapshot.test.mjs frontend/lib/batchCache.test.mjs frontend/tests/researchAnalytics.test.mjs frontend/lib/incidents.test.mjs
```

Re-run the complete API and browser suites before merging. In particular verify a dismissed incident can be re-reported, the original manifest becomes read-only during execution, and its controls return after a simulation reset. Check the customer portal window and verification source after accepting a customer incident. The full integration suite requires a local environment with all dependencies and authorized network settings.
