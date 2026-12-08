"""The load side: a small data lake of partitioned Parquet files, plus checkpoints.

    lake/
      obs/station=BOI/date=2026-12-08.parquet          one row per station hour, upserted
      forecasts/station=BOI/issued=2026-12-08T17.parquet  one file per station per run hour
      state.json                                        checkpoints and cached station metadata
      runs/2026-12-08T17.json                           what each run did, for debugging
      scoreboard.json                                   forecast error by source and lead

Every write goes to a temporary file in the same folder and is then renamed over the target.
A rename within one file system is atomic, so a crash mid-write leaves the old file, never half a
file. Observations upsert on the hour (the later report wins), and a forecast file is keyed by its
run hour, so rerunning the same hour rewrites the same rows: the pipeline is idempotent.
Locally the root is a folder; in S6 the same layout lives in S3.
"""

import json
import os
import pathlib
import tempfile

import pandas as pd

OBS_COLS = ["temp_f", "dew_f", "wind_mph", "alti_in", "filled"]


def _atomic_write(path: pathlib.Path, write) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    os.close(fd)
    try:
        write(tmp)
        os.replace(tmp, path)
    except BaseException:
        pathlib.Path(tmp).unlink(missing_ok=True)
        raise


class Lake:
    def __init__(self, root: str | os.PathLike):
        self.root = pathlib.Path(root)

    # --- observations ---------------------------------------------------------------------------
    def _obs_path(self, station: str, day: str) -> pathlib.Path:
        return self.root / "obs" / f"station={station}" / f"date={day}.parquet"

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
            path = self._obs_path(station, day)
            if path.exists():
                old = pd.read_parquet(path)
                # A row counts as written when it is new or any value changed (NaN equals NaN here).
                aligned = old.reindex(part.index)
                same = ((aligned == part) | (aligned.isna() & part.isna())).all(axis=1)
                written += int((~same).sum())
                merged = pd.concat([old, part])
                merged = merged[~merged.index.duplicated(keep="last")].sort_index()
            else:
                merged = part.sort_index()
                written += len(part)
            _atomic_write(path, lambda tmp, m=merged: m.to_parquet(tmp))
        return written

    def read_obs(self, station: str, since: pd.Timestamp) -> pd.DataFrame:
        folder = self.root / "obs" / f"station={station}"
        days = sorted(folder.glob("date=*.parquet")) if folder.exists() else []
        keep = [p for p in days if p.stem.split("=")[1] >= since.strftime("%Y-%m-%d")]
        if not keep:
            return pd.DataFrame(columns=OBS_COLS)
        df = pd.concat([pd.read_parquet(p) for p in keep]).sort_index()
        df = df[df.index >= since]
        full = pd.date_range(df.index.min(), df.index.max(), freq="h", tz="UTC")
        return df.reindex(full)

    # --- forecasts --------------------------------------------------------------------------------
    def write_forecasts(self, station: str, issued: pd.Timestamp, frame: pd.DataFrame) -> None:
        path = self.root / "forecasts" / f"station={station}" / f"issued={issued:%Y-%m-%dT%H}.parquet"
        out = frame.reset_index(drop=True)
        out.attrs = {}
        _atomic_write(path, lambda tmp: out.to_parquet(tmp))

    def read_table(self, table: str) -> pd.DataFrame:
        files = sorted((self.root / table).glob("station=*/*.parquet"))
        if not files:
            return pd.DataFrame()
        parts = []
        for p in files:
            df = pd.read_parquet(p)
            df["station"] = p.parent.name.split("=")[1]
            parts.append(df)
        return pd.concat(parts)

    # --- small JSON documents ---------------------------------------------------------------------
    def read_json(self, name: str, default=None):
        path = self.root / name
        return json.loads(path.read_text()) if path.exists() else default

    def write_json(self, name: str, data) -> None:
        _atomic_write(
            self.root / name, lambda tmp: pathlib.Path(tmp).write_text(json.dumps(data, indent=2, default=str) + "\n")
        )
