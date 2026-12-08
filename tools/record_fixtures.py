#!/usr/bin/env python3
"""Record real upstream responses once, so API tests run offline against real shapes.

Writes api/tests/fixtures/<name>.json for one location (Boise, ID by default), plus the station's
8 days of observations (model input) and IEM's archive of the same hours (parity test). Re-run when
weather.gov or Nominatim change their payloads; a contract test failing is the signal.

    python tools/record_fixtures.py ["Boise, ID"]
"""
import datetime as dt
import json
import pathlib
import sys
import time
import urllib.parse
import urllib.request

UA = "weather-dashboard/1.0"  # generic client name; no personal contact details in headers
OUT = pathlib.Path(__file__).resolve().parents[1] / "api" / "tests" / "fixtures"


def get(url, accept="application/geo+json"):
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": accept})
    with urllib.request.urlopen(req, timeout=20) as r:
        return json.load(r)


def save(name, data):
    (OUT / f"{name}.json").write_text(json.dumps(data, indent=1) + "\n")
    print("saved", name)


def main():
    q = sys.argv[1] if len(sys.argv) > 1 else "Boise, ID"
    geo = get("https://nominatim.openstreetmap.org/search?" + urllib.parse.urlencode(
        {"q": q, "format": "jsonv2", "countrycodes": "us", "limit": 1, "addressdetails": 1}),
        accept="application/json")
    save("geocode", geo)
    lat, lon = round(float(geo[0]["lat"]), 4), round(float(geo[0]["lon"]), 4)
    time.sleep(1)
    points = get(f"https://api.weather.gov/points/{lat},{lon}")
    save("points", points)
    p = points["properties"]
    save("hourly", get(p["forecastHourly"]))
    stations = get(p["observationStations"])
    save("stations", stations)
    sid = stations["features"][0]["properties"]["stationIdentifier"]
    save("observation", get(f"https://api.weather.gov/stations/{sid}/observations/latest"))
    save("station", get(f"https://api.weather.gov/stations/{sid}"))  # pipeline: coordinates and time zone

    # Model input: 8 days in 48-hour windows (weather.gov caps a response at 500 observations).
    # Saved as one merged list; the fake upstream serves it for every window.
    sys.path[:0] = [str(OUT.parents[1]), str(OUT.parents[2] / "model")]
    from weather_api.forecast import history_windows

    feats = []
    for a, b in history_windows(dt.datetime.now(dt.UTC)):
        q = urllib.parse.urlencode({"start": a, "end": b, "limit": 500})
        feats += get(f"https://api.weather.gov/stations/{sid}/observations?{q}")["features"]
    keep = ("timestamp", "temperature", "dewpoint", "windSpeed", "barometricPressure")
    feats = [{"properties": {k: f["properties"].get(k) for k in keep}} for f in feats]  # model fields only
    save("history", {"type": "FeatureCollection", "features": feats})

    # The same hours from IEM, for the training and serving parity test.
    start = dt.datetime.fromisoformat(history_windows(dt.datetime.now(dt.UTC))[0][0])
    end = dt.datetime.now(dt.UTC) + dt.timedelta(days=1)
    q = (f"station={sid[1:]}&data=tmpf&data=dwpf&data=sknt&data=alti&year1={start.year}&month1={start.month}"
         f"&day1={start.day}&year2={end.year}&month2={end.month}&day2={end.day}&tz=Etc/UTC&format=onlycomma"
         "&latlon=no&missing=empty&trace=empty&report_type=3")
    req = urllib.request.Request("https://mesonet.agron.iastate.edu/cgi-bin/request/asos.py?" + q, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=60) as r:
        (OUT / "iem.csv").write_bytes(r.read())
    print("saved iem.csv")


if __name__ == "__main__":
    main()
