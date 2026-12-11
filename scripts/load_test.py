"""Reproducible load test for POST /api/triage reporting real throughput and latency limits."""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import httpx
import numpy as np
import psutil

_SAMPLE_TICKETS = (
    "Hi, I'm Alice (alice@acme.io). SSO SAML callback returns 401 on 10.0.0.5.",
    "Enterprise checkout declined all cards with 502 gateway error.",
    "Analytics dashboard queries hang for 18 seconds before timing out.",
    "Clicking Save on alert rules throws HTTP 500 TypeError in web UI.",
    "How do we configure webhook retries in workspace settings?",
)


async def _run_level(
    base_url: str,
    concurrency: int,
    total_requests: int,
) -> dict[str, float | int]:
    latencies_ms: list[float] = []
    status_counts: dict[int, int] = {}
    errors = 0
    sem = asyncio.Semaphore(concurrency)

    limits = httpx.Limits(max_connections=concurrency + 10, max_keepalive_connections=concurrency)
    async with httpx.AsyncClient(base_url=base_url, timeout=15.0, limits=limits) as client:
        async def _one(idx: int) -> None:
            nonlocal errors
            payload = {"text": f"[load-{idx}] {_SAMPLE_TICKETS[idx % len(_SAMPLE_TICKETS)]}"}
            async with sem:
                t0 = time.perf_counter()
                try:
                    resp = await client.post("/api/triage", json=payload)
                    dt_ms = (time.perf_counter() - t0) * 1000.0
                    latencies_ms.append(dt_ms)
                    status_counts[resp.status_code] = status_counts.get(resp.status_code, 0) + 1
                    if resp.status_code >= 400:
                        errors += 1
                except Exception:
                    errors += 1

        t_start = time.perf_counter()
        await asyncio.gather(*(_one(i) for i in range(total_requests)))
        wall_s = time.perf_counter() - t_start

    arr = np.asarray(latencies_ms, dtype=float) if latencies_ms else np.array([0.0])
    return {
        "concurrency": concurrency,
        "requests": total_requests,
        "wall_seconds": round(wall_s, 3),
        "rps": round(total_requests / max(wall_s, 1e-6), 2),
        "ok_200": status_counts.get(200, 0),
        "errors": errors,
        "status_counts": status_counts,
        "p50_ms": round(float(np.percentile(arr, 50)), 2),
        "p95_ms": round(float(np.percentile(arr, 95)), 2),
        "p99_ms": round(float(np.percentile(arr, 99)), 2),
        "max_ms": round(float(np.max(arr)), 2),
    }


def _wait_for_server(url: str, timeout_s: float = 15.0) -> None:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        try:
            r = httpx.get(f"{url}/health", timeout=1.0)
            if r.status_code == 200:
                return
        except Exception:
            pass
        time.sleep(0.2)
    raise RuntimeError(f"Server did not become healthy at {url} within {timeout_s}s")


def main() -> None:
    parser = argparse.ArgumentParser(description="Load test the triage API.")
    parser.add_argument("--base-url", type=str, default="http://127.0.0.1:8011")
    parser.add_argument("--self-contained", action="store_true", help="Spawn temporary uvicorn.")
    parser.add_argument("--levels", type=str, default="1,10,25,50")
    parser.add_argument("--requests-per-level", type=int, default=100)
    parser.add_argument("--out", type=Path, default=Path("data/artifacts/load_test_report.json"))
    args = parser.parse_args()

    levels = [int(x.strip()) for x in args.levels.split(",") if x.strip()]
    proc: subprocess.Popen[str] | None = None
    tmp_dir: tempfile.TemporaryDirectory[str] | None = None

    try:
        if args.self_contained:
            tmp_dir = tempfile.TemporaryDirectory()
            db_path = Path(tmp_dir.name) / "load_test.db"
            env = os.environ.copy()
            env["DATABASE_URL"] = str(db_path)
            env["RATE_LIMIT_PER_MINUTE"] = "100000"
            env["LOG_LEVEL"] = "WARNING"

            port = int(args.base_url.rsplit(":", 1)[-1])
            proc = subprocess.Popen(
                [
                    sys.executable,
                    "-m",
                    "uvicorn",
                    "triage_app.api.app:app",
                    "--host",
                    "127.0.0.1",
                    "--port",
                    str(port),
                    "--log-level",
                    "warning",
                ],
                env=env,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
            )
            _wait_for_server(args.base_url)

        # Warm-up request
        httpx.post(
            f"{args.base_url}/api/triage",
            json={"text": "Warm-up ticket for load test."},
            timeout=10.0,
        )

        results = []
        for conc in levels:
            res = asyncio.run(_run_level(args.base_url, conc, args.requests_per_level))
            if proc is not None:
                try:
                    res["server_rss_mb"] = round(
                        psutil.Process(proc.pid).memory_info().rss / (1024 * 1024), 1
                    )
                except psutil.Error:
                    pass
            results.append(res)

        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(json.dumps({"results": results}, indent=2), encoding="utf-8")

        print("| Concurrency | Requests | RPS | OK | Errors | p50 (ms) | p95 (ms) | p99 (ms) |")
        print("|---:|---:|---:|---:|---:|---:|---:|---:|")
        for r in results:
            print(
                f"| {r['concurrency']} | {r['requests']} | {r['rps']:.1f} | {r['ok_200']} | "
                f"{r['errors']} | {r['p50_ms']:.2f} | {r['p95_ms']:.2f} | {r['p99_ms']:.2f} |"
            )
    finally:
        if proc is not None:
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
        if tmp_dir is not None:
            tmp_dir.cleanup()


if __name__ == "__main__":
    main()
