"""Score stored forecasts against what was later observed: NWS and our model, side by side.

Only target hours that both sources forecast at the same lead are compared (a paired comparison),
so neither side is scored on easier hours.

Two ways to get the same numbers:

    full(lake)     reads every forecast file and joins it to every observation. O(all history)
                   per call; it is the oracle the tests compare against.
    update(lake)   streaming. Keeps running sums of absolute error and counts per
                   (source, station, lead) in score_state.json, plus a watermark per station: the
                   last target hour already scored. Each run reads only forecast files that can
                   still hold an unscored hour (issued in the last 24 hours before the watermark
                   or later) and observations after the watermark, adds their errors to the sums,
                   and moves the watermark. O(new hours) per run, so the cost stays flat as months
                   of forecasts pile up.

A mean is a sum divided by a count, and sums merge by adding, so any grouping (by lead bucket, by
station, overall) is computed from the finest sums at the end without revisiting rows.

Hours are scored only once they are SETTLE old. The pipeline re-reads the last two hours of
observations each run (late and corrected reports), so a younger hour can still change; scoring it
then would freeze a value that might be replaced.
"""

from datetime import timedelta

import pandas as pd

from .lake import Lake

BUCKETS = [(1, 3), (4, 6), (7, 12), (13, 18), (19, 24)]
MIN_DAYS_FOR_VERDICT = 30
SETTLE = timedelta(hours=3)
STATE = "score_state.json"


def _pairs(fc: pd.DataFrame, obs: pd.DataFrame) -> pd.DataFrame:
    """Join forecasts to observations and keep (station, issued, lead) keys both sources have."""
    if fc.empty or obs.empty:
        return pd.DataFrame(columns=["station", "source", "lead_h", "target_time", "abs_err"])
    obs = obs.rename_axis("valid").reset_index()[["station", "valid", "temp_f"]]
    m = fc.merge(obs, left_on=["station", "target_time"], right_on=["station", "valid"], suffixes=("", "_obs"))
    m = m.dropna(subset=["temp_f", "temp_f_obs"])
    m = m[m.groupby(["station", "issued", "lead_h"])["source"].transform("nunique") == 2]
    m = m.assign(abs_err=(m["temp_f"] - m["temp_f_obs"]).abs())
    return m[["station", "source", "lead_h", "target_time", "abs_err"]]


def _empty() -> dict:
    return {"version": 1, "watermark": {}, "sums": {}, "first": None, "last": None}


def _add(state: dict, pairs: pd.DataFrame) -> None:
    """Fold scored pairs into the running sums: one groupby over the new rows only."""
    if pairs.empty:
        return
    g = pairs.groupby(["source", "station", "lead_h"])["abs_err"].agg(["sum", "count"])
    for (src, st, lead), row in g.iterrows():
        key = f"{src}|{st}|{int(lead)}"
        s, c = state["sums"].get(key, (0.0, 0))
        state["sums"][key] = (s + float(row["sum"]), c + int(row["count"]))
    lo, hi = pairs["target_time"].min().isoformat(), pairs["target_time"].max().isoformat()
    state["first"] = min(filter(None, [state["first"], lo]))
    state["last"] = max(filter(None, [state["last"], hi]))


def board(state: dict) -> dict:
    """The published scoreboard, from sums alone."""
    sums: dict[str, dict] = {}
    for key, (s, c) in state["sums"].items():
        src, st, lead = key.split("|")
        sums.setdefault(src, {})[(st, int(lead))] = (s, c)

    def mae(items):
        s = sum(v[0] for v in items)
        c = sum(v[1] for v in items)
        return round(s / c, 3) if c else None

    out = {}
    for src, cells in sorted(sums.items()):
        out[src] = {
            "mae_f": mae(cells.values()),
            "by_lead": {
                f"{a}-{b} h": mae([v for (_, ld), v in cells.items() if a <= ld <= b])
                for a, b in BUCKETS
                if any(a <= ld <= b for _, ld in cells)
            },
            "by_station": {
                st: mae([v for (s2, _), v in cells.items() if s2 == st]) for st in sorted({s for s, _ in cells})
            },
        }
    pairs = sum(c for _, c in next(iter(sums.values()), {}).values()) if sums else 0
    days = 0.0
    if state["first"]:
        days = (pd.Timestamp(state["last"]) - pd.Timestamp(state["first"])) / pd.Timedelta(days=1)
    return {
        "pairs": int(pairs),
        "days": round(float(days), 2),
        "by_source": out,
        "status": "scored" if days >= MIN_DAYS_FOR_VERDICT else "collecting",
    }


def full(lake: Lake, through: pd.Timestamp) -> dict:
    """Recompute from every file. The oracle for update(); also `score --rebuild`."""
    fc, obs = lake.read_table("forecasts"), lake.read_table("obs")
    state = _empty()
    if not fc.empty:
        fc = fc[fc["target_time"] <= through]
    _add(state, _pairs(fc, obs))
    return board(state)


def update(lake: Lake, now: pd.Timestamp) -> tuple[dict, dict]:
    """Score newly settled hours into the saved sums. Returns (scoreboard, work done)."""
    through = now.floor("h") - SETTLE
    state = lake.read_json(STATE) or _empty()
    work = {"forecast_files_read": 0, "pairs_added": 0}
    for folder in sorted((lake.root / "forecasts").glob("station=*")):
        st = folder.name.split("=")[1]
        wm = pd.Timestamp(state["watermark"][st]) if st in state["watermark"] else None
        if wm is not None and wm >= through:
            continue
        # Partition pruning: a file issued at hour I holds targets I+1 .. I+24, so only files
        # issued after wm - 24 h can hold a target after wm. The file name carries I.
        oldest = (wm - timedelta(hours=24)).strftime("%Y-%m-%dT%H") if wm is not None else ""
        files = [p for p in sorted(folder.glob("issued=*.parquet")) if p.stem.split("=")[1] > oldest]
        if not files:
            continue
        fc = pd.concat([pd.read_parquet(p) for p in files], ignore_index=True)
        work["forecast_files_read"] += len(files)
        fc["station"] = st
        lo = wm if wm is not None else fc["target_time"].min() - timedelta(hours=1)
        obs = lake.read_obs(st, lo)
        seen = obs.index[obs["temp_f"].notna() & (obs.index > lo)]
        if not len(seen):
            continue  # nothing observed since the watermark yet (a lagging station): wait
        # Stop at the last observed hour: an hour not yet observed must stay open, or a station
        # that catches up later would have hours the oracle scores and this never does.
        hi = min(through, seen.max())
        fc = fc[(fc["target_time"] > lo) & (fc["target_time"] <= hi)]
        obs = obs[(obs.index > lo) & (obs.index <= hi)].assign(station=st)
        pairs = _pairs(fc, obs)
        _add(state, pairs)
        work["pairs_added"] += int(len(pairs) // 2)
        state["watermark"][st] = hi.isoformat()
    lake.write_json(STATE, state)
    result = board(state)
    lake.write_json("scoreboard.json", result | {"through": through.isoformat()})
    return result, work


def rebuild(lake: Lake, now: pd.Timestamp) -> tuple[dict, dict]:
    """Drop the saved sums and score everything again (after a change to the scoring rules)."""
    lake.write_json(STATE, _empty())
    return update(lake, now)
