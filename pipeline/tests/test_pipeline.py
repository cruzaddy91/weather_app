import asyncio

import httpx
import numpy as np
import pandas as pd
import pytest
from conftest import FakeNWS
from weather_api.upstream import Policy

from weather_pipeline import etl, score
from weather_pipeline.lake import Lake
from weather_pipeline.sched import Job, TokenBucket, jobs_by_staleness, run_jobs

FAST = Policy(rate=1000, burst=100, backoff_base=0)  # no rate wait and no backoff in tests

NOW = pd.Timestamp("2026-12-08T17:20:00Z")  # just after the recording's last observation
ST = ["BOI", "SEA", "PHX"]


class FakeClock:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t

    async def sleep(self, s):
        self.t += s


def go(lake, nws, now=NOW, stations=ST, workers=4):
    async def inner():
        async with httpx.AsyncClient(transport=httpx.MockTransport(nws)) as client:
            return await etl.run(lake, client, now, stations, workers, policy=FAST)

    return asyncio.run(inner())


# --- scheduling primitives ------------------------------------------------------------------------


def test_token_bucket_spends_the_burst_then_paces_at_the_rate():
    clock = FakeClock()
    bucket = TokenBucket(rate=2, burst=3, clock=clock, sleep=clock.sleep)

    async def take(n):
        stamps = []
        for _ in range(n):
            await bucket.acquire()
            stamps.append(clock.t)
        return stamps

    stamps = asyncio.run(take(7))
    assert stamps[:3] == [0, 0, 0]  # the burst goes out at once
    assert stamps[3:] == pytest.approx([0.5, 1.0, 1.5, 2.0])  # then one every 1/rate seconds
    assert bucket.waited == pytest.approx(2.0)


def test_queue_runs_stalest_first_and_never_exceeds_the_pool():
    order = jobs_by_staleness(["new", "old", "older", "never"], {"new": 300, "old": 200, "older": 100})

    async def work(job):
        await asyncio.sleep(0.01)
        return job.key

    one = asyncio.run(run_jobs(order, work, workers=1))
    assert one["_stats"]["start_order"] == ["never", "older", "old", "new"]
    many = asyncio.run(run_jobs([Job(i, i, f"j{i}") for i in range(20)], work, workers=3, queue_size=2))
    assert many["_stats"]["peak_in_flight"] == 3 and len(many) == 21


def test_one_failing_job_does_not_stop_the_others():
    async def work(job):
        if job.key == "bad":
            raise RuntimeError("boom")
        return "ok"

    out = asyncio.run(run_jobs(jobs_by_staleness(["a", "bad", "b"], {}), work, workers=2))
    assert isinstance(out["bad"], RuntimeError) and out["a"] == out["b"] == "ok"


# --- the pipeline end to end, offline -------------------------------------------------------------


def test_cold_run_backfills_and_writes_both_forecasts(tmp_path, nws):
    lake = Lake(tmp_path)
    rep = go(lake, nws)
    assert rep["ok"] == 3
    per = {st: [r for r, s in nws.calls if s == st or s == ""] for st in ST}
    assert sum(1 for r, s in nws.calls if r == "obs" and s == "BOI") == 4  # 8 days, 48-hour windows
    assert sum(1 for r, _ in nws.calls if r == "station") == 3 and per
    boi = rep["stations"]["BOI"]
    assert boi["forecast_rows"] == {"nws": 24, "model": 24}
    assert boi["obs_rows_written"] > 150
    state = lake.read_json("state.json")
    assert state["BOI"]["last_success"] == "2026-12-08T17:00:00+00:00" and state["BOI"]["meta"]["time_zone"]
    assert lake.read_json("runs/2026-12-08T17.json")["ok"] == 3


def test_warm_run_makes_two_calls_per_station(tmp_path, nws):
    lake = Lake(tmp_path)
    go(lake, nws)
    nws.calls.clear()
    rep = go(lake, nws, now=NOW + pd.Timedelta(hours=1))
    assert rep["ok"] == 3
    assert sorted(r for r, _ in nws.calls) == ["hourly"] * 3 + ["obs"] * 3  # meta cached, 1 window
    # Model input came from the lake. The recording has no observation after 17:00, so the model's
    # first hour (18:00) is lead 0 for this 18:00 run and is not scored: 23 rows, not 24.
    assert rep["stations"]["BOI"]["forecast_rows"]["model"] == 23


def test_rerunning_the_same_hour_changes_nothing(tmp_path, nws):
    lake = Lake(tmp_path)
    go(lake, nws)
    files = {p: p.read_bytes() for p in sorted(tmp_path.rglob("*.parquet"))}
    obs_before = lake.read_table("obs")
    rep = go(lake, nws)
    assert all(v["obs_rows_written"] == 0 for v in rep["stations"].values())
    assert sorted(tmp_path.rglob("*.parquet")) == sorted(files)
    pd.testing.assert_frame_equal(lake.read_table("obs"), obs_before)
    assert not list(tmp_path.rglob("*.tmp"))  # no temp files left behind


def test_failed_station_keeps_its_checkpoint_and_goes_first_next_run(tmp_path):
    lake = Lake(tmp_path)
    nws = FakeNWS()
    nws.fail[("obs", "SEA")] = 503
    rep = go(lake, nws, workers=1)
    assert rep["stations"]["SEA"]["ok"] is False and "503" in rep["stations"]["SEA"]["error"]
    assert rep["ok"] == 2 and "SEA" not in lake.read_json("state.json")
    nws.fail.clear()
    rep2 = go(lake, nws, now=NOW + pd.Timedelta(hours=1), workers=1)
    assert rep2["scheduler"]["start_order"][0] == "SEA" and rep2["ok"] == 3


