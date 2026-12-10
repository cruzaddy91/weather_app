"""S8: measure the 2025 course build and the rebuild the same way, for the before and after page.

    make before-after     # about 2 minutes; live calls to weather.gov and Nominatim

One page view is the server-side work behind it: the 2025 Streamlit script run end to end (its
AppTest harness), against GET /v1/weather on the FastAPI app, both for the 2025 default location.
Both are instrumented at the HTTP client (requests for 2025, httpx for the rebuild), so calls and
bytes are counted identically: bytes received on the wire (compressed when the server gzips) and
bytes the code then parses. Cold is a fresh process state; warm is the next view right after (in
2025, any widget change reruns the script). Each figure is the median of RUNS runs.

Writes web/src/lib/before-after.json (the page imports it; no number on the page is typed by hand)
and docs/BEFORE_AFTER.md.
"""

import asyncio
import json
import os
import pathlib
import platform
import statistics
import subprocess
import sys
import textwrap
import time
from collections import Counter
from urllib.parse import urlsplit

ROOT = pathlib.Path(__file__).resolve().parents[1]
QUERY = "Salt Lake City, UT"  # the 2025 app's default location
RUNS = 3
PAUSE_S = (
    2.0  # between runs: the 2025 code never throttles Nominatim, so this script does
)

sys.path[:0] = [str(ROOT / "api"), str(ROOT / "model"), str(ROOT / "legacy")]


class Meter:
    """Calls and bytes per upstream host, for whichever client is patched in."""

    def __init__(self):
        self.calls: Counter = Counter()
        self.wire: Counter = Counter()
        self.body: Counter = Counter()

    def add(self, url: str, wire: int, body: int):
        # wire: bytes received (compressed when the server gzips); body: bytes the code then parses
        host = urlsplit(str(url)).hostname or "?"
        self.calls[host] += 1
        self.wire[host] += wire
        self.body[host] += body

    def reset(self):
        self.calls.clear()
        self.wire.clear()
        self.body.clear()

    def read(self) -> dict:
        return {
            "calls": sum(self.calls.values()),
            "wire": sum(self.wire.values()),
            "body": sum(self.body.values()),
            "hosts": dict(sorted(self.calls.items())),
        }


def view_2025(meter: Meter) -> tuple[dict, dict]:
    import requests.adapters
    from streamlit.testing.v1 import AppTest

    real = requests.adapters.HTTPAdapter.send

    def send(self, request, *a, **kw):
        resp = real(self, request, *a, **kw)
        body = len(
            resp.content
        )  # reads the stream, so raw.tell() is the bytes received
        meter.add(request.url, resp.raw.tell(), body)
        return resp

    requests.adapters.HTTPAdapter.send = send
    try:
        at = AppTest.from_file(
            str(ROOT / "legacy" / "weather_app.py"), default_timeout=120
        )
        out = []
        for _ in range(2):  # cold, then the rerun any interaction triggers
            meter.reset()
            t0 = time.perf_counter()
            at.run()
            ms = (time.perf_counter() - t0) * 1000
            errors = [e.value for e in at.error] + [str(e.value) for e in at.exception]
            if errors:
                raise RuntimeError(f"2025 app errored: {errors[0][:200]}")
            out.append(meter.read() | {"ms": round(ms)})
        return out[0], out[1]
    finally:
        requests.adapters.HTTPAdapter.send = real


def view_rebuild(meter: Meter) -> tuple[dict, dict]:
    import httpx
    from fastapi.testclient import TestClient

    real = httpx.AsyncClient.send

    async def send(self, request, *a, **kw):
        resp = await real(self, request, *a, **kw)
        body = len(await resp.aread())
        meter.add(request.url, resp.num_bytes_downloaded, body)
        return resp

    httpx.AsyncClient.send = send
    try:
        from weather_api.main import app

        out = []
        with TestClient(app) as client:  # runs the lifespan: a fresh, empty cache
            for _ in range(2):
                meter.reset()
                t0 = time.perf_counter()
                r = client.get("/v1/weather", params={"q": QUERY})
                ms = (time.perf_counter() - t0) * 1000
                r.raise_for_status()
                out.append(
                    meter.read() | {"ms": round(ms), "cached": r.json()["cached"]}
                )
        return out[0], out[1]
    finally:
        httpx.AsyncClient.send = real


def median(views: list[dict]) -> dict:
    hosts: dict = {}
    for v in views:
        for h, n in v["hosts"].items():
            hosts.setdefault(h, []).append(n)
    return {
        "calls": round(statistics.median(v["calls"] for v in views)),
        "wire_kb": round(statistics.median(v["wire"] for v in views) / 1024, 1),
        "parsed_kb": round(statistics.median(v["body"] for v in views) / 1024, 1),
        "ms": round(statistics.median(v["ms"] for v in views)),
        "hosts": {h: round(statistics.median(ns)) for h, ns in sorted(hosts.items())},
    }


def lines(paths: list[str]) -> int:
    return sum(len((ROOT / p).read_text(errors="ignore").splitlines()) for p in paths)


