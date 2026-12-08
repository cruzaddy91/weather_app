"""Write web/src/lib/mock.json: the real API response for the recorded Boise fixtures.

The front end's mock mode and its browser tests read this file, so the UI is always built against
the exact shape the API returns. api/tests/test_contract.py fails if the two drift apart.

    .venv/bin/python tools/export_mock.py      # or: make mock
"""

import asyncio
import json
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "api"), str(ROOT / "api" / "tests"), str(ROOT / "model")]

import httpx  # noqa: E402
from conftest import FakeUpstream  # noqa: E402
from weather_api.forecast import Forecaster  # noqa: E402
from weather_api.service import WeatherService  # noqa: E402

OUT = ROOT / "web" / "src" / "lib" / "mock.json"
QUERY = "Boise, ID"


async def build() -> dict:
    async with httpx.AsyncClient(transport=httpx.MockTransport(FakeUpstream())) as client:
        wx = await WeatherService(client, nominatim_interval=0, forecaster=Forecaster()).weather(QUERY)
    return wx.model_dump(mode="json")


def render(data: dict) -> str:
    return json.dumps(data, indent=2) + "\n"


if __name__ == "__main__":
    OUT.write_text(render(asyncio.run(build())))
    print(f"wrote {OUT.relative_to(ROOT)}")
