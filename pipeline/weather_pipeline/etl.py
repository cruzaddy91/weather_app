"""One pipeline run: extract, transform, load for every tracked station, in parallel.

Per station, per run:

    meta      GET /stations/K{id}, /points/{lat},{lon}      only when not cached (30 days)
    extract   GET hourly forecast                           every run
              GET observations since the checkpoint         1 window warm, 4 windows cold
    transform weather.gov observations -> hourly frame      the S5a parity-tested function
              hourly forecast -> rows, model -> rows        lead = hours after the run hour
    load      upsert observations, write this hour's forecasts, then advance the checkpoint

The model's 8 days of input come from the lake, not from weather.gov, so a warm run makes 2
upstream calls per station instead of 6. A station that fails keeps its old checkpoint and is
first in line next run (the queue is ordered by staleness); the others are unaffected.
"""

import asyncio
import time
from datetime import timedelta
from urllib.parse import urlparse

import httpx
import pandas as pd
from weather_api.forecast import Forecaster, hourly_from_nws
from weather_api.service import NWS, USER_AGENT, hours_from

from .lake import Lake
from .sched import TokenBucket, jobs_by_staleness, run_jobs

STATIONS = ["BOI", "SEA", "PHX", "DEN", "MSP", "MIA", "ORD", "BOS", "SLC", "ATL", "DFW", "MSO"]
META_TTL = timedelta(days=30)
HISTORY = timedelta(days=8)
WINDOW = timedelta(hours=48)  # weather.gov caps a response at 500 observations
OVERLAP = timedelta(hours=2)  # re-read the last two hours: late or corrected reports replace earlier ones
LEADS = range(1, 25)


class Upstream:
    """Rate-limited GET with call counting per host. Retries and circuit breaking arrive in S5c."""

    def __init__(
        self, client: httpx.AsyncClient, rate: float = 5.0, burst: int = 10, clock=time.monotonic, sleep=asyncio.sleep
    ):
        self.client = client
        self.buckets: dict[str, TokenBucket] = {}
        self.rate, self.burst, self.clock, self.sleep = rate, burst, clock, sleep
        self.calls: dict[str, int] = {}

    async def get(self, url: str, params: dict | None = None) -> dict:
        host = urlparse(url).netloc
        bucket = self.buckets.setdefault(host, TokenBucket(self.rate, self.burst, self.clock, self.sleep))
        await bucket.acquire()
        self.calls[host] = self.calls.get(host, 0) + 1
        r = await self.client.get(
            url, params=params, headers={"User-Agent": USER_AGENT, "Accept": "application/geo+json"}
        )
        r.raise_for_status()
        return r.json()


def windows(start: pd.Timestamp, end: pd.Timestamp) -> list[tuple[str, str]]:
    out, t = [], start
    while t < end:
        out.append((t.isoformat(), min(t + WINDOW, end).isoformat()))
        t += WINDOW
    return out


async def station_meta(up: Upstream, station: str, cached: dict | None, now: pd.Timestamp) -> dict:
    if cached and now - pd.Timestamp(cached["fetched"]) < META_TTL:
        return cached
    st = await up.get(f"{NWS}/stations/K{station}")
    lon, lat = st["geometry"]["coordinates"]
    pts = await up.get(f"{NWS}/points/{round(lat, 4)},{round(lon, 4)}")
    return {
        "lat": lat,
        "lon": lon,
        "time_zone": st["properties"]["timeZone"],
        "hourly_url": pts["properties"]["forecastHourly"],
        "fetched": now.isoformat(),
    }


def forecast_rows(source: str, run_hour: pd.Timestamp, times, temps) -> pd.DataFrame:
    df = pd.DataFrame(
        {"target_time": pd.to_datetime(list(times), utc=True), "temp_f": pd.Series(list(temps), dtype="float64")}
    )
    df["lead_h"] = ((df["target_time"] - run_hour) / pd.Timedelta(hours=1)).round().astype(int)
    df = df[df["lead_h"].isin(LEADS)].dropna(subset=["temp_f"])
    df.insert(0, "source", source)
    df["issued"] = run_hour
    return df


