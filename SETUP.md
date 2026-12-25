# Raahi · Setup & Operations Guide

Raahi runs as a full-stack local logistics platform with:
- **Backend API (`backend/`)**: FastAPI `/api/v1/*` service wrapping `raahi/` optimisation, ML risk prediction, OSRM road-network integration, cost evaluation, and SQLite persistence (`data/raahi.sqlite3`).
- **Operations Dashboard (`frontend/`)**: Next.js 15 App Router, React, TypeScript (strict mode), Tailwind CSS, MapLibre GL JS, Recharts, and TanStack Query.
- **Backup Streamlit Prototype (`app.py`)**: Preserved standalone offline interface.

---

## 1. Prerequisites

- **Python 3.11+** (verified on Python 3.13.4)
- **Node.js 20+** and **npm** (verified on Next.js 15.5.x + React 19 + TypeScript 5.9)
- *(Optional)* **Docker / local OSRM instance** for real OpenStreetMap road-network matrices and turn-by-turn road geometry. Without OSRM, Raahi works 100% offline using Haversine × detour simulation and cached matrices.

---

## 2. Backend Setup & Launch (Windows PowerShell)

```powershell
# From the cloned repository root
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt

# Reproducible, session-isolated synthetic demo. This database is ignored by Git.
$env:RAAHI_PUBLIC_DEMO = "1"
$env:RAAHI_DB_PATH = "data/local-demo.sqlite3"

# Start the FastAPI backend (default port 8000)
.\.venv\Scripts\python.exe -m uvicorn backend.main:app --reload --host 127.0.0.1 --port 8000
```

Interactive OpenAPI docs are available at `http://127.0.0.1:8000/docs` and health status at `http://127.0.0.1:8000/api/v1/health`.

### Optional Backup Streamlit App (Windows PowerShell)

```powershell
.\.venv\Scripts\python.exe -m streamlit run app.py
```

---

## 3. Frontend Setup & Launch (Windows PowerShell)

Open a second PowerShell terminal from the repository root:

```powershell
cd frontend
Copy-Item .env.example .env.local
# In .env.local, keep NEXT_PUBLIC_API_BASE_URL=http://127.0.0.1:8000
npm ci

# Development server (port 3000)
npm run dev
```

Open `http://127.0.0.1:3000` in your browser.
The local frontend and backend origins are already in the API's CORS allowlist. If you use another frontend origin, set `RAAHI_CORS_ORIGINS` to that exact origin before starting the backend. Never put real customer information into the public synthetic demo; its temporary session data is not authenticated or durable.

For a production Next.js build, start from the repository root in a fresh terminal:

```powershell
cd frontend
npm run typecheck
npm run lint
npm run build
npm run start
```

---

## 4. Optional Local OSRM Road Network Setup

Raahi supports any OSRM Table + Route API endpoint (default configurable in the **Cost Simulator** UI or `PATCH /api/v1/scenarios/{scenario_id}/settings`):

1. Download Karnataka / Bengaluru OpenStreetMap `.osm.pbf` extract from Geofabrik.
2. Pre-process with `osrm-backend` (Docker):
   ```powershell
   docker run -t -v "${PWD}:/data" ghcr.io/project-osrm/osrm-backend osrm-extract -p /opt/car.lua /data/karnataka-latest.osm.pbf
   docker run -t -v "${PWD}:/data" ghcr.io/project-osrm/osrm-backend osrm-partition /data/karnataka-latest.osrm
   docker run -t -v "${PWD}:/data" ghcr.io/project-osrm/osrm-backend osrm-customize /data/karnataka-latest.osrm
   docker run -t -i -p 5000:5000 -v "${PWD}:/data" ghcr.io/project-osrm/osrm-backend osrm-routed --algorithm mld /data/karnataka-latest.osrm
   ```
3. In Raahi **Cost Simulator**, set **Routing Provider** to **OSRM OpenStreetMap Road Network**, set **OSRM Endpoint** (e.g. `http://127.0.0.1:5000`), and click **Recalculate All Plans**.
4. If the OSRM server is unreachable, times out, or returns unreachable coordinates (`null`), Raahi automatically falls back to offline Haversine simulation and displays **OSRM Fallback -> Offline** in the UI without losing any active routes or snapshots.

*(Note: OSRM static routing models road geometry and nominal speeds; it does not provide live Bengaluru traffic feeds or motorcycle lane filtering.)*

---

## 5. Automated Verification Commands

Run these from the repository root in a fresh PowerShell terminal:

```powershell
# Complete Python unit + benchmark + FastAPI integration test suite
.\.venv\Scripts\python.exe -m pytest -v

# Frontend TypeScript check, ESLint, and production Next.js build
cd frontend
npm run typecheck
npm run lint
npm run build
```

### Local environment settings

| Setting | Where | Purpose |
| --- | --- | --- |
| `RAAHI_PUBLIC_DEMO=1` | Backend process | Reset to synthetic seed-42 data and isolate browser sessions; use `0` for local non-demo data work. |
| `RAAHI_DB_PATH` | Backend process | SQLite base path; use a disposable local path for the demo. |
| `RAAHI_CORS_ORIGINS` | Backend process | Comma-separated exact additional frontend origins. Local port 3000 is allowed by default. |
| `RAAHI_ALLOW_CSV_UPLOADS` | Backend process | Defaults to disabled in public demo mode; set `1` only for validated, temporary session uploads. |
| `NEXT_PUBLIC_API_BASE_URL` | `frontend/.env.local` | API origin only, with no `/api/v1` path. Use the local backend address above for development. |
| `NEXT_PUBLIC_CARTO_API_KEY` | `frontend/.env.local` | Optional browser-safe map style key. |

The frontend environment file is ignored by Git. Restart Next.js after changing a `NEXT_PUBLIC_*` value. For Render/Vercel deployment, follow `DEPLOYMENT.md`; production builds require an HTTPS API origin.

### Recommended synthetic demonstration

1. Confirm `/api/v1/health` reports `status: ok`, `order_count: 60`, and `dataset_kind: synthetic`.
2. Open Overview and Route Planner; show the seed-42 orders, plan comparison, consolidation, and estimated costs. Label estimates as synthetic projections.
3. Open Live Operations and the sample customer portal link in separate tabs. Start the simulation, pause it, and advance to the next event.
4. In the customer portal, confirm or change availability; return to Live Operations to inspect the incoming request and proposed route change. Accept or reject a proposal, then refresh both tabs to check synchronization.
5. Trigger a traffic or rider disruption and explain the proposal before applying it. Reset the demo for another run.

### Troubleshooting

- **Backend still waking or unavailable:** Check `/api/v1/health` and the backend terminal. The dashboard retries health in the background and offers a Retry connection button. A free hosted service can take time to wake.
- **CORS error:** Check the browser's API origin, `NEXT_PUBLIC_API_BASE_URL`, and the exact frontend origin in `RAAHI_CORS_ORIGINS`. Restart the backend after changing CORS and rebuild/redeploy the frontend after changing a public API base.
- **Live map stops updating:** Live Operations falls back to polling if SSE disconnects or stalls and attempts to reconnect. Confirm `/api/v1/sim/state` responds before troubleshooting the stream.
- **Road routing or tiles unavailable:** The bundled seed-42 demo can use cached road assets. Other scenarios may use the documented offline routing fallback; map tiles can also use the schematic view.
- **Dependency install fails:** Use Python 3.13 with the pinned requirements and Node 20+; run `npm ci` in `frontend` with registry access. An incomplete offline npm cache cannot install this lockfile.
