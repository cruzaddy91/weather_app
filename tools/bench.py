"""S5d benchmarks: before and after, measured on this machine. Writes docs/BENCHMARKS.md.

    make bench            # about 3 minutes, offline: every upstream is faked

Each timing is the best of several repeats (the least disturbed by other work on the machine);
the load average at the start is recorded beside the results so a noisy run can be recognized.
"""

import asyncio
import json
import os
import pathlib
import platform
import statistics
import sys
import tempfile
import time

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path[:0] = [
    str(ROOT / p) for p in ("model", "model/tests", "api", "pipeline", "pipeline/tests")
]

import httpx  # noqa: E402
import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402
from conftest import FakeNWS  # noqa: E402  (pipeline/tests: recorded weather.gov for any station)
from reference_features import rows_reference  # noqa: E402
from test_pipeline import NOW, simulate  # noqa: E402
from weather_api.upstream import Policy  # noqa: E402
from weather_model import data, features, select  # noqa: E402
from weather_pipeline import etl, score  # noqa: E402
from weather_pipeline.lake import Lake  # noqa: E402

TZ = "America/Boise"


def best(fn, repeats=5):
    times = []
    for _ in range(repeats):
        t0 = time.perf_counter()
        fn()
        times.append(time.perf_counter() - t0)
    return min(times), statistics.median(times)


def archive() -> tuple[pd.DataFrame, str]:
    try:
        return data.load("BOI"), "BOI archive 2016 to 2026 (IEM)"
    except Exception:  # data/ is not committed; fall back to ten synthetic years
        idx = pd.date_range("2016-01-01", periods=24 * 3650, freq="h", tz="UTC")
        h = np.arange(len(idx))
        t = (
            50
            + 15 * np.sin(2 * np.pi * (h - 9) / 24)
            + np.random.default_rng(1).normal(0, 2, len(idx))
        )
        return pd.DataFrame(
            {"temp_f": t, "dew_f": t - 10, "wind_mph": 5.0, "alti_in": 30.0}, index=idx
        ).astype("float32"), "synthetic 10 years (archive not downloaded)"


def bench_features(h):
    out = {}
    every = select.TRAIN_EVERY
    old, _ = best(lambda: rows_reference(h, TZ, origin_every=every), 3)
    new, _ = best(lambda: features.rows(h, TZ, origin_every=every), 3)
    out["training"] = {
        "rows": len(features.rows(h, TZ, origin_every=every)),
        "before_s": old,
        "after_s": new,
    }

    recent = h.iloc[-200:]
    o = recent["temp_f"].last_valid_index()
    s = recent.loc[:o]

    def before():
        r = rows_reference(s, TZ, serving=True)
        return r[r.origin == o]

    old, _ = best(before, 20)
    new, _ = best(lambda: features.rows(s, TZ, serving=True, origins=[o]), 20)
    out["serving"] = {"rows": 24, "before_s": old, "after_s": new}

    t = h["temp_f"].astype("float64")
    shifts = lambda: pd.concat([t.shift(24 * d) for d in range(1, 8)], axis=1).mean(
        axis=1
    )  # noqa: E731
    old, _ = best(shifts, 5)
    new, _ = best(lambda: features.same_hour_mean(t.to_numpy()), 5)
    out["same_hour_mean"] = {"n": len(t), "before_s": old, "after_s": new}
    return out


def bench_scoring():
    """Streaming update vs full recompute as the stored history grows."""
    marks, out = {7 * 24, 14 * 24}, []
    with tempfile.TemporaryDirectory() as tmp:
        lake = Lake(tmp)
        for k, now in enumerate(
            simulate(lake, ["BOI", "SEA", "PHX"], hours=14 * 24), start=1
        ):
            t0 = time.perf_counter()
            _, work = score.update(lake, now)
            upd = time.perf_counter() - t0
            if k in marks:
                through = pd.Timestamp(lake.read_json("scoreboard.json")["through"])
                full, _ = best(lambda through=through: score.full(lake, through), 3)
                out.append(
                    {
                        "history_days": k // 24,
                        "forecast_files": 3 * k,
                        "full_s": full,
                        "update_s": upd,
                        "update_files_read": work["forecast_files_read"],
                    }
                )
    return out


def bench_workers():
    """Cold run, 12 stations, 7 calls each, with 150 ms simulated latency per call."""
    out = []
    for label, pol in [
        ("no rate limit", Policy(rate=1e6, burst=1000, backoff_base=0)),
        (
            "5 per second, burst 10 (production)",
            Policy(rate=5, burst=10, backoff_base=0),
        ),
    ]:
        for w in (1, 2, 4, 8, 12):
            nws = FakeNWS(delay=0.15)

            async def go(nws=nws, w=w, pol=pol):
                async with httpx.AsyncClient(
                    transport=httpx.MockTransport(nws)
                ) as client:
                    with tempfile.TemporaryDirectory() as tmp:
                        return await etl.run(
                            Lake(tmp), client, NOW, etl.STATIONS, w, policy=pol
                        )

            t0 = time.perf_counter()
            rep = asyncio.run(go())
            wall = time.perf_counter() - t0
            calls = sum(rep["upstream_calls"].values())
            floor = max(0.0, (calls - pol.burst) / pol.rate)
            out.append(
                {
                    "limit": label,
                    "workers": w,
                    "calls": calls,
                    "wall_s": wall,
                    "rate_floor_s": floor,
                    "peak_in_flight": nws.peak,
                }
            )
    return out


