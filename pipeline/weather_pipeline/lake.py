"""The load side: a small data lake of partitioned Parquet files, plus checkpoints.

    obs/station=BOI/date=2026-12-08.parquet            one row per station hour, upserted
    forecasts/station=BOI/issued=2026-12-08T17.parquet  one file per station per run hour
    state.json                                          checkpoints and cached station metadata
    score_state.json                                    running sums behind the scoreboard
    runs/2026-12-08T17.json                             what each run did, for debugging
    scoreboard.json                                     forecast error by source and lead

The same layout lives in a local folder or in S3, chosen by the root: a path, or s3://bucket/prefix.
Both stores write whole objects atomically. Locally that is a temp file in the same folder renamed
over the target (a rename within one file system is atomic), so a crash leaves the old file, never
half a file. In S3 a PUT is already atomic, and reads after it are strongly consistent.
Observations upsert on the hour (the later report wins), and a forecast file is keyed by its run
hour, so rerunning the same hour rewrites the same rows: the pipeline is idempotent.
"""

import io
import json
import os
import pathlib
import tempfile
from typing import Protocol

import pandas as pd

OBS_COLS = ["temp_f", "dew_f", "wind_mph", "alti_in", "filled"]


def _no_obs() -> pd.DataFrame:
    """An empty observation frame that still has a UTC time index, so time comparisons work on it."""
    return pd.DataFrame(columns=OBS_COLS, index=pd.DatetimeIndex([], tz="UTC", name="valid"))


class Store(Protocol):
    def read(self, key: str) -> bytes | None: ...
    def write(self, key: str, data: bytes) -> None: ...
    def list(self, prefix: str) -> list[str]: ...


class LocalStore:
    def __init__(self, root: str | os.PathLike):
        self.root = pathlib.Path(root)

    def read(self, key: str) -> bytes | None:
        path = self.root / key
        return path.read_bytes() if path.exists() else None

    def write(self, key: str, data: bytes) -> None:
        path = self.root / key
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
        try:
            with os.fdopen(fd, "wb") as f:
                f.write(data)
            os.replace(tmp, path)
        except BaseException:
            pathlib.Path(tmp).unlink(missing_ok=True)
            raise

    def list(self, prefix: str) -> list[str]:
        base = self.root / prefix
        if not base.exists():
            return []
        return sorted(
            str(p.relative_to(self.root)) for p in base.rglob("*") if p.is_file() and not p.name.startswith(".")
        )


class S3Store:
    """Objects under s3://bucket/prefix. Encryption is the bucket's default (SSE-KMS in S6)."""

    def __init__(self, uri: str, client=None):
        bucket, _, prefix = uri.removeprefix("s3://").partition("/")
        self.bucket, self.prefix = bucket, prefix.strip("/")
        if client is None:
            import boto3  # imported here so local runs and the API do not need it

            client = boto3.client("s3")
        self.s3 = client

    def _key(self, key: str) -> str:
        return f"{self.prefix}/{key}" if self.prefix else key

    def read(self, key: str) -> bytes | None:
        try:
            return self.s3.get_object(Bucket=self.bucket, Key=self._key(key))["Body"].read()
        except self.s3.exceptions.NoSuchKey:
            return None

    def write(self, key: str, data: bytes) -> None:
        self.s3.put_object(Bucket=self.bucket, Key=self._key(key), Body=data)

    def list(self, prefix: str) -> list[str]:
        cut = len(self._key(""))
        keys = []
        for page in self.s3.get_paginator("list_objects_v2").paginate(Bucket=self.bucket, Prefix=self._key(prefix)):
            keys += [o["Key"][cut:] for o in page.get("Contents", [])]
        return sorted(keys)


def store_for(root: str | os.PathLike) -> Store:
    return S3Store(str(root)) if str(root).startswith("s3://") else LocalStore(root)


def _parquet(frame: pd.DataFrame) -> bytes:
    buf = io.BytesIO()
    frame.to_parquet(buf)
    return buf.getvalue()


