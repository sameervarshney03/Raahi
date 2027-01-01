"""Run public-mode and mocked-routing regressions without real HTTP egress.

The application's public settings must be exercised without the offline-finale
configuration override. FastAPI TestClient uses an in-process transport; real
httpx transports are replaced with explicit simulated connection failure.
Tests with their own OSRM mocks continue to exercise their supplied responses.
"""
import os
import sys
from unittest.mock import patch

import httpx
import pytest


def blocked(self, request):
    raise httpx.ConnectError("Phase 9 test: external HTTP disabled", request=request)


async def blocked_async(self, request):
    raise httpx.ConnectError("Phase 9 test: external HTTP disabled", request=request)


if __name__ == "__main__":
    os.environ["RAAHI_OFFLINE_DEMO"] = "0"
    with patch.object(httpx.HTTPTransport, "handle_request", blocked), patch.object(
            httpx.AsyncHTTPTransport, "handle_async_request", blocked_async):
        raise SystemExit(pytest.main(sys.argv[1:]))
