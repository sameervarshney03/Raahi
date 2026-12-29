# Raahi deployment: Vercel frontend and Render API

This configuration deploys a **synthetic demonstration**, with one FastAPI process and separate ephemeral SQLite stores for concurrent browser sessions. It is not a durable, authenticated production data service. Do not put real customer data in the public demo.

## Render API

1. Connect this repository to Render and create a Blueprint using the repository-root `render.yaml`. It defines a Python web service named `raahi-api` on the Free plan. The repository root is the service root.
2. Set `RAAHI_CORS_ORIGINS` to the exact Vercel production origin, such as `https://raahi.example.com` or `https://your-project.vercel.app`. Add any preview origin you intend to use, separated by commas. Omit paths and trailing slashes. Redeploy after changing it.
3. The Blueprint pins Python 3.13.4. Its build command is `python -m pip install --upgrade pip && python -m pip install --only-binary=:all: -r requirements-render.txt`. Its start command is `uvicorn backend.main:app --host 0.0.0.0 --port $PORT --workers 1`. Render supplies `PORT`; do not set a fixed port. The root `requirements.txt` includes the full local Streamlit and test stack; `requirements-render.txt` pins only the API runtime packages.
4. Check `https://<service>.onrender.com/api/v1/health`: expect `status: ok`, `order_count: 60`, `risk_model_available: true`, and `routing_mode: osrm_cached`. Startup creates a clean SQLite database from synthetic fixtures and the bundled JSON plan snapshot, then copies it for each browser session. The default risk model loads once from the bundled synthetic artifact, without training during startup. The source dataset is `data/demo/historical_attempts.csv`.

The bundled `data/precomputed` files contain a seed-42 JSON plan snapshot, risk model, verified OSRM distance/duration matrix, and verified road geometries for the default demo plans. Runtime SQLite databases are excluded from Git. The road files are selected by location and route hashes, so changed scenarios cannot reuse mismatched geometry. Refresh these trusted synthetic assets with `python -m scripts.build_deployment_assets` while the public OSRM service is available. The script fails if any requested road asset falls back to schematic routing. Local and Render demos use the same model, matrix, solver, and cost formulas when `RAAHI_PUBLIC_DEMO=1` locally.

