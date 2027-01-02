"""Optional local browser smoke test with synthetic API and Next dev server.

Requires Playwright's Python package and a local Chrome installation. The API
Uses available loopback ports.
"""

from __future__ import annotations

import atexit
import os
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from urllib.request import urlopen

from playwright.sync_api import sync_playwright


def free_port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return str(sock.getsockname()[1])


api_port, web_port = free_port(), free_port()
API = f"http://127.0.0.1:{api_port}"
BASE = f"http://127.0.0.1:{web_port}"
ROOT = Path(__file__).resolve().parents[1]
CHROME = Path("C:/Program Files/Google/Chrome/Application/chrome.exe")
PAGES = ["/", "/routes", "/live", "/orders", "/risk", "/consolidation", "/simulator", "/business", "/rider", "/benchmarks"]


demo_dir = tempfile.TemporaryDirectory(prefix="raahi-browser-")
demo_db = Path(demo_dir.name) / "demo.sqlite3"
api_env = {**os.environ, "RAAHI_PUBLIC_DEMO": "1", "RAAHI_DB_PATH": str(demo_db),
           "RAAHI_ALLOW_CSV_UPLOADS": "1",
           "RAAHI_PRIVATE_ACCESS": "0", "RAAHI_GPS_ENABLED": "0", "RAAHI_OFFLINE_DEMO": "0",
           "RAAHI_CORS_ORIGINS": BASE}
web_env = {**os.environ, "NEXT_PUBLIC_API_BASE_URL": API, "NEXT_TELEMETRY_DISABLED": "1"}
api_process = subprocess.Popen([sys.executable, "-m", "uvicorn", "backend.main:app", "--host", "127.0.0.1", "--port", api_port, "--no-access-log"], cwd=ROOT, env=api_env)
web_process = subprocess.Popen(["node", str(ROOT / "frontend/node_modules/next/dist/bin/next"), "dev", "--hostname", "127.0.0.1", "--port", web_port], cwd=ROOT / "frontend", env=web_env, stdout=subprocess.DEVNULL, stderr=subprocess.STDOUT)


@atexit.register
def cleanup():
    for process in (web_process, api_process):
        if process.poll() is None:
            process.terminate()
            process.wait(timeout=10)
    demo_dir.cleanup()


def wait_for(url: str) -> None:
    deadline = time.monotonic() + 90
    while time.monotonic() < deadline:
        try:
            with urlopen(url, timeout=3) as response:
                if response.status == 200:
                    return
        except Exception:
            pass
        if api_process.poll() is not None or web_process.poll() is not None:
            raise RuntimeError(f"Server exited before ready: API={api_process.poll()}, Next={web_process.poll()}")
        time.sleep(1)
    raise TimeoutError(f"Local test server did not respond: {url}")


wait_for(API + "/api/v1/health")
wait_for(BASE + "/")


def verify_page(page, route: str) -> None:
    errors: list[str] = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    response = page.goto(BASE + route, wait_until="domcontentloaded", timeout=45_000)
    assert response and response.status == 200, (route, response.status if response else None)
    page.locator("h1").first.wait_for(timeout=30_000)
    assert "Application error" not in page.locator("body").inner_text(), route
    assert not errors, (route, errors)


