"""Model selection with a strict time split.

    train       origins before 2023-01-01   fit every candidate
    validate    origins in 2023             choose hyperparameters and the winner
    test        origins from 2024-01-01     scored once, after the choice is locked

Rows are dropped at each boundary when the target hour falls past it (a 24-hour embargo), so no
target is seen in two periods. Climatology is computed from training years only. Holdout stations
are never trained on; their test-period error checks the model on unseen places.

    .venv/bin/python -m weather_model.select      # from model/, after weather_model.data fetch
"""

import json
import pathlib
import sys
import time

import joblib
import numpy as np
import pandas as pd
from sklearn.ensemble import HistGradientBoostingRegressor
from sklearn.impute import SimpleImputer
from sklearn.linear_model import Ridge
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

from . import data, features

ROOT = pathlib.Path(__file__).resolve().parents[1]
REPORTS = ROOT / "reports"
ARTIFACTS = ROOT / "artifacts"
VAL_START = pd.Timestamp("2023-01-01", tz="UTC")
TEST_START = pd.Timestamp("2024-01-01", tz="UTC")
TRAIN_EVERY = 6  # training origins every 6 hours keeps 8 stations x 7 years to about 2 M rows
EVAL_EVERY = 3
SEED = 0
BUCKETS = [(1, 3), (4, 6), (7, 12), (13, 18), (19, 24)]


def split(df: pd.DataFrame) -> dict[str, pd.DataFrame]:
    """Time split with an embargo: a row belongs to a period only if its target does too."""
    o, tt = df["origin"], df["target_time"]
    return {
        "train": df[(o < VAL_START) & (tt < VAL_START)],
        "val": df[(o >= VAL_START) & (o < TEST_START) & (tt < TEST_START)],
        "test": df[o >= TEST_START],
    }


def baselines(df: pd.DataFrame, clim: np.ndarray) -> dict[str, np.ndarray]:
    c_target = clim[df["local_doy"].to_numpy(), df["local_hour"].to_numpy()]
    c_origin = clim[df["origin_local_doy"].to_numpy(), df["origin_local_hour"].to_numpy()]
    t0 = df["t0"].to_numpy()
    yday = df["yday"].to_numpy()
    return {
        "persistence": t0,  # the next hours equal now
        "yesterday": np.where(np.isnan(yday), t0, yday),  # same hour yesterday
        "climatology": np.where(np.isnan(c_target), t0, c_target),
        # now, shifted by the usual change between these two clock hours at this time of year
        "persistence_plus_diurnal": t0 + np.nan_to_num(c_target - c_origin),
    }


def candidates():
    """Name -> list of (params, factory). Both predict the change from now, not the temperature."""
    ridge = [
        ({"alpha": a}, lambda a=a: make_pipeline(SimpleImputer(strategy="median"), StandardScaler(), Ridge(alpha=a)))
        for a in (0.1, 10, 1000)
    ]
    gbm = [
        (
            {"learning_rate": lr, "max_leaf_nodes": leaves, "max_iter": it},
            lambda lr=lr, leaves=leaves, it=it: HistGradientBoostingRegressor(
                loss="absolute_error",
                learning_rate=lr,
                max_leaf_nodes=leaves,
                max_iter=it,
                early_stopping=False,
                random_state=SEED,
            ),
        )
        for lr in (0.05, 0.1)
        for leaves in (31, 63)
        for it in (300,)
    ]
    return {"ridge": ridge, "gbm": gbm}


def mae(y, p) -> float:
    return float(np.mean(np.abs(np.asarray(y) - np.asarray(p))))


def by_bucket(df: pd.DataFrame, pred: np.ndarray) -> dict[str, float]:
    err = np.abs(df["y"].to_numpy() - pred)
    lead = df["lead"].to_numpy()
    return {f"{a}-{b} h": float(err[(lead >= a) & (lead <= b)].mean()) for a, b in BUCKETS}


