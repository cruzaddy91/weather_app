"""The published scoreboard (NWS vs our model), read from the pipeline's lake.

The API reads exactly one object, scoreboard.json, and on AWS its role may read nothing else in
the lake. LAKE_URI is a local folder or s3://bucket/prefix; unset means scores are not configured.
Cached for 5 minutes: the pipeline rewrites the file once an hour.
"""

import json
import os
import pathlib
import time

TTL = 300.0
KEY = "scoreboard.json"


class Scores:
    def __init__(self, uri: str | None = None, client=None, clock=time.monotonic):
        self.uri = uri if uri is not None else os.environ.get("LAKE_URI", "")
        self.client, self.clock = client, clock
        self._hit: tuple[float, dict | None] | None = None

    @property
    def configured(self) -> bool:
        return bool(self.uri)

    def _read(self) -> dict | None:
        if self.uri.startswith("s3://"):
            bucket, _, prefix = self.uri.removeprefix("s3://").partition("/")
            if self.client is None:
                import boto3  # only on AWS, where the image includes it

                self.client = boto3.client("s3")
            key = f"{prefix.strip('/')}/{KEY}" if prefix.strip("/") else KEY
            try:
                body = self.client.get_object(Bucket=bucket, Key=key)["Body"].read()
            except self.client.exceptions.NoSuchKey:
                return None
            return json.loads(body)
        path = pathlib.Path(self.uri) / KEY
        return json.loads(path.read_text()) if path.exists() else None

    def get(self) -> dict | None:
        if self._hit and self.clock() - self._hit[0] < TTL:
            return self._hit[1]
        board = self._read()
        self._hit = (self.clock(), board)
        return board
