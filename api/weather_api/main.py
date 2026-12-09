"""FastAPI app. Runs locally with uvicorn and on AWS Lambda through Mangum (`handler`).

uvicorn weather_api.main:app --reload     # from api/

Every response carries X-Request-ID (the caller's, if it is a safe token, else a new one), and every
log line written while serving it carries the same ID. GET /v1/health/deep reports the upstream
breakers, retries, and latency, plus a cached live probe of weather.gov.
"""

import logging
import os
import re
import time
import uuid
from contextlib import asynccontextmanager

import httpx
from fastapi import FastAPI, HTTPException, Query, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from mangum import Mangum

from . import log as applog
from .forecast import Forecaster
from .models import Weather
from .scores import Scores
from .service import CircuitOpen, LocationNotFound, UpstreamError, WeatherService

SAFE_ID = re.compile(r"^[A-Za-z0-9._-]{1,64}$")  # a caller's ID is echoed into logs, so keep it inert
access = logging.getLogger("weather.access")


@asynccontextmanager
async def lifespan(app: FastAPI):
    applog.setup(os.environ.get("LOG_LEVEL", "INFO"))
    # One pooled client per process: connection reuse to weather.gov is a large share of latency.
    async with httpx.AsyncClient(timeout=httpx.Timeout(10.0), follow_redirects=True) as client:
        app.state.service = WeatherService(client, forecaster=Forecaster())
        app.state.scores = Scores()
        yield


app = FastAPI(title="Weather Dashboard API", version="1.0.0", lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    # Comma-separated list; the deployed site origin is set in the Lambda environment.
    allow_origins=[o for o in os.environ.get("ALLOWED_ORIGINS", "http://localhost:3000").split(",") if o],
    allow_methods=["GET"],
    allow_headers=["X-Request-ID"],
    expose_headers=["X-Request-ID"],
)


@app.middleware("http")
async def request_context(request: Request, call_next):
    given = request.headers.get("X-Request-ID", "")
    rid = given if SAFE_ID.match(given) else uuid.uuid4().hex
    token = applog.request_id.set(rid)
    t0 = time.perf_counter()
    status = 500
    try:
        response = await call_next(request)
        status = response.status_code
        response.headers["X-Request-ID"] = rid
        return response
    finally:
        ms = round((time.perf_counter() - t0) * 1000, 1)
        # The path only: the query string holds the user's location search.
        access.info(
            "request",
            extra={
                "fields": {"method": request.method, "path": request.url.path, "status": status, "ms": ms}
            },
        )
        applog.request_id.reset(token)


@app.get("/v1/health")
async def health() -> dict:
    return {"ok": True}


@app.get("/v1/health/deep")
async def health_deep(response: Response) -> dict:
    """Liveness of the dependencies, not just the process. 503 when weather.gov cannot be reached."""
    svc = app.state.service
    probe = await svc.probe()
    model_loaded = bool(svc.forecaster and svc.forecaster.available)
    if not probe["ok"]:
        response.status_code = 503
    return {
        "ok": probe["ok"],
        "degraded": probe["ok"] and not model_loaded,  # forecasts serve, the model line does not
        "model": {"loaded": model_loaded},
        "probe": probe,
        "upstreams": svc.up.snapshot(),
        "cache_entries": len(svc.cache),
    }


@app.get("/v1/scores")
async def scores(response: Response) -> dict:
    """NWS vs our model, paired MAE by lead and station, as the pipeline last published it."""
    src = getattr(app.state, "scores", None)
    if src is None or not src.configured:
        raise HTTPException(status_code=404, detail="Scores are not configured here")
    try:
        board = src.get()
    except Exception as e:  # the lake is down or unreadable: say so, do not 500 with a trace
        logging.getLogger("weather.scores").warning(
            "read failed", extra={"fields": {"error": type(e).__name__}}
        )
        raise HTTPException(status_code=503, detail="Scores unavailable, try again shortly") from e
    if board is None:
        raise HTTPException(status_code=404, detail="No scores yet: the pipeline has not published")
    response.headers["Cache-Control"] = "public, max-age=300"
    return board


@app.get("/v1/weather", response_model=Weather)
async def weather(
    q: str = Query(..., min_length=2, max_length=100, description="City and state, or a ZIP code"),
) -> Weather:
    try:
        return await app.state.service.weather(q)
    except LocationNotFound as e:
        raise HTTPException(status_code=404, detail=f"Location not found: {e}") from e
    except CircuitOpen as e:
        raise HTTPException(
            status_code=503,
            detail="Weather service unavailable, try again shortly",
            headers={"Retry-After": str(max(1, round(e.retry_after)))},
        ) from e
    except UpstreamError as e:
        raise HTTPException(status_code=502, detail="Weather service unavailable, try again shortly") from e


handler = Mangum(app, lifespan="auto")