def paired_bootstrap(df: pd.DataFrame, a: np.ndarray, b: np.ndarray, reps: int = 1000) -> tuple[float, float]:
    """95% interval for MAE(a) - MAE(b), resampling whole station-days.

    Errors within a day are correlated (one bad front ruins 24 leads), so days are the unit.
    """
    diff = np.abs(df["y"].to_numpy() - a) - np.abs(df["y"].to_numpy() - b)
    day = df["station"].astype(str) + df["origin"].dt.strftime("%Y-%m-%d")
    g = pd.DataFrame({"d": diff, "day": day.to_numpy()}).groupby("day")["d"].agg(["sum", "count"])
    s, n = g["sum"].to_numpy(), g["count"].to_numpy()
    rng = np.random.default_rng(SEED)
    idx = rng.integers(0, len(g), size=(reps, len(g)))
    stats = s[idx].sum(axis=1) / n[idx].sum(axis=1)
    lo, hi = np.percentile(stats, [2.5, 97.5])
    return float(lo), float(hi)


def build():
    frames = {"train": [], "val": [], "test": [], "holdout": []}
    clims = {}
    for st, (tz, role) in data.STATIONS.items():
        hourly = data.load(st)
        clims[st] = features.climatology(hourly, tz, VAL_START)
        coarse = split(features.rows(hourly, tz, origin_every=TRAIN_EVERY))["train"]
        fine = split(features.rows(hourly, tz, origin_every=EVAL_EVERY))
        for name, part in (("train", coarse), ("val", fine["val"]), ("test", fine["test"])):
            part = part.assign(station=st)
            if role == "holdout":
                if name == "test":
                    frames["holdout"].append(part)
            else:
                frames[name].append(part)
        print(f"  {st} ({role}): {len(hourly):,} hours", flush=True)
    return {k: pd.concat(v, ignore_index=True) for k, v in frames.items()}, clims


def baseline_preds(df, clims):
    out = {}
    for st, part in df.groupby("station", sort=False):
        for k, v in baselines(part, clims[st]).items():
            out.setdefault(k, np.empty(len(df), dtype="float64"))[part.index.to_numpy()] = v
    return out


def main() -> int:
    t_start = time.time()
    print("building rows")
    sets, clims = build()
    for k, v in sets.items():
        print(f"  {k}: {len(v):,} rows")
    X = {k: v[features.FEATURES].to_numpy(dtype="float32") for k, v in sets.items()}
    dy = {k: (v["y"] - v["t0"]).to_numpy() for k, v in sets.items()}

    # 1. Choose: every baseline and every candidate setting, scored on 2023 only.
    val = sets["val"]
    val_scores = {k: mae(val["y"], p) for k, p in baseline_preds(val, clims).items()}
    best_params = {}
    for name, grid in candidates().items():
        best = None
        for params, make in grid:
            t0 = time.time()
            m = make().fit(X["train"], dy["train"])
            score = mae(val["y"], val["t0"] + m.predict(X["val"]))
            print(f"  {name} {params}: val MAE {score:.3f} F ({time.time() - t0:.0f} s)", flush=True)
            if best is None or score < best[0]:
                best = (score, params, make)
        val_scores[name] = best[0]
        best_params[name] = (best[1], best[2])
    winner = min(val_scores, key=val_scores.get)
    best_baseline = min((k for k in val_scores if k not in best_params), key=val_scores.get)
    print(f"validation winner: {winner}; best baseline: {best_baseline}")

    # 2. Lock the choice, refit candidates on train plus validation, score the test years once.
    fit_X = np.vstack([X["train"], X["val"]])
    fit_dy = np.concatenate([dy["train"], dy["val"]])
    test_preds, hold_preds = {}, {}
    test_preds.update(baseline_preds(sets["test"], clims))
    hold_preds.update(baseline_preds(sets["holdout"], clims))
    models = {}
    for name, (_params, make) in best_params.items():
        m = make().fit(fit_X, fit_dy)
        models[name] = m
        test_preds[name] = sets["test"]["t0"].to_numpy() + m.predict(X["test"])
        hold_preds[name] = sets["holdout"]["t0"].to_numpy() + m.predict(X["holdout"])

    def table(df, preds):
        return {
            k: {
                "mae": mae(df["y"], p),
                "by_lead": by_bucket(df, p),
                "by_station": {st: mae(g["y"], p[g.index.to_numpy()]) for st, g in df.groupby("station")},
            }
            for k, p in preds.items()
        }

    ci_test = paired_bootstrap(sets["test"], test_preds[winner], test_preds[best_baseline])
    ci_hold = paired_bootstrap(sets["holdout"], hold_preds[winner], hold_preds[best_baseline])
    report = {
        "question": "Station temperature 1 to 24 hours ahead, mean absolute error in degrees F",
        "periods": {
            "train": f"before {VAL_START.date()}",
            "validate": "2023",
            "test": f"{TEST_START.date()} to {data.END}",
        },
        "stations": {st: role for st, (_, role) in data.STATIONS.items()},
        "rows": {k: len(v) for k, v in sets.items()},
        "features": list(features.FEATURES),
        "validation_mae": val_scores,
        "chosen": {"model": winner, "params": best_params.get(winner, (None,))[0], "best_baseline": best_baseline},
        "test": table(sets["test"], test_preds),
        "holdout_stations": table(sets["holdout"], hold_preds),
        "winner_minus_baseline_ci95": {"test": ci_test, "holdout": ci_hold},
        "runtime_s": round(time.time() - t_start),
    }
    REPORTS.mkdir(exist_ok=True)
    (REPORTS / "selection.json").write_text(json.dumps(report, indent=2) + "\n")
    (REPORTS / "SELECTION.md").write_text(markdown(report))
    ARTIFACTS.mkdir(exist_ok=True)
    if winner in models:
        joblib.dump({"model": models[winner], "features": list(features.FEATURES)}, ARTIFACTS / f"{winner}.joblib")
    print(f"done in {report['runtime_s']} s; wrote reports/SELECTION.md")
    return 0


