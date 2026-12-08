"""FastAPI app. Runs locally with uvicorn and on AWS Lambda through Mangum (`handler`).

uvicorn weather_api.main:app --reload     # from api/
"""

import os
from contextlib import asynccontextmanager

import httpx
from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from mangum import Mangum

from .forecast import Forecaster
from .models import Weather
from .service import LocationNotFound, UpstreamError, WeatherService


@asynccontextmanager
async def lifespan(app: FastAPI):
    # One pooled client per process: connection reuse to weather.gov is a large share of latency.
    async with httpx.AsyncClient(timeout=httpx.Timeout(10.0), follow_redirects=True) as client:
        app.state.service = WeatherService(client, forecaster=Forecaster())
        yield


app = FastAPI(title="Weather Dashboard API", version="1.0.0", lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    # Comma-separated list; the deployed site origin is set in the Lambda environment.
    allow_origins=[o for o in os.environ.get("ALLOWED_ORIGINS", "http://localhost:3000").split(",") if o],
    allow_methods=["GET"],
    allow_headers=[],
)


@app.get("/v1/health")
async def health() -> dict:
    return {"ok": True}


@app.get("/v1/weather", response_model=Weather)
async def weather(
    q: str = Query(..., min_length=2, max_length=100, description="City and state, or a ZIP code"),
) -> Weather:
    try:
        return await app.state.service.weather(q)
    except LocationNotFound as e:
        raise HTTPException(status_code=404, detail=f"Location not found: {e}") from e
    except UpstreamError as e:
        raise HTTPException(status_code=502, detail="Weather service unavailable, try again shortly") from e


handler = Mangum(app, lifespan="auto")
