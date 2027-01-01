"""Run a completely local, isolated Raahi finale demo. Ctrl+C stops both servers."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import tempfile
import time
from urllib.request import urlopen

ROOT = Path(__file__).resolve().parents[1]
FRONTEND = ROOT / "frontend"
API = "http://127.0.0.1:8000"
WEB = "http://127.0.0.1:3000"


def assert_free(port: int) -> None:
    with socket.socket() as sock:
        if sock.connect_ex(("127.0.0.1", port)) == 0:
            raise RuntimeError(f"Port {port} is already in use. Stop the existing server first.")


def require_files(directory: Path, names: list[str]) -> Path:
    directory = directory.resolve()
    missing = [name for name in names if not (directory / name).is_file()]
    if missing:
        raise ValueError(f"Missing required local inputs in {directory}: {', '.join(missing)}")
    return directory


def wait_for(url: str, children, timeout: int = 90):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if any(p.poll() is not None for p in children):
            raise RuntimeError("Local server stopped early. See logs.")
        try:
            with urlopen(url, timeout=5) as response:
                if response.status == 200:
                    return response.read()
        except (OSError, TimeoutError):
            time.sleep(0.5)
    raise TimeoutError(f"Local server did not become ready: {url}")


def main(args):
    from raahi.regions import REGIONS
    region = require_files(args.regional, ["all_cities/manifest.json",
        *[f"all_cities/amazon_{k}_scenario_orders.csv" for k in REGIONS],
        "bengaluru/bengaluru_amazon_informed_SYNTHETIC_orders.csv"])
    risk = require_files(args.risk, ["amazon_risk_evaluation.json", "amazon_sample_screening.json"])
    routing = require_files(args.routing, ["amazon_routing_evaluation.json"])
    node = shutil.which("node")
    next_cli = FRONTEND / "node_modules/next/dist/bin/next"
    if not node or not next_cli.is_file():
        raise RuntimeError("Install Node.js and run npm ci in frontend before the event.")
    for port in (8000,3000):
        assert_free(port)
    workdir = Path(tempfile.mkdtemp(prefix="raahi-finale-", dir=args.run_dir.resolve()))
    env = {
        **os.environ,
        "RAAHI_PUBLIC_DEMO": "0", "RAAHI_PRIVATE_ACCESS": "0", "RAAHI_GPS_ENABLED": "0",
        "RAAHI_OFFLINE_DEMO": "1", "RAAHI_DB_PATH": str(workdir / "demo.sqlite"),
        "RAAHI_REGIONAL_DATA_DIR": str(region), "RAAHI_AMAZON_RISK_DIR": str(risk),
        "RAAHI_AMAZON_ROUTING_DIR": str(routing),
        "NEXT_PUBLIC_API_BASE_URL": API, "NEXT_PUBLIC_RAAHI_OFFLINE_MAP": "1",
        "NEXT_TELEMETRY_DISABLED": "1", "RAAHI_LOCAL_DEMO_BUILD": "1",
        "NEXT_DIST_DIR": ".next-finale-local" if args.production else ".next-finale-dev",
    }
    children = []
    logfiles = []
    try:
        if args.production:
            print("Building offline local production frontend. No deployment.", flush=True)
            subprocess.run([node,str(next_cli),"build"],cwd=FRONTEND,env=env,check=True)
        for label, command, cwd in [
            ("backend", [sys.executable,"-m","uvicorn","backend.main:app","--host","127.0.0.1","--port","8000"], ROOT),
            ("frontend", [node,str(next_cli),"start" if args.production else "dev","--hostname","127.0.0.1","--port","3000"], FRONTEND),
        ]:
            stream=(workdir / f"{label}.log").open("wb")
            logfiles.append(stream)
            children.append(subprocess.Popen(command,cwd=cwd,env=env,stdout=stream,stderr=subprocess.STDOUT))
        health=json.loads(wait_for(API+"/api/v1/health",children))
        regions=json.loads(wait_for(API+"/api/v1/regions",children))
        risk_evidence=json.loads(wait_for(API+"/api/v1/risk/amazon-evidence",children))
        routing_evidence=json.loads(wait_for(API+"/api/v1/benchmarks/amazon-routing",children))
        if health["order_count"]!=60 or not all(r["available"] for r in regions["regions"]) or not risk_evidence["available"] or not routing_evidence["available"]:
            raise RuntimeError("Demo preflight failed. Verify input folders and logs.")
        if args.warm:
            for page in ("/","/routes","/risk","/benchmarks","/analytics","/live"):
                wait_for(WEB+page,children)
        else:
            wait_for(WEB,children)
        print(f"READY: {WEB} | 7 scenarios | Amazon risk and routing evidence | logs: {workdir}",flush=True)
        print("Keep this terminal open during the demo. Press Ctrl+C to stop.",flush=True)
        while all(p.poll() is None for p in children):
            time.sleep(1)
        raise RuntimeError("A demo server exited.")
    except KeyboardInterrupt:
        print("\nStopping local demo.",flush=True)
    finally:
        for p in children:
            if p.poll() is None:
                p.terminate()
        for p in children:
            try:
                p.wait(timeout=5)
            except subprocess.TimeoutExpired:
                p.kill()
        for stream in logfiles:
            stream.close()
        print(f"Logs and isolated demo database retained at {workdir}",flush=True)


if __name__ == "__main__":
    sys.path.insert(0,str(ROOT))
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--regional",type=Path,required=True)
    parser.add_argument("--risk",type=Path,required=True)
    parser.add_argument("--routing",type=Path,required=True)
    parser.add_argument("--run-dir",type=Path,default=Path(tempfile.gettempdir()))
    parser.add_argument("--production",action="store_true",help="Build and serve local production frontend instead of dev.")
    parser.add_argument("--warm",action="store_true",help="Prewarm six demo pages before presenting.")
    main(parser.parse_args())