The pinned [PyVRP 0.14.1](https://pypi.org/project/pyvrp/0.14.1/) and [scikit-learn 1.10.0](https://pypi.org/project/scikit-learn/1.10.0/) releases publish CPython 3.13 Linux x86-64 wheels. The wheel-only install fails during build if any required Linux wheel is missing, rather than trying to compile a package on Render.

## Vercel frontend

1. Import the same repository as a Vercel project. Set **Root Directory** to `frontend`, **Framework Preset** to Next.js, **Install Command** to `npm ci`, **Build Command** to `npm run build`, and **Output Directory** to the Next.js default (leave the override empty). Use Node.js 22.x.
2. Set `NEXT_PUBLIC_API_BASE_URL` to the Render HTTPS origin, without `/api/v1` or a trailing slash. Set `NEXT_PUBLIC_CARTO_API_KEY` if using an authenticated CARTO style. Both are exposed to browsers and baked into the build. Redeploy the frontend after changing either.
   Vercel builds fail if `NEXT_PUBLIC_API_BASE_URL` is absent or is not an HTTPS origin.
3. Use the deployed `/customer/track/<token>` path on the Vercel origin for the customer portal. All REST, download, customer, simulation, and SSE URLs derive from the API base. A random browser session ID isolates each visitor's scenario, simulation, and outcomes; a customer token still resolves to its originating session. The frontend shows backend wake-up status, retries health requests, and falls back to polling when SSE fails or stalls. The map falls back to its schematic style when CARTO is unavailable.

## Environment variables

| Variable | Service | Required | Value / behavior |
| --- | --- | --- | --- |
| `PYTHON_VERSION` | Render | Set by Blueprint | `3.13.4`; also pinned in `.python-version` |
| `PORT` | Render | Supplied by Render | Dynamic listening port; do not set manually |
| `RAAHI_DB_PATH` | Render | Set by Blueprint | `/tmp/raahi.sqlite3`; base path for the clean template and per-session ephemeral databases |
| `RAAHI_PUBLIC_DEMO` | Render | Set by Blueprint | `1`; resets to synthetic data at startup, isolates browser sessions, limits costly requests |
| `RAAHI_ALLOW_CSV_UPLOADS` | Render | Set by Blueprint | `0`; disables public CSV uploads. Set `1` explicitly for a controlled session-isolated CSV demonstration, and do not upload private data. |
| `RAAHI_SESSION_TTL_SECONDS` | Render | Set by Blueprint | `1800`; expires idle session SQLite files and per-session routing caches |
| `RAAHI_ALLOWED_OSRM_URLS` | Render | Set by Blueprint | Exact comma-separated HTTPS OSRM origins approved in public mode; default `https://router.project-osrm.org` |
| `RAAHI_CORS_ORIGINS` | Render | **Set in dashboard** | Comma-separated exact frontend origins; localhost ports 3000 are additionally allowed |
| `NEXT_PUBLIC_API_BASE_URL` | Vercel | **Set in dashboard** | Render HTTPS origin; localhost fallback applies only to local development |
| `NEXT_PUBLIC_CARTO_API_KEY` | Vercel | Optional | Public CARTO browser key; absent key uses unauthenticated style / schematic fallback |
| `NEXT_DIST_DIR` | Vercel | Optional | Custom Next.js build directory; normally unset |

The scenario setting `osrm_base_url` controls routing. In public mode only exact values in `RAAHI_ALLOWED_OSRM_URLS` with the `driving` profile are accepted. Local development can continue using custom OSRM endpoints.

## Public demo safeguards and limits

Public mode resets the clean template at each process start and exposes synthetic fixtures by default. Each browser gets an independent SQLite store and per-session travel cache directory, with at most 32 active sessions per process and automatic cleanup after `RAAHI_SESSION_TTL_SECONDS` idle seconds; session state is lost on restart. When `RAAHI_ALLOW_CSV_UPLOADS=1`, visitors may upload temporary custom `.csv` batches into their own browser session only (never altering the global dataset or another visitor's session). CSV uploads are strictly capped at 2 MB, 200 orders, `.csv` filenames, and 5 upload attempts per minute per session alongside 12/min global costly-request limits. Expensive public requests are limited to 12 per minute per process; the optimisation queue accepts at most two active jobs, and synchronous `/optimise` calls are rejected. These are basic demo controls, not user authentication or distributed rate limiting. Use an authenticated service and durable database before handling private or business-critical data.

The Render Free service [spins down after 15 idle minutes and loses local SQLite changes on restart, redeploy, or spin-down](https://render.com/docs/free). A cold start may take around a minute despite the bundled model, routes, and plan snapshot. Free instances have limited compute and monthly usage. Keep a single API worker for the SQLite-backed session state. A persistent disk requires a paid Render service; moving to Postgres would require a storage implementation change. `NEXT_PUBLIC_*` values are [included in the Vercel browser bundle at build time](https://vercel.com/docs/environment-variables), so the CARTO key must be a browser-safe key.

The default public OSRM endpoint is a demonstration service and may be unavailable or rate limited. The bundled seed-42 demo works without it; changed scenarios fall back to offline routing when their live OSRM request fails. CARTO style access can also be quota limited; the map provides a schematic fallback.

Vercel's [Hobby plan has usage caps](https://vercel.com/docs/plans/hobby) and is [limited to personal, non-commercial use](https://vercel.com/legal/terms). Use an appropriate paid plan for a commercial deployment. The dynamic customer tracking page may consume Vercel Function usage even though most dashboard routes are statically rendered.

## Local verification

Run `python -m pytest -q` from the repository root and `npm run typecheck`, `npm run lint`, and `npm run build` from `frontend`. For a clean startup, use a new temporary `RAAHI_DB_PATH`, set `RAAHI_PUBLIC_DEMO=1`, start the Uvicorn command with a local test `PORT`, and inspect `/api/v1/health`. A local passing run verifies application behavior, not a live Render or Vercel deployment.