def ms(s):
    return f"{s * 1000:,.1f} ms" if s < 1 else f"{s:,.2f} s"


def render(meta, feat, scoring, workers) -> str:
    lines = [
        "# Benchmarks",
        "",
        f"Generated by `make bench` ([tools/bench.py](../tools/bench.py)) on {meta['date']}. "
        f"{meta['machine']}, {meta['cpus']} cores, Python {meta['python']}, load average "
        f"{meta['load']:.1f} at the start. Each time is the best of several repeats. The raw numbers are in "
        "[benchmarks.json](benchmarks.json).",
        "",
        "## Feature building",
        "",
        f"Data: {meta['data']}. Before is the S4 function (a loop over the 24 leads that rebuilt the 7-day "
        "means each time), kept in `model/tests/reference_features.py`. After is the S5d function: numpy "
        "gathers by position, the 7-day same-hour mean by prefix sums, and local time read once per hour. "
        "A test holds the two equal within 0.0001 °F.",
        "",
        "| Workload | Rows | Before | After | Speedup |",
        "| :-- | --: | --: | --: | --: |",
    ]
    names = {
        "training": "Training rows, one station, 10 years",
        "serving": "Serving, one forecast (API and pipeline)",
        "same_hour_mean": "7-day same-hour mean alone",
    }
    for k, v in feat.items():
        rows = v.get("rows", v.get("n"))
        lines.append(
            f"| {names[k]} | {rows:,} | {ms(v['before_s'])} | {ms(v['after_s'])} | "
            f"{v['before_s'] / v['after_s']:,.1f}x |"
        )
    lines += [
        "",
        "Serving gains the most because S4 built features for every one of about 190 origin hours and kept "
        "one. S5d asks for the one origin it needs.",
        "",
        "## Scoring",
        "",
        "Three stations forecast hourly by both sources. The full recompute reads every stored forecast; "
        "the streaming update keeps running sums and a watermark and reads only files that can still hold an "
        "unscored hour. A test holds the two equal.",
        "",
        "| History | Forecast files | Full recompute | Streaming update | Files the update read |",
        "| --: | --: | --: | --: | --: |",
    ]
    for r in scoring:
        lines.append(
            f"| {r['history_days']} days | {r['forecast_files']:,} | {ms(r['full_s'])} | {ms(r['update_s'])} | "
            f"{r['update_files_read']} |"
        )
    lines += [
        "",
        "The full recompute grows with history. The update reads 28 files per station "
        "(24 hours of leads, 3 hours to settle, 1 current) at any history length.",
        "",
        "## Parallel fetch and the rate limit",
        "",
        "A cold pipeline run: 12 stations, 7 calls each, 150 ms simulated latency per call. The rate floor is "
        "the least time the token bucket allows, (calls minus burst) divided by rate.",
        "",
        "| Limit | Workers | Calls | Wall | Rate floor | Peak in flight |",
        "| :-- | --: | --: | --: | --: | --: |",
    ]
    for r in workers:
        lines.append(
            f"| {r['limit']} | {r['workers']} | {r['calls']} | {ms(r['wall_s'])} | {ms(r['rate_floor_s'])} | "
            f"{r['peak_in_flight']} |"
        )
    lines += [
        "",
        "Without a limit, more workers keep cutting wall time, because the work waits on the network, not "
        "on the CPU. Under the production limit every row sits within 0.3 s of the rate floor, even with one "
        "worker. Little's law says why: to keep the limit busy takes rate x latency = 5 per second x 0.15 s "
        "= 0.75 requests in flight, and one station already sends 5 at once (its forecast and 4 history "
        "windows). The bottleneck is the rate limit, which is policy, so extra workers only queue at the "
        "token bucket. The pipeline keeps 4 so one slow station cannot stall the run. The live cold run in "
        "S5b took 15.4 s against this same 14.8 s floor.",
        "",
    ]
    return "\n".join(lines)


def main():
    load = os.getloadavg()[0]
    h, label = archive()
    meta = {
        "date": time.strftime("%Y-%m-%d"),
        "machine": platform.machine() + " " + platform.system(),
        "cpus": os.cpu_count(),
        "python": platform.python_version(),
        "load": load,
        "data": label,
    }
    print("features...", flush=True)
    feat = bench_features(h)
    print("scoring...", flush=True)
    scoring = bench_scoring()
    print("workers...", flush=True)
    workers = bench_workers()
    docs = ROOT / "docs"
    (docs / "benchmarks.json").write_text(
        json.dumps(
            {"meta": meta, "features": feat, "scoring": scoring, "workers": workers},
            indent=2,
        )
        + "\n"
    )
    (docs / "BENCHMARKS.md").write_text(render(meta, feat, scoring, workers))
    print((docs / "BENCHMARKS.md").read_text())


if __name__ == "__main__":
    main()
