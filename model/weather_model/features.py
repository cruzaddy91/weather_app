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


def rows(hourly: pd.DataFrame, tz: str, leads=LEADS, origin_every: int = 1, serving: bool = False) -> pd.DataFrame:
    """One row per (origin, lead) with features, the target, and the origin and target times.

    hourly: one row per UTC hour (data.parse output). Rows with no temperature at the origin or the
    target are dropped; other gaps stay NaN (gradient boosting handles them; ridge imputes).
    serving=True keeps rows whose target is still in the future (unknown y); the API uses this, so
    training and serving share one feature function and cannot drift apart.
    """
    t = hourly["temp_f"]
    base = pd.DataFrame(index=hourly.index)
    base["t0"] = t
    for k in LAGS:
        base[f"t_lag{k}"] = t.shift(k)
    base["dew0"] = hourly["dew_f"]
    base["spread0"] = t - hourly["dew_f"]
    base["wind0"] = hourly["wind_mph"]
    base["alti0"] = hourly["alti_in"]
    base["alti_d3"] = hourly["alti_in"] - hourly["alti_in"].shift(3)
    # Mean temperature at the origin's clock hour over the previous DAYS days.
    past_at_origin = pd.concat([t.shift(24 * d) for d in range(1, DAYS + 1)], axis=1).mean(axis=1)

    origins = base.iloc[::origin_every]
    out = []
    for h in leads:
        f = origins.copy()
        f["lead"] = h
        f["yday"] = t.shift(24 - h).reindex(f.index)  # same clock hour as the target, one day earlier
        # Recent diurnal cycle: how much warmer the target's clock hour ran than the origin's,
        # averaged over the last DAYS days. All of those hours are at or before the origin.
        past_at_target = pd.concat([t.shift(24 * d - h) for d in range(1, DAYS + 1)], axis=1).mean(axis=1)
        f["diur7"] = (past_at_target - past_at_origin).reindex(f.index)
        f["origin"] = f.index
        f["target_time"] = f.index + pd.Timedelta(hours=h)
        f["y"] = t.shift(-h).reindex(f.index)
        out.append(f)
    df = pd.concat(out, ignore_index=True)
    local = df["target_time"].dt.tz_convert(tz)
    hod = local.dt.hour + local.dt.minute / 60
    doy = local.dt.dayofyear
    df["hod_sin"], df["hod_cos"] = np.sin(2 * np.pi * hod / 24), np.cos(2 * np.pi * hod / 24)
    df["doy_sin"], df["doy_cos"] = np.sin(2 * np.pi * doy / 365.25), np.cos(2 * np.pi * doy / 365.25)
    df["local_hour"], df["local_doy"] = local.dt.hour, doy
    df["origin_local_hour"] = df["origin"].dt.tz_convert(tz).dt.hour
    df["origin_local_doy"] = df["origin"].dt.tz_convert(tz).dt.dayofyear
    df = df.dropna(subset=["t0"] if serving else ["t0", "y"])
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