with sync_playwright() as playwright:
    chrome = str(CHROME)
    disabled = playwright.chromium.launch(executable_path=chrome, headless=True, args=["--disable-webgl"])
    from scripts.incident_browser import verify_incidents, verify_batch_switch
    verify_batch_switch(disabled, BASE)
    verify_incidents(disabled, BASE)
    if "--incidents-only" in sys.argv:
        disabled.close()
        sys.exit(0)
    page = disabled.new_page(viewport={"width": 1440, "height": 900})
    for route in PAGES:
        verify_page(page, route)
        if route in ("/", "/routes", "/live"):
            page.get_by_test_id("schematic-route-map").wait_for(timeout=30_000)
            assert page.get_by_text("Interactive map unavailable. Showing schematic routes.").count() > 0
        if route == "/routes":
            page.get_by_label("Geographical analytics layer").select_option("order_density")
            page.locator('[data-testid="schematic-route-map"] svg circle[opacity="0.35"]').first.wait_for(timeout=30_000)
            page.locator('[data-testid="schematic-route-map"] svg g[role="button"]').first.click()
            page.get_by_role("button", name="Close map selection").wait_for(timeout=10_000)
    page.goto(BASE + "/orders")
    page.get_by_text("Active Orders (60)").wait_for(timeout=30_000)
    page.get_by_text("Page 1 / 4").wait_for()
    page.get_by_role("button", name="Next", exact=True).click()
    assert "Page 2 / 1" not in page.locator("body").inner_text()
    page.get_by_text("Page 2 / 4").wait_for(timeout=30_000)
    search = page.get_by_placeholder("Order or entrance ID...")
    search.fill("NO_SUCH_ORDER")
    page.get_by_text("Active Orders (0)").wait_for(timeout=30_000)
    page.get_by_text("Page 1 / 1").wait_for(timeout=30_000)
    search.fill("")
    page.get_by_text("Active Orders (60)").wait_for(timeout=30_000)
    page.set_viewport_size({"width": 390, "height": 844})
    for route in ("/", "/routes"):
        verify_page(page, route)
        page.get_by_test_id("schematic-route-map").wait_for(timeout=30_000)
    print("PASS: ten pages, WebGL disabled, mobile maps, 60 orders, pagination and filtering")

    unavailable = disabled.new_page()
    unavailable.route("**/api/v1/health", lambda request: request.abort())
    unavailable.goto(BASE, wait_until="domcontentloaded")
    unavailable.get_by_role("button", name="Retry connection").wait_for(timeout=25_000)
    print("PASS: backend unavailable offers bounded retry")

    slow = disabled.new_page()
    def delay_health(request):
        time.sleep(2)
        request.continue_()
    slow.route("**/api/v1/health", delay_health)
    slow.goto(BASE, wait_until="domcontentloaded")
    slow.get_by_text("Connecting to Raahi and loading the active dataset…").wait_for(timeout=10_000)
    slow.get_by_text("Connecting to Raahi and loading the active dataset…").wait_for(state="hidden", timeout=25_000)
    print("PASS: slow backend shows and clears waking status")
    disabled.close()

    failed_init = playwright.chromium.launch(executable_path=chrome, headless=True)
    page = failed_init.new_page()
    page.add_init_script("""(() => { const old = HTMLCanvasElement.prototype.getContext; let calls = 0; HTMLCanvasElement.prototype.getContext = function(kind, ...args) { if (kind === 'webgl' || kind === 'webgl2') { calls += 1; if (calls > 1) return null; } return old.call(this, kind, ...args); }; })();""")
    verify_page(page, "/routes")
    page.get_by_test_id("schematic-route-map").wait_for(timeout=30_000)
    print("PASS: WebGL initialization failure falls back")
    failed_init.close()

    enabled = playwright.chromium.launch(executable_path=chrome, headless=True, args=["--enable-webgl", "--enable-unsafe-swiftshader", "--use-gl=angle", "--use-angle=swiftshader"])
    page = enabled.new_page()
    verify_page(page, "/")
    page.locator("canvas.maplibregl-canvas").wait_for(timeout=30_000)
    page.get_by_role("link", name="Route Planner").first.click()
    page.wait_for_url(BASE + "/routes")
    page.locator("canvas.maplibregl-canvas").wait_for(timeout=30_000)
    verify_page(page, "/live")
    page.locator("canvas.maplibregl-canvas").wait_for(timeout=30_000)
    print("PASS: WebGL enabled maps and client navigation")
    guarded_canvas = page.locator('canvas.maplibregl-canvas[data-raahi-context-guard="ready"]')
    guarded_canvas.wait_for(timeout=30_000)
    guarded_canvas.evaluate("canvas => canvas.dispatchEvent(new Event('webglcontextlost', {cancelable: true}))")
    page.get_by_test_id("schematic-route-map").wait_for(timeout=30_000)
    print("PASS: context loss falls back")
    tile = enabled.new_page()
    tile.route("https://basemaps.cartocdn.com/**", lambda request: request.abort())
    verify_page(tile, "/routes")
    tile.get_by_test_id("map-tile-error").wait_for(timeout=30_000)
    print("PASS: tile failure selects offline MapLibre style")
    enabled.close()