def markdown(r: dict) -> str:
    order = sorted(r["test"], key=lambda k: r["test"][k]["mae"])
    buckets = [f"{a}-{b} h" for a, b in BUCKETS]
    lines = [
        "# Forecast model selection report",
        "",
        "Generated by `make model-select`; do not edit by hand. The decision is recorded in",
        "[docs/decisions/0001-forecast-model.md](../../docs/decisions/0001-forecast-model.md).",
        "",
        f"Question: {r['question']}. Train {r['periods']['train']}, validate {r['periods']['validate']},",
        f"test {r['periods']['test']} (scored once, after the choice). Chosen on validation:",
        f"**{r['chosen']['model']}** {r['chosen']['params'] or ''}; best baseline **{r['chosen']['best_baseline']}**.",
        "",
        "## Test years, training stations",
        "",
        "| Method | MAE (F) | " + " | ".join(buckets) + " |",
        "| :-- | --: | " + " | ".join("--:" for _ in buckets) + " |",
    ]
    for k in order:
        t = r["test"][k]
        lines.append(f"| {k} | {t['mae']:.2f} | " + " | ".join(f"{t['by_lead'][b]:.2f}" for b in buckets) + " |")
    hs = sorted(r["holdout_stations"], key=lambda k: r["holdout_stations"][k]["mae"])
    stations = sorted(next(iter(r["holdout_stations"].values()))["by_station"])
    lines += [
        "",
        "## Test years, holdout stations (never trained on)",
        "",
        "| Method | MAE (F) | " + " | ".join(stations) + " |",
        "| :-- | --: | " + " | ".join("--:" for _ in stations) + " |",
    ]
    for k in hs:
        t = r["holdout_stations"][k]
        lines.append(f"| {k} | {t['mae']:.2f} | " + " | ".join(f"{t['by_station'][s]:.2f}" for s in stations) + " |")
    ci = r["winner_minus_baseline_ci95"]
    lines += [
        "",
        "## Is the gain real?",
        "",
        f"95% interval for MAE({r['chosen']['model']}) minus MAE({r['chosen']['best_baseline']}),",
        "from a paired bootstrap over station-days:",
        "",
        f"- Training stations, test years: {ci['test'][0]:+.3f} to {ci['test'][1]:+.3f} F",
        f"- Holdout stations, test years: {ci['holdout'][0]:+.3f} to {ci['holdout'][1]:+.3f} F",
        "",
        "## Validation (2023), used for the choice",
        "",
        "| Method | MAE (F) |",
        "| :-- | --: |",
    ]
    for k, v in sorted(r["validation_mae"].items(), key=lambda kv: kv[1]):
        lines.append(f"| {k} | {v:.3f} |")
    lines += ["", f"Rows: {r['rows']}. Runtime {r['runtime_s']} s.", ""]
    return "\n".join(lines)


if __name__ == "__main__":
    sys.exit(main())
