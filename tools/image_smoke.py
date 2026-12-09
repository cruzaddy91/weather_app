"""Run the built image under the Lambda runtime interface emulator and invoke both handlers.

    make image-smoke

The API gets API Gateway (HTTP API, payload 2.0) events, exactly what AWS will send. The pipeline
runs one live pass for two stations into a lake inside the container. Live: it calls weather.gov.
"""

import json
import subprocess
import sys
import time
import urllib.request

IMAGE = "weather-app:local"


def event(path: str, query: str = "") -> dict:
    return {
        "version": "2.0",
        "routeKey": "$default",
        "rawPath": path,
        "rawQueryString": query,
        "headers": {"host": "smoke.local", "x-request-id": "smoke-image"},
        "requestContext": {
            "http": {
                "method": "GET",
                "path": path,
                "protocol": "HTTP/1.1",
                "sourceIp": "127.0.0.1",
                "userAgent": "smoke",
            },
            "requestId": "smoke",
            "stage": "$default",
        },
        "isBase64Encoded": False,
    }


def start(port: int, cmd: str, env: dict) -> str:
    args = ["docker", "run", "-d", "--rm", "-p", f"{port}:8080"]
    for k, v in env.items():
        args += ["-e", f"{k}={v}"]
    return subprocess.check_output([*args, IMAGE, cmd], text=True).strip()


def invoke(port: int, payload: dict) -> dict:
    url = f"http://localhost:{port}/2015-03-31/functions/function/invocations"
    for _ in range(50):
        try:
            req = urllib.request.Request(
                url, json.dumps(payload).encode(), {"Content-Type": "application/json"}
            )
            with urllib.request.urlopen(req, timeout=120) as r:
                return json.loads(r.read())
        except (ConnectionError, urllib.error.URLError):
            time.sleep(0.2)
    raise RuntimeError("emulator did not answer")


def main() -> int:
    api = start(9101, "weather_api.main.handler", {"LAKE_URI": "/tmp/lake"})
    pipe = start(
        9102,
        "weather_pipeline.job.handler",
        {"LAKE_URI": "/tmp/lake", "LOG_LEVEL": "WARNING"},
    )
    failures = []
    try:
        t0 = time.perf_counter()
        r = invoke(9101, event("/v1/weather", "q=Boise%2C%20ID"))
        body = json.loads(r["body"])
        cold = time.perf_counter() - t0
        ok = (
            r["statusCode"] == 200
            and body["model"]
            and len(body["model"]["hours"]) == 24
        )
        print(
            f"api /v1/weather     {r['statusCode']}  model hours {len(body['model']['hours']) if body.get('model') else 0}  {cold:.1f} s cold"
        )
        failures += [] if ok else ["weather"]
        print(f"api request id      {r['headers'].get('x-request-id')}")
        failures += (
            [] if r["headers"].get("x-request-id") == "smoke-image" else ["request id"]
        )
        r = invoke(9101, event("/v1/health/deep"))
        deep = json.loads(r["body"])
        print(
            f"api /v1/health/deep {r['statusCode']}  ok {deep['ok']}  model {deep['model']['loaded']}"
        )
        failures += (
            []
            if r["statusCode"] == 200 and deep["model"]["loaded"]
            else ["deep health"]
        )
        t0 = time.perf_counter()
        summary = invoke(9102, {"source": "smoke"})
        print(
            f"pipeline            ok {summary.get('ok')}  calls {summary.get('upstream_calls')}  {time.perf_counter() - t0:.1f} s"
        )
        failures += [] if summary.get("ok") == 12 else ["pipeline"]
    finally:
        subprocess.run(["docker", "stop", api, pipe], capture_output=True)
    print("IMAGE SMOKE PASSED" if not failures else f"IMAGE SMOKE FAILED: {failures}")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