def test_workers_overlap_station_requests(tmp_path):
    slow = FakeNWS(delay=0.02)
    go(Lake(tmp_path), slow, workers=3)
    assert slow.peak >= 3


# --- scoring ----------------------------------------------------------------------------------------


def test_scoreboard_compares_only_hours_both_sources_forecast(tmp_path):
    lake = Lake(tmp_path)
    t = pd.date_range("2026-12-01T01:00Z", periods=3, freq="h")
    obs = pd.DataFrame(
        {"temp_f": [30.0, 31.0, 32.0], "dew_f": 20.0, "wind_mph": 5.0, "alti_in": 30.0, "filled": False}, index=t
    )
    lake.upsert_obs("BOI", obs)
    issued = pd.Timestamp("2026-12-01T00:00Z")
    fc = pd.DataFrame(
        {
            "source": ["nws"] * 3 + ["model"] * 2,  # the model has no forecast for the third hour
            "target_time": list(t) + list(t[:2]),
            "temp_f": [31.0, 33.0, 40.0, 30.0, 32.0],
            "lead_h": [1, 2, 3, 1, 2],
            "issued": issued,
        }
    )
    lake.write_forecasts("BOI", issued, fc)
    b = score.full(lake, through=t[-1])
    assert b["pairs"] == 2 and b["status"] == "collecting"
    assert b["by_source"]["nws"]["mae_f"] == pytest.approx(1.5)  # |31-30|, |33-31|; hour 3 excluded
    assert b["by_source"]["model"]["mae_f"] == pytest.approx(0.5)


def simulate(lake, stations, hours, lag=None, rng=None):
    """An hourly pipeline in miniature: each hour, observations land and both sources forecast."""
    rng = rng or np.random.default_rng(7)
    start = pd.Timestamp("2026-11-01T00:00Z")
    for k in range(hours):
        now = start + pd.Timedelta(hours=k)
        for st in stations:
            behind = lag and lag[0] == st and lag[1] <= k < lag[2]  # this station's observations stall
            if not behind:
                t = pd.date_range(
                    now - pd.Timedelta(hours=lag[2] - lag[1] if lag else 0) - pd.Timedelta(hours=2), now, freq="h"
                )
                obs = pd.DataFrame(
                    {
                        "temp_f": 40 + np.sin(t.hour.to_numpy() / 4),
                        "dew_f": 30.0,
                        "wind_mph": 5.0,
                        "alti_in": 30.0,
                        "filled": False,
                    },
                    index=t,
                )
                lake.upsert_obs(st, obs)
            tt = now + pd.to_timedelta(np.arange(1, 25), unit="h")
            truth = 40 + np.sin(tt.hour.to_numpy() / 4)
            fc = pd.DataFrame(
                {
                    "source": ["nws"] * 24 + ["model"] * 24,
                    "target_time": list(tt) * 2,
                    "temp_f": np.concatenate([truth + rng.normal(0, 2, 24), truth + rng.normal(0, 3, 24)]),
                    "lead_h": list(range(1, 25)) * 2,
                    "issued": now,
                }
            )
            lake.write_forecasts(st, now, fc)
        yield now


def test_streaming_scores_equal_a_full_recompute(tmp_path):
    lake = Lake(tmp_path)
    reads = []
    for now in simulate(lake, ["BOI", "SEA"], hours=72, lag=("SEA", 30, 36)):
        board, work = score.update(lake, now)
        reads.append(work["forecast_files_read"])
    oracle = score.full(lake, through=pd.Timestamp(lake.read_json("scoreboard.json")["through"]))
    assert board == oracle and board["pairs"] > 2000
    # Each hourly update reads the files issued in the last 24 + 3 (settle) + 1 hours per station:
    # a constant, however long the history gets. A full recompute here reads 72 per station.
    assert reads[-20:] == [2 * (24 + 3 + 1)] * 20


def test_rebuild_reproduces_the_streamed_sums(tmp_path):
    lake = Lake(tmp_path)
    for now in simulate(lake, ["BOI"], hours=40):
        streamed, _ = score.update(lake, now)
    rebuilt, work = score.rebuild(lake, now)
    assert rebuilt == streamed and work["forecast_files_read"] == 40


def test_a_transient_failure_is_retried_inside_the_run(tmp_path):
    nws = FakeNWS()
    nws.fail[("hourly", "")] = 503
    original = nws.__call__

    async def flaky_once(request):  # fail the first hourly call only, then recover
        resp = await original(request)
        if resp.status_code == 503:
            nws.fail.clear()
        return resp

    async def inner():
        async with httpx.AsyncClient(transport=httpx.MockTransport(flaky_once)) as client:
            return await etl.run(Lake(tmp_path), client, NOW, ["BOI"], 1, policy=FAST)

    rep = asyncio.run(inner())
    assert rep["ok"] == 1 and rep["upstream"]["api.weather.gov"]["retries"] == 1
    assert rep["upstream"]["api.weather.gov"]["breaker"] == "closed"


def test_scoring_right_after_the_first_ever_run_is_empty_not_an_error(tmp_path, nws):
    # Live, the newest observation is usually an hour or more behind the run, so the first
    # forecast hour is past every stored observation. The recording ends at 17:00; run at 20:00.
    lake = Lake(tmp_path)
    later = NOW + pd.Timedelta(hours=3)
    go(lake, nws, now=later)
    board, work = score.update(lake, later)
    assert board["pairs"] == 0 and work["pairs_added"] == 0 and board["status"] == "collecting"
    empty = lake.read_obs("BOI", later + pd.Timedelta(days=1))
    assert empty.empty and isinstance(empty.index, pd.DatetimeIndex) and str(empty.index.tz) == "UTC"
