"""FastAPI application entrypoint for Raahi Last-Mile Delivery Optimisation Platform."""

from __future__ import annotations

import os
import asyncio
import shutil
import time
from collections import defaultdict, deque
from contextlib import asynccontextmanager, suppress
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from backend.access import install_private_access
from backend.config import is_csv_upload_allowed, is_public_demo, session_ttl_seconds
from backend.demo_sessions import DemoSessions
from backend.gps import GpsTracker
from backend.routers.v1 import router as v1_router
from backend.services.engine import BASE_DIR, DEFAULT_DB_PATH, RaahiService


def create_app(db_path: Path | str | None = None) -> FastAPI:
    resolved_db = Path(db_path or os.environ.get("RAAHI_DB_PATH", str(DEFAULT_DB_PATH)))
    if not resolved_db.is_absolute():
        resolved_db = BASE_DIR / resolved_db

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        public_demo = is_public_demo()
        app.state.raahi_service = RaahiService(db_path=resolved_db)
        app.state.gps_tracker = GpsTracker()
        if public_demo:
            template_db = resolved_db.parent / "raahi_template.sqlite3"
            shutil.copyfile(resolved_db, template_db)
            app.state.demo_sessions = DemoSessions(
                template_db,
                ttl_seconds=session_ttl_seconds(),
            )
        async def purge_gps_periodically() -> None:
            while True:
                await asyncio.sleep(30)
                app.state.gps_tracker.purge_expired()

        gps_cleanup = asyncio.create_task(purge_gps_periodically())
        yield
        gps_cleanup.cancel()
        with suppress(asyncio.CancelledError):
            await gps_cleanup
        sessions = getattr(app.state, "demo_sessions", None)
        if sessions is not None:
            sessions.close_all()
        app.state.gps_tracker.clear()
        app.state.raahi_service.close()

    app = FastAPI(
        title="Raahi Last-Mile Optimisation API",
        version="1.0.0",
        description=(
            "Versioned REST API wrapping Raahi's vehicle routing (PyVRP), "
            "shared-entrance consolidation, OSRM road-network matrix/geometry, "
            "ML first-attempt failure risk, and auditable rupee cost ledger."
        ),
        lifespan=lifespan,
    )

    local_origins = ["http://localhost:3000", "http://127.0.0.1:3000"]
    origins = (
        [] if os.getenv("RAAHI_PRIVATE_ACCESS") == "1" and os.getenv("RAAHI_PRIVATE_ALLOW_HTTP_LOOPBACK") != "1"
        else local_origins
    )
    origins.extend(origin.strip().rstrip("/") for origin in os.getenv("RAAHI_CORS_ORIGINS", "").split(",") if origin.strip())

    if is_public_demo():
        # One instance is used by the Render demo. These limits bound expensive public work.
        recent: deque[float] = deque()
        upload_recent_by_session: dict[str, deque[float]] = defaultdict(deque)
        review_recent_by_session: dict[str, deque[float]] = defaultdict(deque)
        expensive = {
            "/api/v1/optimise",
            "/api/v1/replan",
            "/api/v1/demo/load",
            "/api/v1/demo/reset",
            "/api/v1/scenarios",
            "/api/v1/confirmations",
            "/api/v1/demo-mode/step",
            "/api/v1/orders/upload",
            "/api/v1/riders/validate",
            "/api/v1/alternatives/collection",
            "/api/v1/alternatives/walking",
            "/api/v1/alternatives/balance",
        }

        @app.middleware("http")
        async def public_demo_limits(request: Request, call_next):
            path = request.url.path
            if path in {"/api/v1/orders/upload", "/api/v1/orders/address-review", "/api/v1/riders/validate"} and request.method == "POST":
                if not is_csv_upload_allowed():
                    return JSONResponse({"detail": "Uploads are disabled on the public synthetic demo."}, status_code=403)
                sess_key = (
                    request.headers.get("X-Raahi-Session")
                    or request.query_params.get("session_id")
                    or (request.client.host if request.client else "anonymous")
                )
                now = time.monotonic()
                is_review = path == "/api/v1/orders/address-review"
                sess_q = (review_recent_by_session if is_review else upload_recent_by_session)[sess_key]
                while sess_q and sess_q[0] <= now - 60:
                    sess_q.popleft()
                limit = 10 if is_review else 5
                if len(sess_q) >= limit:
                    return JSONResponse(
                        {"detail": (
                            "CSV review rate limit exceeded (10 reviews per minute per session). Please wait before retrying."
                            if is_review else
                            "CSV upload rate limit exceeded (5 uploads per minute per session). Please wait before retrying."
                        )},
                        status_code=429,
                    )
                sess_q.append(now)

            is_expensive = (
                path in expensive
                or (path.startswith("/api/v1/regions/") and path.endswith("/load"))
                or path.endswith("/settings")
                or path.startswith("/api/v1/disruptions/")
                or path.startswith("/api/v1/incidents/") and path.endswith("/propose-recovery")
                or (path.startswith("/api/v1/customer/track/") and path.endswith("/action"))
            )
            if request.method in {"POST", "PATCH"} and is_expensive:
                now = time.monotonic()
                while recent and recent[0] <= now - 60:
                    recent.popleft()
                if len(recent) >= 12:
                    return JSONResponse({"detail": "Demo calculation limit reached; retry in a minute."}, status_code=429)
                recent.append(now)
            return await call_next(request)

    @app.middleware("http")
    async def prevent_gps_response_cache(request: Request, call_next):
        response = await call_next(request)
        if request.url.path.startswith(("/api/v1/gps/", "/api/v1/incidents")):
            response.headers["Cache-Control"] = "no-store, private"
            response.headers["Pragma"] = "no-cache"
        return response

    install_private_access(app, origins)

    app.add_middleware(
        CORSMiddleware,
        allow_origins=origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    app.include_router(v1_router)

    @app.get("/")
    def root() -> dict[str, str]:
        return {"service": "raahi-backend", "docs": "/docs", "api": "/api/v1/health"}

    return app


app = create_app()
