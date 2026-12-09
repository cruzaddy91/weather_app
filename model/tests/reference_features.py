"""The S4 feature function, kept verbatim as the oracle for the S5d rewrite.

tests/test_features.py checks that features.rows matches this on synthetic and real data, gaps
included, and bench/run.py times both. It loops over leads and rebuilds the 7-day means each time.
"""

import numpy as np
import pandas as pd

from weather_model.features import DAYS, FEATURES, LAGS, LEADS


def rows_reference(
    hourly: pd.DataFrame, tz: str, leads=LEADS, origin_every: int = 1, serving: bool = False
) -> pd.DataFrame:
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
