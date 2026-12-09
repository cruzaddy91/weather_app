"""One scheduled job: extract, transform, load, then score. Shared by the CLI and AWS Lambda.

On AWS, EventBridge Scheduler invokes `handler` hourly. The function's reserved concurrency is 1,
so two runs can never overlap: the platform enforces mutual exclusion on the lake, the way a lock
would, without one to forget to release. LAKE_URI names the lake (s3://bucket/lake on AWS).
"""

import asyncio
import logging
import os

import httpx
import pandas as pd
from weather_api import log as applog

from . import etl, score
from .lake import Lake


def run_once(lake: Lake, stations=etl.STATIONS, workers: int = 4) -> dict:
    async def go():
        async with httpx.AsyncClient(follow_redirects=True) as client:  # timeouts are set per call
            return await etl.run(lake, client, pd.Timestamp.now(tz="UTC"), list(stations), workers)

    report = asyncio.run(go())
    _, work = score.update(lake, pd.Timestamp.now(tz="UTC"))
    return {k: report[k] for k in ("run_hour", "ok", "upstream_calls", "rate_limit_wait_s", "wall_s")} | {
        "retries": sum(h["retries"] for h in report["upstream"].values()),
        "scored": work,
        "failed": {k: v["error"] for k, v in report["stations"].items() if not v["ok"]},
    }


def handler(event, context) -> dict:
    """Lambda entry point. The event is ignored: every run does the same idempotent work."""
    applog.setup(os.environ.get("LOG_LEVEL", "INFO"))
    summary = run_once(Lake(os.environ["LAKE_URI"]))
    logging.getLogger("weather.pipeline").info("run", extra={"fields": summary})
    if summary["ok"] == 0:
        raise RuntimeError(f"every station failed: {summary['failed']}")  # surfaces as a Lambda error metric
    return summary
