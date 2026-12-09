"""Feature rows for "temperature h hours after origin time t", built without lookahead.

Every input uses observations at or before the origin t. The one exception is calendar time of the
target hour, which is known in advance. tests/test_features.py proves this by changing every
observation after t and checking that no feature moves.

Inputs are limited to what weather.gov returns for any station (about 7 days of observations), so
the model can be served for a location it was never trained on. Climatology needs years of
station history, so it is a baseline here, not a model input.
"""

import numpy as np
import pandas as pd

LEADS = tuple(range(1, 25))
LAGS = (1, 2, 3, 6, 12, 24)
DAYS = 7  # the recent-diurnal-cycle feature averages this many previous days

FEATURES = ["t0", *[f"t_lag{k}" for k in LAGS], "dew0", "spread0", "wind0", "alti0", "alti_d3"] + [
    "yday",
    "diur7",
    "lead",
    "hod_sin",
    "hod_cos",
    "doy_sin",
    "doy_cos",
]


def _at(a: np.ndarray, p: np.ndarray) -> np.ndarray:
    """a[p], with NaN where p falls outside the array (before the first hour or after the last)."""
    out = np.full(p.shape, np.nan)
    ok = (p >= 0) & (p < len(a))
    out[ok] = a[p[ok]]
    return out


