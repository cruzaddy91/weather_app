"""Serving the S4 model: same inputs as training, fail-soft, and plausible output."""

import asyncio
import pathlib
from datetime import UTC, datetime

import httpx
import numpy as np
import pandas as pd
from conftest import FakeUpstream, load
from weather_model import data, features

from weather_api.cache import TTLCache
from weather_api.forecast import Forecaster, history_windows, hourly_from_nws
from weather_api.service import WeatherService

FIX = pathlib.Path(__file__).parent / "fixtures"


def nws_frame():
    return hourly_from_nws([load("history")["features"]])


def test_weather_gov_hours_match_the_training_archive():
    """Parity: the frame served from weather.gov equals the frame trained on from IEM, hour by hour."""
    nws = nws_frame()
    iem = data.parse((FIX / "iem.csv").read_text())
    joined = nws.join(iem, how="inner", lsuffix="_nws", rsuffix="_iem").dropna(
        subset=["temp_f_nws", "temp_f_iem"]
    )
    assert len(joined) >= 0.95 * iem.loc[nws.index.min() :, "temp_f"].notna().sum()  # coverage after filling
    filled = joined.index.isin(nws.attrs["filled"])
    # A filled hour is a 5-minute reading a few minutes off the routine one: close, not identical.
    assert (joined.temp_f_nws - joined.temp_f_iem)[filled].abs().max() < 2.5
    both = joined[~filled].dropna()  # routine reports: the very same observation from both sources
    assert len(both) >= 100
    assert (both.temp_f_nws - both.temp_f_iem).abs().max() < 0.2
    assert (both.dew_f_nws - both.dew_f_iem).abs().max() < 0.2
    assert (both.wind_mph_nws - both.wind_mph_iem).abs().max() < 0.6
    assert (both.alti_in_nws - both.alti_in_iem).abs().max() < 0.005
    # and therefore the model sees the same features from either source
    origin = both.index[-1]
    f_nws = features.rows(nws.loc[:origin], "America/Boise", serving=True)
    f_iem = features.rows(iem.loc[:origin], "America/Boise", serving=True)
    a = f_nws[f_nws.origin == origin][features.FEATURES].to_numpy()
    b = f_iem[f_iem.origin == origin][features.FEATURES].to_numpy()
    gaps = np.isnan(a) != np.isnan(b)  # an hour weather.gov has no reading for at all
    assert gaps.sum() <= 2
    ok = ~np.isnan(a) & ~np.isnan(b)
    np.testing.assert_allclose(a[ok], b[ok], atol=2.5)


def test_only_the_routine_report_minute_is_kept():
    minutes = {
        t.minute for t in pd.to_datetime([f["properties"]["timestamp"] for f in load("history")["features"]])
    }
    assert len(minutes) > 3  # the recording really does mix in 5-minute readings
    frame = nws_frame()
    assert frame.index.minute.unique().tolist() == [0]
    assert 0 < len(frame.attrs["filled"]) < 0.3 * len(frame)  # some hours filled, most are routine
    assert frame.index.to_series().diff().dropna().eq(pd.Timedelta(hours=1)).all()


def test_history_windows_cover_eight_days_under_the_cap():
    w = history_windows(datetime(2026, 12, 8, 17, 20, tzinfo=UTC))
    assert len(w) == 4
    assert w[0][0] == "2026-11-30T18:00:00+00:00" and w[-1][1] == "2026-12-08T18:00:00+00:00"


def test_prediction_is_24_plausible_hours_from_the_latest_observation():
    frame = nws_frame()
    fc = Forecaster().predict(frame, "America/Boise", "KBOI")
    assert fc is not None and len(fc.hours) == 24
    last = frame.temp_f.dropna()
    assert pd.Timestamp(fc.issued) == last.index[-1]
    temps = [h.temp_f for h in fc.hours]
    assert abs(temps[0] - last.iloc[-1]) <= 6  # one hour out stays near now
    assert min(temps) >= last.min() - 15 and max(temps) <= last.max() + 15


def test_too_little_history_means_no_model_not_an_error():
    assert Forecaster().predict(nws_frame().iloc[-10:], "America/Boise", "KBOI") is None


def run(svc_kwargs, upstream):
    async def go():
        async with httpx.AsyncClient(transport=httpx.MockTransport(upstream)) as client:
            svc = WeatherService(client, TTLCache(), nominatim_interval=0, **svc_kwargs)
            return await svc.weather("Boise, ID")

    return asyncio.run(go())


def test_service_attaches_the_model_and_fetches_history_in_parallel():
    slow = FakeUpstream(delay=0.05)
    wx = run({"forecaster": Forecaster()}, slow)
    assert wx.model is not None and wx.model.station == wx.current.station
    assert slow.calls.count("history") == 4
    assert slow.max_in_flight == 6  # hourly, latest observation, and four history windows together


def test_history_failure_drops_only_the_model():
    up = FakeUpstream()
    up.overrides["history"] = (503, {"title": "busy"})
    wx = run({"forecaster": Forecaster()}, up)
    assert wx.model is None and len(wx.hourly) == 48


def test_missing_model_file_skips_history_calls():
    up = FakeUpstream()
    wx = run({"forecaster": Forecaster("/nonexistent/model.joblib")}, up)
    assert wx.model is None and "history" not in up.calls