def tracked(*patterns: str) -> list[str]:
    out = subprocess.run(
        ["git", "ls-files", *patterns], cwd=ROOT, capture_output=True, text=True
    )
    return [p for p in out.stdout.split() if p]


def count_tests() -> dict:
    py = 0
    for pkg in ("api", "model", "pipeline"):
        r = subprocess.run(
            [
                sys.executable,
                "-m",
                "pytest",
                "--collect-only",
                "-q",
                "-p",
                "no:cacheprovider",
            ],
            cwd=ROOT / pkg,
            capture_output=True,
            text=True,
            env=os.environ | {"PYTHONPATH": f"{ROOT / 'api'}:{ROOT / 'model'}"},
        )
        py += sum(1 for ln in r.stdout.splitlines() if "::" in ln)
    web = sum(
        (ROOT / p).read_text().count("\n  it(")
        + (ROOT / p).read_text().count("\n    it(")
        for p in tracked("web/src/**/*.test.ts")
    )
    return {"python": py, "web_unit": web, "browser_cases": 8}


def shape() -> dict:
    src = [
        p
        for p in tracked(
            "api/weather_api",
            "model/weather_model",
            "pipeline/weather_pipeline",
            "web/src",
        )
        if p.endswith((".py", ".ts", ".tsx", ".css")) and ".test." not in p
    ]
    return {
        "before": {"files": 2, "lines": lines(tracked("legacy/*.py"))},
        "after": {"files": len(src), "lines": lines(src)},
        "tests": count_tests(),
    }


def main():
    meter = Meter()
    before_cold, before_warm, after_cold, after_warm = [], [], [], []
    for i in range(RUNS):
        c, w = view_2025(meter)
        before_cold.append(c)
        before_warm.append(w)
        time.sleep(PAUSE_S)
        c, w = view_rebuild(meter)
        after_cold.append(c)
        after_warm.append(w)
        time.sleep(PAUSE_S)
        print(
            f"run {i + 1}/{RUNS}: 2025 {before_cold[-1]['ms']} ms, rebuild {after_cold[-1]['ms']} ms"
        )

    bench = json.loads((ROOT / "docs" / "benchmarks.json").read_text())
    result = {
        "meta": {
            "date": time.strftime("%Y-%m-%d"),
            "query": QUERY,
            "runs": RUNS,
            "statistic": "median",
            "machine": f"{platform.machine()} {platform.system()}",
            "python": platform.python_version(),
            "load": round(os.getloadavg()[0], 2),
        },
        "view": {
            "before": {"cold": median(before_cold), "warm": median(before_warm)},
            "after": {"cold": median(after_cold), "warm": median(after_warm)},
        },
        "shape": shape(),
        "features": bench["features"],
        "scoring": bench["scoring"][-1],
    }
    out = ROOT / "web" / "src" / "lib" / "before-after.json"
    out.write_text(json.dumps(result, indent=2) + "\n")
    write_md(result)
    print(json.dumps(result["view"], indent=2))


def write_md(r: dict):
    b, a = r["view"]["before"], r["view"]["after"]
    rows = [
        ("Upstream calls, first view", b["cold"]["calls"], a["cold"]["calls"]),
        ("Upstream calls, next view", b["warm"]["calls"], a["warm"]["calls"]),
        ("Transferred, first view (KB)", b["cold"]["wire_kb"], a["cold"]["wire_kb"]),
        ("Parsed, first view (KB)", b["cold"]["parsed_kb"], a["cold"]["parsed_kb"]),
        ("Transferred, next view (KB)", b["warm"]["wire_kb"], a["warm"]["wire_kb"]),
        ("Server time, first view (ms)", b["cold"]["ms"], a["cold"]["ms"]),
        ("Server time, next view (ms)", b["warm"]["ms"], a["warm"]["ms"]),
    ]
    m = r["meta"]
    intro = (
        f"Generated by `make before-after` on {m['date']} ({m['machine']}, Python {m['python']}, load "
        f'{m["load"]}). One view of "{m["query"]}", the 2025 app\'s default; each figure is the '
        f"median of {m['runs']} runs. Calls and bytes are counted at the HTTP client in both builds."
    )
    hosts = (
        "Hosts per first view: 2025 "
        + ", ".join(f"{h} {n}" for h, n in b["cold"]["hosts"].items())
        + "; rebuild "
        + ", ".join(f"{h} {n}" for h, n in a["cold"]["hosts"].items())
        + "."
    )
    text = [
        "# Before and after, measured",
        "",
        *textwrap.wrap(intro, 100),
        "",
        "| Measure | 2025 course build | Rebuild |",
        "| :-- | --: | --: |",
        *[f"| {k} | {x:,} | {y:,} |" for k, x, y in rows],
        "",
        *textwrap.wrap(hosts, 100),
        "",
        "The rebuild's first view also fetches 8 days of observations to run its forecast model, which",
        "the 2025 build did not have; repeat views within 15 minutes are served from cache. The page at",
        "`/before-after` imports the same numbers from `web/src/lib/before-after.json`.",
        "",
    ]
    (ROOT / "docs" / "BEFORE_AFTER.md").write_text("\n".join(text))


if __name__ == "__main__":
    asyncio.set_event_loop(asyncio.new_event_loop())
    main()
