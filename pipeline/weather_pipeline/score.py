"""Score stored forecasts against what was later observed: NWS and our model, side by side.

Only target hours that both sources forecast at the same lead are compared (a paired comparison),
so neither side is scored on easier hours. The join is one vectorized merge on (station, target
hour), not a loop over forecasts.
"""

import pandas as pd

from .lake import Lake

BUCKETS = [(1, 3), (4, 6), (7, 12), (13, 18), (19, 24)]
MIN_DAYS_FOR_VERDICT = 30


def scoreboard(lake: Lake) -> dict:
    fc, obs = lake.read_table("forecasts"), lake.read_table("obs")
    empty = {"pairs": 0, "days": 0, "by_source": {}, "status": "collecting"}
    if fc.empty or obs.empty:
        return empty
    obs = obs.reset_index().rename(columns={"index": "valid"})[["station", "valid", "temp_f"]]
    m = fc.merge(obs, left_on=["station", "target_time"], right_on=["station", "valid"], suffixes=("", "_obs"))
    m = m.dropna(subset=["temp_f", "temp_f_obs"])
    # Keep (station, issued, lead) keys that both sources have.
    both = m.groupby(["station", "issued", "lead_h"])["source"].transform("nunique") == 2
    m = m[both]
    if m.empty:
        return empty
    m["abs_err"] = (m["temp_f"] - m["temp_f_obs"]).abs()
    out = {}
    for src, g in m.groupby("source"):
        lead = g["lead_h"]
        out[src] = {
            "mae_f": round(float(g["abs_err"].mean()), 3),
            "by_lead": {
                f"{a}-{b} h": round(float(g.loc[lead.between(a, b), "abs_err"].mean()), 3)
                for a, b in BUCKETS
                if lead.between(a, b).any()
            },
            "by_station": {st: round(float(v), 3) for st, v in g.groupby("station")["abs_err"].mean().items()},
        }
    days = (m["target_time"].max() - m["target_time"].min()) / pd.Timedelta(days=1)
    return {
        "pairs": int(len(m) // 2),
        "days": round(float(days), 2),
        "by_source": out,
        "status": "scored" if days >= MIN_DAYS_FOR_VERDICT else "collecting",
    }


def write(lake: Lake) -> dict:
    board = scoreboard(lake)
    lake.write_json("scoreboard.json", board)
    return board
