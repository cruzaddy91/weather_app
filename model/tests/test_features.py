"""Offline tests: no lookahead, a clean time split, correct baselines, and parsing."""

import numpy as np
import pandas as pd
import pytest
from reference_features import rows_reference

from weather_model import data, features, select

TZ = "America/Boise"


def synthetic(days=30, start="2022-12-01"):
    idx = pd.date_range(start, periods=24 * days, freq="h", tz="UTC")
    rng = np.random.default_rng(1)
    hours = np.arange(len(idx))
    temp = 40 + 10 * np.sin(2 * np.pi * (hours - 9) / 24) + rng.normal(0, 1, len(idx))
    return pd.DataFrame(
        {"temp_f": temp, "dew_f": temp - 10, "wind_mph": 5.0, "alti_in": 30.0 + 0.01 * np.sin(hours / 50)},
        index=idx,
    ).astype("float32")


def test_no_feature_uses_data_after_the_origin():
    hourly = synthetic()
    origin = hourly.index[24 * 20]
    before = features.rows(hourly, TZ)
    changed = hourly.copy()
    changed.loc[changed.index > origin] += 100.0  # rewrite the whole future
    after = features.rows(changed, TZ)
    a = before[before.origin == origin].sort_values("lead")
    b = after[after.origin == origin].sort_values("lead")
    assert len(a) == 24
    for col in features.FEATURES:
        np.testing.assert_allclose(a[col], b[col], err_msg=col)
    assert b["y"].to_numpy() - a["y"].to_numpy() == pytest.approx(100.0)  # only the target moved


def test_yesterday_and_target_alignment():
    hourly = synthetic()
    df = features.rows(hourly, TZ)
    r = df[(df.origin == hourly.index[300]) & (df.lead == 5)].iloc[0]
    t = hourly["temp_f"]
    assert r.target_time == hourly.index[305]
    assert r.y == pytest.approx(t.iloc[305])
    assert r.yday == pytest.approx(t.iloc[305 - 24])
    assert r.t_lag24 == pytest.approx(t.iloc[300 - 24])


def test_split_never_shares_a_target_across_periods():
    hourly = synthetic(days=60, start="2022-12-01")
    parts = select.split(features.rows(hourly, TZ))
    assert parts["train"].target_time.max() < select.VAL_START
    assert parts["val"].origin.min() >= select.VAL_START
    assert parts["val"].target_time.max() < select.TEST_START or parts["val"].empty
    assert len(parts["train"]) and len(parts["val"])


def test_climatology_uses_only_earlier_data_and_wraps_the_year():
    hourly = synthetic(days=400, start="2022-01-01")
    cut = pd.Timestamp("2022-12-31", tz="UTC")
    c1 = features.climatology(hourly, TZ, cut)
    bumped = hourly.copy()
    bumped.loc[bumped.index >= cut, "temp_f"] += 50
    c2 = features.climatology(bumped, TZ, cut)
    np.testing.assert_allclose(c1, c2)
    assert not np.isnan(c1[1]).any()  # Jan 1 is smoothed with late-December days


def test_baselines():
    hourly = synthetic()
    df = features.rows(hourly, TZ).reset_index(drop=True)
    clim = np.full((367, 24), 50.0)
    b = select.baselines(df, clim)
    np.testing.assert_allclose(b["persistence"], df["t0"])
    np.testing.assert_allclose(b["climatology"], 50.0)
    np.testing.assert_allclose(b["persistence_plus_diurnal"], df["t0"])  # flat climatology adds nothing


def test_parse_rounds_dedupes_and_converts():
    csv = (
        "station,valid,tmpf,dwpf,sknt,alti\n"
        "BOI,2026-12-06 00:53,41.00,29.00,10.00,30.21\n"
        "BOI,2026-12-06 01:53,38.00,29.00,,30.22\n"
        "BOI,2026-12-06 02:05,999.0,29.00,4.00,30.23\n"  # rounds to 02:00, impossible temp
        "BOI,2026-12-06 03:53,33.00,27.00,5.00,30.24\n"
    )
    df = data.parse(csv)
    assert list(df.index.strftime("%H")) == ["01", "02", "03", "04"]
    assert df.loc["2026-12-06 01:00", "wind_mph"] == pytest.approx(10 * data.KT_TO_MPH, rel=1e-5)
    # 01:53 and 02:05 both round to 02:00; the later report wins, and its 999 F is dropped as a fault.
    assert df.loc["2026-12-06 02:00", "wind_mph"] == pytest.approx(4 * data.KT_TO_MPH, rel=1e-5)
    assert np.isnan(df.loc["2026-12-06 02:00", "temp_f"])
    assert df.loc["2026-12-06 03:00"].isna().all()  # no report that hour: a gap, not a guess


def test_paired_bootstrap_brackets_a_known_difference():
    n = 24 * 200
    df = pd.DataFrame(
        {
            "y": np.zeros(n),
            "station": "X",
            "origin": pd.date_range("2024-01-01", periods=n, freq="h", tz="UTC"),
        }
    )
    lo, hi = select.paired_bootstrap(df, np.full(n, 1.0), np.full(n, 2.0), reps=200)
    assert lo == pytest.approx(-1.0) and hi == pytest.approx(-1.0)


# --- S5d: the vectorized rows() must equal S4's loop version -----------------------------------------


def gappy():
    h = synthetic(40)
    h.iloc[100:130, 0] = np.nan  # a day without temperature
    h.iloc[300:303] = np.nan  # three hours without anything
    h.iloc[500, 3] = np.nan  # one missing pressure
    return h


@pytest.mark.parametrize("kw", [{}, {"origin_every": 5}, {"serving": True}, {"leads": (1, 6, 24)}])
def test_vectorized_rows_equal_the_s4_loop(kw):
    h = gappy()
    # 1e-4 F: S4 averaged in float32, the rewrite in float64; nothing else may differ.
    pd.testing.assert_frame_equal(rows_reference(h, TZ, **kw), features.rows(h, TZ, **kw), rtol=0, atol=1e-4)


def test_one_origin_equals_that_origin_cut_from_all_rows():
    h = gappy()
    o = h.index[700]
    full = rows_reference(h.loc[:o], TZ, serving=True)
    full = full[full.origin == o].reset_index(drop=True)
    one = features.rows(h.loc[:o], TZ, serving=True, origins=[o]).reset_index(drop=True)
    assert len(one) == 24
    pd.testing.assert_frame_equal(full, one, rtol=0, atol=1e-4)


def test_same_hour_mean_matches_the_definition():
    rng = np.random.default_rng(3)
    t = rng.normal(50, 10, 24 * 12)
    t[rng.choice(len(t), 40, replace=False)] = np.nan
    m = features.same_hour_mean(t)
    for i in range(len(t) + 24):
        past = [t[i - 24 * d] for d in range(1, features.DAYS + 1) if 0 <= i - 24 * d < len(t)]
        past = [v for v in past if not np.isnan(v)]
        expected = np.mean(past) if past else np.nan
        np.testing.assert_allclose(m[i], expected, rtol=1e-12, err_msg=str(i))


def test_a_non_hourly_index_takes_the_slow_path_and_stays_correct():
    h = gappy().iloc[::2]  # every other hour; positions no longer equal hours
    pd.testing.assert_frame_equal(rows_reference(h, TZ), features.rows(h, TZ), rtol=0, atol=1e-4)
