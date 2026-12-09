"""Command line.

    python -m weather_pipeline run   [--lake DIR] [--workers N] [--stations BOI,SEA]
    python -m weather_pipeline score [--lake DIR] [--rebuild]

`run` also scores newly settled hours at the end (streaming, cheap). `score --rebuild` drops the
running sums and scores every stored forecast again.

Locally the lake is pipeline/lake (not committed). S6 runs the same code on a schedule in AWS.
"""

import argparse
import json
import pathlib

import pandas as pd
from weather_api import log as applog

from . import etl, job, score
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
        print(json.dumps(job.run_once(lake, a.stations.split(","), a.workers), indent=2))
    else:
        fn = score.rebuild if a.rebuild else score.update
        board, work = fn(lake, pd.Timestamp.now(tz="UTC"))
        print(json.dumps(board | {"work": work}, indent=2))


if __name__ == "__main__":
    main()
