#!/usr/bin/env python3
"""Record real upstream responses once, so API tests run offline against real shapes.

Writes api/tests/fixtures/<name>.json for one location (Boise, ID by default). Re-run when
weather.gov or Nominatim change their payloads; a contract test failing is the signal.

    python tools/record_fixtures.py ["Boise, ID"]
"""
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


if __name__ == "__main__":
    main()
