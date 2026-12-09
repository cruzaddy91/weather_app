"""Command line.

    python -m weather_pipeline run   [--lake DIR] [--workers N] [--stations BOI,SEA]
    python -m weather_pipeline score [--lake DIR] [--rebuild]

`run` also scores newly settled hours at the end (streaming, cheap). `score --rebuild` drops the
running sums and scores every stored forecast again.

Locally the lake is pipeline/lake (not committed). S6 runs the same code on a schedule in AWS.
"""

import argparse
import asyncio
import json
import pathlib

import httpx
import pandas as pd
from weather_api import log as applog

from . import etl, score
from .lake import Lake

DEFAULT_LAKE = pathlib.Path(__file__).resolve().parents[1] / "lake"


def main() -> None:
    ap = argparse.ArgumentParser(prog="weather_pipeline")
    ap.add_argument("command", choices=["run", "score"])
    ap.add_argument("--lake", default=str(DEFAULT_LAKE))
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--stations", default=",".join(etl.STATIONS))
    ap.add_argument("--rebuild", action="store_true", help="score: recompute from every stored file")
    ap.add_argument("--log-level", default="WARNING", help="JSON logs on stderr; INFO shows every upstream call")
    a = ap.parse_args()
    applog.setup(a.log_level)
    lake = Lake(a.lake)
    if a.command == "run":

        async def go():
            async with httpx.AsyncClient(follow_redirects=True) as client:  # timeouts are set per call
                return await etl.run(lake, client, pd.Timestamp.now(tz="UTC"), a.stations.split(","), a.workers)

        report = asyncio.run(go())
        _, work = score.update(lake, pd.Timestamp.now(tz="UTC"))
        bad = {k: v["error"] for k, v in report["stations"].items() if not v["ok"]}
        print(
            json.dumps(
                {k: report[k] for k in ("run_hour", "ok", "upstream_calls", "rate_limit_wait_s", "wall_s")}
                | {"retries": sum(h["retries"] for h in report["upstream"].values())}
                | {"scored": work}
                | {"failed": bad},
                indent=2,
            )
        )
    else:
        fn = score.rebuild if a.rebuild else score.update
        board, work = fn(lake, pd.Timestamp.now(tz="UTC"))
        print(json.dumps(board | {"work": work}, indent=2))


if __name__ == "__main__":
    main()
