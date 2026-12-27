"""Opt-in private workspace access, independent of the public synthetic demo.

Tokens are provisioned out of band; only SHA-256 digests are configured.
Sessions are opaque, short lived, and stored in memory for a single instance.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import secrets
import threading
import time
from collections import deque
from dataclasses import dataclass

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from backend.config import is_public_demo

COOKIE = "raahi_private_session"
TTL = 8 * 60 * 60
HEX = re.compile(r"[0-9a-f]{64}")
TOKEN = re.compile(r"[A-Za-z0-9_-]{43}")
OPEN = {("GET", "/api/v1/auth/session"), ("POST", "/api/v1/auth/login"),
        ("POST", "/api/v1/auth/logout")}
RIDER = {("GET", "/api/v1/auth/rider/manifest"), ("POST", "/api/v1/auth/rider/outcome")}
# These existing routes have their own independent GPS bearer-role checks.
GPS = {
    ("GET", "/api/v1/gps/rider/me"), ("POST", "/api/v1/gps/rider/location"),
    ("POST", "/api/v1/gps/rider/stop"), ("POST", "/api/v1/gps/rider/outcome"),
    ("POST", "/api/v1/gps/rider/problem"), ("GET", "/api/v1/gps/dispatcher/locations"),
    ("GET", "/api/v1/gps/dispatcher/problems"),
}


@dataclass(frozen=True)
class Principal:
    role: str
    rider_id: str | None = None


class LoginRequest(BaseModel):
    token: str = Field(min_length=1, max_length=128)


class PrivateAccess:
    def __init__(self):
        mode = os.getenv("RAAHI_PRIVATE_ACCESS", "0")
        if mode not in {"0", "1"}:
            raise ValueError("RAAHI_PRIVATE_ACCESS must be 0 or 1.")
        self.enabled = mode == "1"
        self.allow_loopback = os.getenv("RAAHI_PRIVATE_ALLOW_HTTP_LOOPBACK", "0") == "1"
        self.credentials: dict[str, Principal] = {}
        self.sessions: dict[str, tuple[Principal, float]] = {}
        self.recent: deque[float] = deque()
        self.lock = threading.RLock()
        if not self.enabled:
            return
        if is_public_demo():
            raise ValueError("Private access and public demo modes are mutually exclusive.")
        dispatcher = os.getenv("RAAHI_PRIVATE_DISPATCHER_TOKEN_HASH", "")
        try:
            riders = json.loads(os.getenv("RAAHI_PRIVATE_RIDER_TOKEN_HASHES", "{}"))
        except (TypeError, ValueError):
            raise ValueError("Invalid private rider token configuration.") from None
        if not HEX.fullmatch(dispatcher) or not isinstance(riders, dict):
            raise ValueError("Private access requires a valid dispatcher token digest.")
        self.credentials[dispatcher] = Principal("dispatcher")
        for rid, digest in riders.items():
            if (not re.fullmatch(r"R[1-9][0-9]*", rid) or not isinstance(digest, str)
                    or not HEX.fullmatch(digest) or digest in self.credentials):
                raise ValueError("Private rider token digests must be valid and distinct.")
            self.credentials[digest] = Principal("rider", rid)

    def transport_allowed(self, request: Request) -> bool:
        return request.url.scheme == "https" or (
            self.allow_loopback and request.client is not None
            and request.client.host in {"127.0.0.1", "::1"}
            and request.url.hostname in {"localhost", "127.0.0.1", "::1"}
        )

    def _purge(self, now: float) -> None:
        self.sessions = {key: value for key, value in self.sessions.items() if value[1] > now}

    def principal(self, request: Request) -> Principal | None:
        token = request.cookies.get(COOKIE, "")
        if not TOKEN.fullmatch(token):
            return None
        key = hashlib.sha256(token.encode("ascii")).hexdigest()
        with self.lock:
            self._purge(time.monotonic())
            session = self.sessions.get(key)
            return session[0] if session else None

    def login(self, request: Request, token: str) -> tuple[str, Principal]:
        now = time.monotonic()
        with self.lock:
            while self.recent and self.recent[0] <= now - 60:
                self.recent.popleft()
            if len(self.recent) >= 15:
                raise HTTPException(429, "Too many sign-in attempts. Wait a minute.")
            self.recent.append(now)
            if not TOKEN.fullmatch(token):
                raise HTTPException(401, "Invalid access token.")
            digest = hashlib.sha256(token.encode("ascii")).hexdigest()
            principal = next((p for key, p in self.credentials.items()
                              if hmac.compare_digest(key, digest)), None)
            if principal is None:
                raise HTTPException(401, "Invalid access token.")
            self.logout(request)
            self._purge(now)
            if len(self.sessions) >= 1000:
                raise HTTPException(503, "Private session limit reached.")
            key = secrets.token_urlsafe(32)
            self.sessions[hashlib.sha256(key.encode("ascii")).hexdigest()] = (principal, now + TTL)
            return key, principal

    def logout(self, request: Request) -> None:
        token = request.cookies.get(COOKIE, "")
        if TOKEN.fullmatch(token):
            with self.lock:
                self.sessions.pop(hashlib.sha256(token.encode("ascii")).hexdigest(), None)


def install_private_access(app: FastAPI, origins: list[str]) -> None:
    access = PrivateAccess()
    app.state.private_access = access

    def status(principal: Principal | None) -> dict:
        return {"enabled": access.enabled, "role": principal.role if principal else None,
                "rider_id": principal.rider_id if principal else None}

    @app.get("/api/v1/auth/session")
    def auth_status(request: Request):
        return JSONResponse(status(access.principal(request) if access.enabled else None),
                            headers={"Cache-Control": "no-store"})

    @app.post("/api/v1/auth/login")
    def auth_login(data: LoginRequest, request: Request):
        if not access.enabled:
            raise HTTPException(404, "Private access is disabled.")
        token, principal = access.login(request, data.token)
        response = JSONResponse(status(principal), headers={"Cache-Control": "no-store"})
        response.set_cookie(COOKIE, token, max_age=TTL, httponly=True,
                            secure=request.url.scheme == "https", samesite="strict", path="/api/v1")
        return response

    @app.post("/api/v1/auth/logout")
    def auth_logout(request: Request):
        access.logout(request)
        response = JSONResponse(status(None), headers={"Cache-Control": "no-store"})
        response.delete_cookie(COOKIE, path="/api/v1", secure=request.url.scheme == "https",
                               httponly=True, samesite="strict")
        return response

    @app.middleware("http")
    async def workspace_gate(request: Request, call_next):
        path = request.url.path
        if not access.enabled or not (path == "/api/v1" or path.startswith("/api/v1/")):
            return await call_next(request)
        def denied(code, message):
            return JSONResponse({"detail": message}, status_code=code, headers={"Cache-Control": "no-store"})
        if not access.transport_allowed(request):
            return denied(403, "Private access requires HTTPS.")
        # Protect state-changing cookie requests against cross-origin submission.
        # A same-origin request or a deliberately configured browser origin is allowed.
        origin = request.headers.get("origin")
        if request.method not in {"GET", "HEAD", "OPTIONS"} and origin:
            if origin not in origins and origin != str(request.base_url).rstrip("/"):
                return denied(403, "Untrusted request origin.")
        pair = (request.method, path)
        if pair not in OPEN and pair not in GPS:
            principal = access.principal(request)
            if principal is None:
                return denied(401, "Sign in to the private workspace.")
            request.state.private_principal = principal
            if principal.role == "rider" and pair not in RIDER:
                return denied(403, "This operation is restricted to dispatchers.")
        response = await call_next(request)
        response.headers["Cache-Control"] = "no-store, private"
        return response
