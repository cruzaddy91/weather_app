"""Hourly airport observations from the Iowa Environmental Mesonet (IEM) ASOS archive.

IEM serves the same routine METAR reports that weather.gov's /observations endpoint returns, so a
model trained here sees the same inputs it will get when served. Raw downloads are cached in
model/data/raw (not committed); `fetch_all` is polite: one station at a time, with a pause.
"""

import io
import pathlib
import time
import urllib.request

import numpy as np
import pandas as pd

RAW = pathlib.Path(__file__).resolve().parents[1] / "data" / "raw"
IEM = "https://mesonet.agron.iastate.edu/cgi-bin/request/asos.py"
USER_AGENT = "weather-dashboard/1.0"  # generic client name; never personal contact details
START, END = "2016-01-01", "2026-12-01"

# Training stations span the main US climates; holdout stations are never trained on and test
# whether the model works for a place it has not seen, which is what the site needs.
STATIONS = {
    # station: (local time zone, role)
    "BOI": ("America/Boise", "train"),  # semi-arid basin
    "SEA": ("America/Los_Angeles", "train"),  # marine
    "PHX": ("America/Phoenix", "train"),  # hot desert
    "DEN": ("America/Denver", "train"),  # high plains, chinook swings
    "MSP": ("America/Chicago", "train"),  # cold continental
    "MIA": ("America/New_York", "train"),  # tropical
    "ORD": ("America/Chicago", "train"),  # lake-effect continental
    "BOS": ("America/New_York", "train"),  # coastal northeast
    "SLC": ("America/Denver", "holdout"),
    "ATL": ("America/New_York", "holdout"),
    "DFW": ("America/Chicago", "holdout"),
    "MSO": ("America/Denver", "holdout"),
}
KT_TO_MPH = 1.150779


def url(station: str) -> str:
    s, e = pd.Timestamp(START), pd.Timestamp(END)
    q = (
        f"station={station}&data=tmpf&data=dwpf&data=sknt&data=alti"
        f"&year1={s.year}&month1={s.month}&day1={s.day}&year2={e.year}&month2={e.month}&day2={e.day}"
        "&tz=Etc/UTC&format=onlycomma&latlon=no&missing=empty&trace=empty&report_type=3"
    )
    return f"{IEM}?{q}"


def fetch(station: str, force: bool = False) -> pathlib.Path:
    path = RAW / f"{station}.csv"
    if path.exists() and not force:
        return path
    RAW.mkdir(parents=True, exist_ok=True)
    req = urllib.request.Request(url(station), headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=300) as r:
        body = r.read()
    if not body.startswith(b"station,valid"):
        raise RuntimeError(f"{station}: unexpected IEM response {body[:80]!r}")
    path.write_bytes(body)
    return path


def fetch_all(pause: float = 2.0) -> None:
    for st in STATIONS:
        had = (RAW / f"{st}.csv").exists()
        p = fetch(st)
        print(f"{st}: {'cached' if had else 'downloaded'} {p.stat().st_size / 1e6:.1f} MB")
        if not had:
            time.sleep(pause)


def parse(text: str) -> pd.DataFrame:
    """Raw IEM CSV to one row per UTC hour (temp_f, dew_f, wind_mph, alti_in), gaps as NaN.

    Routine reports land a few minutes before the hour (for example 13:53), so each is rounded to
    the nearest hour; if two land on one hour the later one wins.
    """
    df = pd.read_csv(io.StringIO(text), parse_dates=["valid"])
    df["valid"] = df["valid"].dt.tz_localize("UTC").dt.round("h")
    df = df.drop_duplicates("valid", keep="last").set_index("valid").sort_index()
    out = pd.DataFrame(
        {
            "temp_f": df["tmpf"],
            "dew_f": df["dwpf"],
            "wind_mph": df["sknt"] * KT_TO_MPH,
            "alti_in": df["alti"],
        }
    )
    # Physically impossible readings are sensor faults, not weather.
    out.loc[(out.temp_f < -60) | (out.temp_f > 135), "temp_f"] = np.nan
    full = pd.date_range(out.index.min(), out.index.max(), freq="h", tz="UTC")
    return out.reindex(full).astype("float32")


def load(station: str) -> pd.DataFrame:
    return parse((RAW / f"{station}.csv").read_text())


if __name__ == "__main__":
    fetch_all()
