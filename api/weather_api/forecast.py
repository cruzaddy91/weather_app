"""Serve the S4 model (ADR 0001): the station's temperature for the next 24 hours.

Training read the IEM archive's routine hourly reports; here the same reports come from
weather.gov. `hourly_from_nws` turns weather.gov observations into the exact frame
`weather_model.data.parse` builds from IEM, and the features come from the same
`weather_model.features.rows` function training used, so the two cannot drift apart.
api/tests/test_forecast.py checks both against recorded data from the same hours.
"""

import os
import pathlib
from collections import Counter
from datetime import UTC, datetime, timedelta

import joblib
import numpy as np
import pandas as pd
from weather_model import features

from . import units as U
from .models import ModelForecast, ModelHour

DEFAULT_PATH = pathlib.Path(__file__).resolve().parents[2] / "model" / "artifacts" / "gbm.joblib"
HISTORY_DAYS = 8  # features reach back 7 days plus 24 hours of lags
WINDOW_HOURS = 48  # weather.gov returns at most 500 observations per call, so fetch in windows
NAME = "Gradient boosting on recent observations (ADR 0001)"


def history_windows(now: datetime) -> list[tuple[str, str]]:
    end = now.replace(minute=0, second=0, microsecond=0) + timedelta(hours=1)
    start = end - timedelta(days=HISTORY_DAYS)
    out = []
    t = start
    while t < end:
        out.append((t.isoformat(), min(t + timedelta(hours=WINDOW_HOURS), end).isoformat()))
        t += timedelta(hours=WINDOW_HOURS)
    return out


def _v(p: dict, name: str):
    q = p.get(name) or {}
    return q.get("value"), q.get("unitCode", "")


def hourly_from_nws(feature_lists: list[list[dict]]) -> pd.DataFrame:
    """weather.gov observations to one row per UTC hour, matching data.parse on IEM.

    weather.gov mixes 5-minute readings in with the routine hourly report. Each station files its
    routine report at a fixed minute (53 at most airports); the most common minute from 45 to 59 is
    taken as the routine one. weather.gov also drops some routine reports (2 to 7 a day at KBOI in
    the recording) while keeping the 5-minute readings from the same sensor, so each hour takes its
    routine report when present and otherwise the reading nearest the routine minute, within 10
    minutes. The filled hours are listed in frame.attrs["filled"].
    """
    obs = {}
    for feats in feature_lists:
        for f in feats or []:
            p = f.get("properties", {})
            if p.get("timestamp"):
                obs[p["timestamp"]] = p  # windows overlap at the edges; one entry per timestamp
    if not obs:
        return pd.DataFrame(columns=["temp_f", "dew_f", "wind_mph", "alti_in"], dtype="float32")
    times = pd.to_datetime(list(obs), utc=True)
    late = Counter(t.minute for t in times if t.minute >= 45)
    routine = late.most_common(1)[0][0] if late else None
    if routine is None:
        return pd.DataFrame(columns=["temp_f", "dew_f", "wind_mph", "alti_in"], dtype="float32")
    best: dict[pd.Timestamp, tuple[pd.Timedelta, pd.Timestamp, dict]] = {}
    for t, p in zip(times, obs.values(), strict=True):
        if (p.get("temperature") or {}).get("value") is None:
            continue
        anchor = t + pd.Timedelta(minutes=60 - routine)  # the routine report lands exactly on the hour
        hour = anchor.round("h")
        dist = abs(anchor - hour)
        if dist <= pd.Timedelta(minutes=10) and (hour not in best or dist < best[hour][0]):
            best[hour] = (dist, t, p)
    rows, filled = [], []
    for hour, (dist, _t, p) in sorted(best.items()):
        if dist:
            filled.append(hour)
        temp_c = U.temp_to_c(*_v(p, "temperature"))
        dew_c = U.temp_to_c(*_v(p, "dewpoint"))
        pa, _ = _v(p, "barometricPressure")
        rows.append(
            {
                "valid": hour,
                "temp_f": U.c_to_f(temp_c),
                "dew_f": U.c_to_f(dew_c),
                "wind_mph": U.speed_to_mph(*_v(p, "windSpeed")),
                "alti_in": None if pa is None else pa / 3386.389,  # METAR altimeter setting, Pa to inHg
            }
        )
    if not rows:
        return pd.DataFrame(columns=["temp_f", "dew_f", "wind_mph", "alti_in"], dtype="float32")
    df = pd.DataFrame(rows).sort_values("valid").drop_duplicates("valid", keep="last").set_index("valid")
    df = df.astype("float64")
    df.loc[(df.temp_f < -60) | (df.temp_f > 135), "temp_f"] = np.nan
    full = pd.date_range(df.index.min(), df.index.max(), freq="h", tz="UTC")
    out = df.reindex(full).astype("float32")
    out.attrs["filled"] = filled
    return out


class Forecaster:
    """Loads the model once per process (one Lambda container), then predicts in milliseconds."""

    def __init__(self, path: str | os.PathLike | None = None):
        self.path = pathlib.Path(path or os.environ.get("MODEL_PATH") or DEFAULT_PATH)
        self._bundle = None

    @property
    def available(self) -> bool:
        return self.path.exists()

    def _load(self):
        if self._bundle is None:
            self._bundle = joblib.load(self.path)
            assert self._bundle["features"] == list(features.FEATURES), "model and feature code disagree"
        return self._bundle

    def predict(self, hourly: pd.DataFrame, tz: str, station: str) -> ModelForecast | None:
        """24 hourly temperatures from the latest hour with a temperature, or None if too little data."""
        t = hourly["temp_f"] if len(hourly) else pd.Series(dtype="float32")
        if t.notna().sum() < 24:
            return None
        origin = t.last_valid_index()
        frame = hourly.loc[:origin]
        rows = features.rows(frame, tz, serving=True)
        rows = rows[rows["origin"] == origin].sort_values("lead")
        if len(rows) != len(features.LEADS):
            return None
        bundle = self._load()
        X = rows[features.FEATURES].to_numpy(dtype="float32")
        temps_f = rows["t0"].to_numpy() + bundle["model"].predict(X)
        return ModelForecast(
            name=NAME,
            station=station,
            issued=origin.to_pydatetime().isoformat(),
            hours=[
                ModelHour(start=tt.to_pydatetime().isoformat(), temp_f=U.rnd(f), temp_c=U.rnd(U.f_to_c(f)))
                for tt, f in zip(rows["target_time"], temps_f, strict=True)
            ],
        )


def now_utc() -> datetime:
    return datetime.now(UTC)