def same_hour_mean(t: np.ndarray, days: int = DAYS, extra: int = 24) -> np.ndarray:
    """m[i] = mean of t[i - 24], t[i - 48], ..., t[i - 24 * days], skipping NaN.

    Computed with prefix sums in O(n), whatever `days` is. Folding the series into rows of 24
    puts each clock hour in its own column, so a column-wise cumulative sum is a running sum per
    clock hour, and the sum of the `days` previous days at row j is S[j-1] - S[j-1-days]. NaN
    readings add 0 to the sum and 0 to a parallel count, so the mean skips them, as pandas does.
    The result runs `extra` hours past the data, because a target up to 24 hours ahead still has a
    fully observed past at its own clock hour.
    """
    n = len(t) + extra
    rows_ = -(-n // 24)  # ceiling division
    v = np.full(rows_ * 24, np.nan)
    v[: len(t)] = t
    v = v.reshape(rows_, 24)
    known = ~np.isnan(v)
    pad = np.zeros((days + 1, 24))
    s = np.vstack([pad, np.cumsum(np.where(known, v, 0.0), axis=0)])  # s[j + days + 1] = sum rows 0..j
    c = np.vstack([pad, np.cumsum(known, axis=0)])
    # Previous `days` rows for row j: rows j-days .. j-1, i.e. s[j + days] - s[j].
    total = s[days : days + rows_] - s[:rows_]
    count = c[days : days + rows_] - c[:rows_]
    with np.errstate(invalid="ignore", divide="ignore"):
        m = np.where(count > 0, total / count, np.nan)
    return m.reshape(-1)[:n]


def rows(
    hourly: pd.DataFrame,
    tz: str,
    leads=LEADS,
    origin_every: int = 1,
    serving: bool = False,
    origins: pd.DatetimeIndex | None = None,
) -> pd.DataFrame:
    """One row per (origin, lead) with features, the target, and the origin and target times.

    hourly: one row per UTC hour, consecutive (data.parse output, or the lake). Rows with no
    temperature at the origin or the target are dropped; other gaps stay NaN (gradient boosting
    handles them; ridge imputes). serving=True keeps rows whose target is still in the future
    (unknown y); the API uses this, so training and serving share one feature function and cannot
    drift apart. `origins` limits the work to those hours: serving needs one origin, not all 190.

    Every column is a numpy gather: feature value = series[origin position + offset], where the
    offset is -k for a lag and +lead for the target. Nothing is computed once per lead except the
    final index arithmetic, and the 7-day same-hour mean is one O(n) pass (same_hour_mean).
    S4's loop version is kept in tests/reference_features.py, and a test holds the two equal.
    """
    idx = hourly.index
    n = len(idx)
    t = hourly["temp_f"].to_numpy("float64")
    dew = hourly["dew_f"].to_numpy("float64")
    alti = hourly["alti_in"].to_numpy("float64")
    if origins is None:
        pos = np.arange(0, n, origin_every)
    else:
        pos = idx.get_indexer(pd.DatetimeIndex(origins))
        pos = pos[pos >= 0]
    L = np.asarray(tuple(leads), dtype=np.int64)
    rp, rl = np.tile(pos, len(L)), np.repeat(L, len(pos))  # lead-major, the S4 row order
    tg = rp + rl  # target position

    m = same_hour_mean(t)
    cols: dict[str, object] = {"t0": t[rp]}
    for k in LAGS:
        cols[f"t_lag{k}"] = _at(t, rp - k)
    cols["dew0"] = dew[rp]
    cols["spread0"] = t[rp] - dew[rp]
    cols["wind0"] = hourly["wind_mph"].to_numpy("float64")[rp]
    cols["alti0"] = alti[rp]
    cols["alti_d3"] = alti[rp] - _at(alti, rp - 3)
    cols["lead"] = rl
    cols["yday"] = _at(t, tg - 24)  # same clock hour as the target, one day earlier
    cols["diur7"] = m[tg] - m[rp]  # how much warmer the target's clock hour ran, last 7 days

    # Local calendar features: convert each hour once (n + 24 of them) and read its fields once,
    # then gather, instead of converting n x 24 timestamps. Valid because the hours are consecutive.
    hours = pd.date_range(idx[0], periods=n + 24, freq="h") if n else idx
    contiguous = n == 0 or (idx[-1] - idx[0]) == pd.Timedelta(hours=n - 1)
    origin_ts = idx[rp]
    target_ts = origin_ts + pd.to_timedelta(rl, unit="h")
    cols["origin"] = origin_ts
    cols["target_time"] = target_ts
    cols["y"] = _at(t, tg).astype(hourly["temp_f"].dtype)
    if contiguous:
        local = hours.tz_convert(tz)
        hour, minute, yday = local.hour.to_numpy(), local.minute.to_numpy(), local.dayofyear.to_numpy()
        th, tm, td, oh, od = hour[tg], minute[tg], yday[tg], hour[rp], yday[rp]
    else:  # not expected from parse or the lake, but stay correct: convert every timestamp
        tl, ol = target_ts.tz_convert(tz), origin_ts.tz_convert(tz)
        th, tm, td = tl.hour.to_numpy(), tl.minute.to_numpy(), tl.dayofyear.to_numpy()
        oh, od = ol.hour.to_numpy(), ol.dayofyear.to_numpy()
    hod, doy = th + tm / 60, td
    cols["hod_sin"], cols["hod_cos"] = np.sin(2 * np.pi * hod / 24), np.cos(2 * np.pi * hod / 24)
    cols["doy_sin"], cols["doy_cos"] = np.sin(2 * np.pi * doy / 365.25), np.cos(2 * np.pi * doy / 365.25)
    cols["local_hour"], cols["local_doy"] = th, td
    cols["origin_local_hour"], cols["origin_local_doy"] = oh, od

    df = pd.DataFrame(cols)
    keep = ~np.isnan(df["t0"].to_numpy()) if serving else ~(np.isnan(df["t0"].to_numpy()) | df["y"].isna().to_numpy())
    df = df[keep]
    return df.astype({c: "float32" for c in FEATURES if c != "lead"})


def climatology(hourly: pd.DataFrame, tz: str, before: pd.Timestamp, window: int = 7) -> np.ndarray:
    """Mean temperature by (local day of year, local hour) from data strictly before `before`.

    Smoothed over +/- window days, wrapping around the new year. Shape (367, 24); index 0 unused.
    """
    t = hourly.loc[hourly.index < before, "temp_f"].dropna()
    local = t.index.tz_convert(tz)
    g = t.groupby([local.dayofyear, local.hour]).mean().unstack()
    g = g.reindex(index=range(1, 367), columns=range(24))
    vals = g.to_numpy()
    k = 2 * window + 1
    padded = np.concatenate([vals[-window:], vals, vals[:window]])
    sm = np.array([np.nanmean(padded[i : i + k], axis=0) for i in range(366)])
    return np.vstack([np.full((1, 24), np.nan), sm])