def _part(key: str, name: str) -> str:
    """The value of a name=value path segment: _part('obs/station=BOI/x', 'station') == 'BOI'."""
    seg = next(s for s in key.split("/") if s.startswith(f"{name}="))
    return seg.split("=", 1)[1].removesuffix(".parquet")


class Lake:
    def __init__(self, root: str | os.PathLike, store: Store | None = None):
        self.root = str(root)
        self.store = store or store_for(root)

    # --- observations ---------------------------------------------------------------------------
    @staticmethod
    def _obs_key(station: str, day: str) -> str:
        return f"obs/station={station}/date={day}.parquet"

    def upsert_obs(self, station: str, frame: pd.DataFrame) -> int:
        """Merge hourly rows into their date partitions. Returns rows written (new or changed)."""
        frame = frame.dropna(subset=["temp_f"])
        if frame.empty:
            return 0
        frame = frame[OBS_COLS].copy()
        frame.attrs = {}  # pandas writes attrs into Parquet metadata as JSON; the lake keeps data only
        frame.index.name = "valid"
        written = 0
        for day, part in frame.groupby(frame.index.strftime("%Y-%m-%d")):
            key = self._obs_key(station, day)
            raw = self.store.read(key)
            if raw is not None:
                old = pd.read_parquet(io.BytesIO(raw))
                # A row counts as written when it is new or any value changed (NaN equals NaN here).
                aligned = old.reindex(part.index)
                same = ((aligned == part) | (aligned.isna() & part.isna())).all(axis=1)
                changed = int((~same).sum())
                if not changed:
                    continue  # nothing new: skip the write (cheaper, and S3 versions stay meaningful)
                written += changed
                merged = pd.concat([old, part])
                merged = merged[~merged.index.duplicated(keep="last")].sort_index()
            else:
                merged = part.sort_index()
                written += len(part)
            self.store.write(key, _parquet(merged))
        return written

    def read_obs(self, station: str, since: pd.Timestamp) -> pd.DataFrame:
        keys = self.store.list(f"obs/station={station}/")
        keep = [k for k in keys if _part(k, "date") >= since.strftime("%Y-%m-%d")]
        if not keep:
            return _no_obs()
        df = pd.concat([pd.read_parquet(io.BytesIO(self.store.read(k))) for k in keep]).sort_index()
        df = df[df.index >= since]
        if df.empty:  # e.g. asked from a future hour on the first run: nothing yet, not an error
            return _no_obs()
        full = pd.date_range(df.index.min(), df.index.max(), freq="h", tz="UTC")
        return df.reindex(full)

    # --- forecasts --------------------------------------------------------------------------------
    def write_forecasts(self, station: str, issued: pd.Timestamp, frame: pd.DataFrame) -> None:
        out = frame.reset_index(drop=True)
        out.attrs = {}
        self.store.write(f"forecasts/station={station}/issued={issued:%Y-%m-%dT%H}.parquet", _parquet(out))

    def forecast_keys(self, station: str) -> list[str]:
        return [k for k in self.store.list(f"forecasts/station={station}/") if k.endswith(".parquet")]

    def stations(self, table: str) -> list[str]:
        return sorted({_part(k, "station") for k in self.store.list(f"{table}/") if "station=" in k})

    def read_parquet(self, key: str) -> pd.DataFrame:
        return pd.read_parquet(io.BytesIO(self.store.read(key)))

    def read_table(self, table: str) -> pd.DataFrame:
        keys = [k for k in self.store.list(f"{table}/") if k.endswith(".parquet")]
        if not keys:
            return pd.DataFrame()
        parts = []
        for k in keys:
            df = self.read_parquet(k)
            df["station"] = _part(k, "station")
            parts.append(df)
        return pd.concat(parts)

    # --- small JSON documents ---------------------------------------------------------------------
    def read_json(self, name: str, default=None):
        raw = self.store.read(name)
        return json.loads(raw) if raw is not None else default

    def write_json(self, name: str, data) -> None:
        self.store.write(name, (json.dumps(data, indent=2, default=str) + "\n").encode())
