"""Command line.

    python -m weather_pipeline run   [--lake DIR] [--workers N] [--stations BOI,SEA]
    python -m weather_pipeline score [--lake DIR]

Locally the lake is pipeline/lake (not committed). S6 runs the same code on a schedule in AWS.
"""

import argparse
import asyncio
import json
import pathlib

import httpx
import pandas as pd

from . import etl, score
from .lake import Lake

DEFAULT_LAKE = pathlib.Path(__file__).resolve().parents[1] / "lake"


def main() -> None:
    ap = argparse.ArgumentParser(prog="weather_pipeline")
    ap.add_argument("command", choices=["run", "score"])
    ap.add_argument("--lake", default=str(DEFAULT_LAKE))
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--stations", default=",".join(etl.STATIONS))
    a = ap.parse_args()
    lake = Lake(a.lake)
    if a.command == "run":

        async def go():
            async with httpx.AsyncClient(timeout=httpx.Timeout(20.0), follow_redirects=True) as client:
                return await etl.run(lake, client, pd.Timestamp.now(tz="UTC"), a.stations.split(","), a.workers)

        report = asyncio.run(go())
        bad = {k: v["error"] for k, v in report["stations"].items() if not v["ok"]}
        print(
            json.dumps(
                {k: report[k] for k in ("run_hour", "ok", "upstream_calls", "rate_limit_wait_s", "wall_s")}
                | {"failed": bad},
                indent=2,
            )
        )
    else:
        print(json.dumps(score.write(lake), indent=2))


if __name__ == "__main__":
    main()