async def process_station(
    station: str, run_hour: pd.Timestamp, lake: Lake, state: dict, up: Upstream, forecaster: Forecaster
) -> dict:
    s = state.get(station, {})
    meta = await station_meta(up, station, s.get("meta"), run_hour)
    station_url = f"{NWS}/stations/K{station}/observations"

    # Extract: new observations since the checkpoint (or a cold 8-day backfill) and the NWS forecast.
    last_obs = pd.Timestamp(s["last_obs"]) if s.get("last_obs") else None
    end = run_hour + timedelta(hours=1)
    start = max(last_obs - OVERLAP, end - HISTORY) if last_obs is not None else end - HISTORY  # same span as the API
    win = windows(start, end)
    pages = await asyncio.gather(
        up.get(meta["hourly_url"]), *[up.get(station_url, {"start": a, "end": b, "limit": 500}) for a, b in win]
    )
    hourly_json, obs_pages = pages[0], pages[1:]

    # Transform and load observations.
    frame = hourly_from_nws([p.get("features", []) for p in obs_pages])
    frame["filled"] = frame.index.isin(frame.attrs.get("filled", []))
    written = lake.upsert_obs(station, frame)

    # Forecasts: NWS as published, and ours from the lake's last 8 days.
    nws = [h for h in hours_from(hourly_json)]
    rows = [forecast_rows("nws", run_hour, [h.start for h in nws], [h.temp_f for h in nws])]
    history = lake.read_obs(station, run_hour - HISTORY - timedelta(hours=1))
    model = (
        forecaster.predict(
            history.drop(columns=["filled"], errors="ignore").astype("float32"), meta["time_zone"], f"K{station}"
        )
        if forecaster.available and len(history)
        else None
    )
    if model is not None:
        rows.append(forecast_rows("model", run_hour, [h.start for h in model.hours], [h.temp_f for h in model.hours]))
    forecasts = pd.concat(rows, ignore_index=True)
    lake.write_forecasts(station, run_hour, forecasts)

    newest = frame["temp_f"].last_valid_index() if len(frame) else None
    return {
        "meta": meta,
        "last_obs": max(filter(None, [newest, last_obs])).isoformat()
        if (newest is not None or last_obs is not None)
        else None,
        "obs_windows": len(win),
        "obs_rows_written": written,
        "obs_hours_filled": int(frame["filled"].sum()) if len(frame) else 0,
        "forecast_rows": {k: int(v) for k, v in forecasts["source"].value_counts().items()},
    }


async def run(
    lake: Lake,
    client: httpx.AsyncClient,
    now: pd.Timestamp,
    stations=STATIONS,
    workers: int = 4,
    forecaster: Forecaster | None = None,
    rate: float = 5.0,
    clock=time.monotonic,
    sleep=asyncio.sleep,
) -> dict:
    run_hour = now.floor("h")
    state = lake.read_json("state.json", {})
    up = Upstream(client, rate=rate, clock=clock, sleep=sleep)
    forecaster = forecaster or Forecaster()
    last = {st: pd.Timestamp(v["last_success"]).timestamp() for st, v in state.items() if v.get("last_success")}
    t0 = time.perf_counter()

    async def work(job):
        return await process_station(job.key, run_hour, lake, state, up, forecaster)

    results = await run_jobs(jobs_by_staleness(stations, last), work, workers=workers)
    stats = results.pop("_stats")
    report = {"run_hour": run_hour.isoformat(), "stations": {}, "scheduler": stats}
    for st, res in results.items():
        if isinstance(res, Exception):
            report["stations"][st] = {"ok": False, "error": f"{type(res).__name__}: {res}"[:300]}
            continue  # checkpoint not advanced: this station is first in line next run
        state[st] = {"meta": res.pop("meta"), "last_obs": res["last_obs"], "last_success": run_hour.isoformat()}
        report["stations"][st] = {"ok": True, **res}
    lake.write_json("state.json", state)
    report["upstream_calls"] = up.calls
    report["rate_limit_wait_s"] = round(sum(b.waited for b in up.buckets.values()), 3)
    report["wall_s"] = round(time.perf_counter() - t0, 3)
    report["ok"] = sum(v["ok"] for v in report["stations"].values())
    lake.write_json(f"runs/{run_hour:%Y-%m-%dT%H}.json", report)
    return report
