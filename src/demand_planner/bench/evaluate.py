"""Demand is revealed here, after daily forecasts exist as sealed artifacts."""

import itertools
import json
from pathlib import Path

import numpy as np
import pandas as pd

from .forecast import BIGQUERY
from .models import CORE, FOUNDATION, H
from .panel import KEY, QCOLS, QUANTILES, SAMPLE, load_public, read_cohort
from .replay import COSTS, Replay, opening_stock


def cluster_interval(store_sums: np.ndarray, draws: np.ndarray, counts: np.ndarray | None = None) -> list[float] | None:
    resamples = store_sums[draws].sum(axis=1)
    if counts is not None:
        denominator = counts[draws].sum(axis=1)
        resamples = resamples[denominator > 0] / denominator[denominator > 0]
    return np.quantile(resamples, [0.025, 0.975]).tolist() if len(resamples) else None


def metrics(
    actual: np.ndarray,
    predictions: np.ndarray,
    use: np.ndarray,
    history: np.ndarray,
    clusters: np.ndarray,
    draws: np.ndarray,
) -> dict:
    error = predictions[:, :, 1] - actual
    scale = np.nanmean(np.abs(history[:, 7:] - history[:, :-7]), axis=1)
    usable = use & (scale[:, None] > 0)
    denominator = np.where(scale > 0, scale, 1)[:, None]
    d = actual[..., None] - predictions
    loss = np.maximum(QUANTILES * d, (np.array(QUANTILES) - 1) * d).mean(axis=-1) / denominator
    sums = np.bincount(clusters, weights=np.where(usable, loss, 0).sum(axis=1), minlength=draws.shape[1])
    counts = np.bincount(clusters, weights=usable.sum(axis=1), minlength=draws.shape[1])
    coverage = (actual >= predictions[:, :, 0]) & (actual <= predictions[:, :, 3])
    return {
        "targets": int(use.sum()),
        "scaled_targets": int(usable.sum()),
        "mase": float((np.abs(error) / denominator)[usable].mean()) if usable.any() else None,
        "scaled_pinball": float(loss[usable].mean()) if usable.any() else None,
        "scaled_pinball_ci95": cluster_interval(sums, draws, counts),
        "bias_units": float(error[use].mean()),
        "coverage_p10_p90": float(coverage[use].mean()),
    }


def read_predictions(path: Path, keys: pd.MultiIndex, h: np.ndarray, cutoff: pd.Timestamp) -> np.ndarray:
    frame = pd.read_parquet(path)
    if not (frame["date"] == cutoff + pd.to_timedelta(frame["horizon"], unit="D")).all():
        raise ValueError(f"invalid forecast dates: {path}")
    indexed = frame.set_index([*KEY, "horizon"])[QCOLS]
    row, day = np.where(np.arange(H)[None, :] < h[:, None])
    demand_keys = pd.MultiIndex.from_arrays([*(keys.get_level_values(k)[row] for k in KEY), day + 1])
    values = indexed.reindex(demand_keys).to_numpy()
    if not np.isfinite(values).all() or (values < 0).any() or (np.diff(values, axis=1) < 0).any():
        raise ValueError(f"incomplete or invalid forecast for common cohort: {path}")
    result = np.zeros((len(keys), H, len(QUANTILES)), dtype=values.dtype)
    result[row, day] = values
    return result


def paired_differences(store_costs: pd.DataFrame, draws: np.ndarray) -> list[dict]:
    """For every pair, the cheaper contender's saving over the other with a paired store-bootstrap interval.

    Both totals of a draw come from the same resampled stores, so store-level noise shared by the two contenders
    cancels in the difference and a pair can be separated while their marginal intervals overlap. `cheaper` is the
    contender with the lower total, so `saving_mxn` is positive; the pair is `separated` when the interval of the
    difference excludes zero.
    """
    totals = store_costs.sum()
    pairs = []
    for cheaper, other in itertools.combinations(sorted(totals.index, key=lambda name: (totals[name], name)), 2):
        saving = (store_costs[other] - store_costs[cheaper]).to_numpy()
        low, high = cluster_interval(saving, draws)
        pairs.append(
            {
                "cheaper": cheaper,
                "other": other,
                "saving_mxn": float(saving.sum()),
                "saving_ci95": [low, high],
                "stores_cheaper": int((saving > 0).sum()),
                "stores": len(saving),
                "separated": bool(low > 0),
            }
        )
    return pairs


def select_winner(pairs: list[dict], complete: bool) -> dict:
    """The cheapest contender wins only when every paired interval against it excludes zero."""
    if not complete:
        return {"winner": None, "reason": "Not all eligible contenders were scored on the full comparison cohort."}
    first = pairs[0]["cheaper"]
    unseparated = [p["other"] for p in pairs if p["cheaper"] == first and not p["separated"]]
    if unseparated:
        return {
            "winner": None,
            "reason": f"The paired 95% interval of the cost difference spans zero between {first} and "
            f"{', '.join(unseparated)}.",
        }
    return {
        "winner": first,
        "reason": "Its paired 95% interval of the cost difference excludes zero against every other contender.",
    }


def carried_rows(contenders: dict, carry: Path | None, cost_rows: dict, window: dict) -> tuple[dict, dict]:
    """BigQuery contenders, which need the owner's Google sign-in, keep their row from an earlier committed run.

    Their per-store costs were never saved, so they get no paired difference and never decide the winner. The
    earlier run must cover the same cutoffs and cohort, or its total would not be comparable.
    """
    if carry is None:
        return contenders, {}
    earlier = json.loads(carry.read_text())
    differs = [key for key, value in window.items() if earlier.get(key) != value]
    if differs:
        raise ValueError(f"the carried leaderboard does not match this run in {', '.join(differs)}")
    statuses, rows = dict(contenders), {}
    for name, status in contenders.items():
        if (
            name not in BIGQUERY
            or name in cost_rows
            or not isinstance(status, str)
            or name not in earlier["contenders"]
        ):
            continue
        if name in earlier["costs"]:
            rows[name] = {**earlier["costs"][name], "rerun": False}
            statuses[name] = (
                f"Not rerun: total kept from the run of {earlier['last_cutoff']}; it needs a Google sign-in."
            )
        else:
            statuses[name] = earlier["contenders"][name]
    return statuses, rows


def evaluate(public: Path, truth: Path, forecasts: Path, output: Path, carry: Path | None = None) -> dict:
    session = json.loads((forecasts / "session.json").read_text())
    cutoffs = pd.DatetimeIndex(session["cutoffs"])
    dates = pd.date_range(cutoffs[0], cutoffs[-1])
    targets = pd.date_range(dates[0] + pd.Timedelta(days=1), dates[-1] + pd.Timedelta(days=H))
    panel = load_public(public, str(cutoffs[-1].date()))
    keys, ids = read_cohort(forecasts, panel, session["cohort_size"])
    realized = pd.read_parquet(
        truth / "demand.parquet",
        columns=[*KEY, "date", "true_demand"],
        filters=[[("date", ">=", targets[0]), ("date", "<=", targets[-1])]],
    )
    actual = realized.pivot(index="date", columns=KEY, values="true_demand").reindex(index=targets, columns=keys)
    if actual.isna().any().any():
        raise ValueError("realized demand is incomplete on the comparison cohort")
    demands = actual.to_numpy(np.int32)
    stocks = opening_stock(public, panel, ids, dates[0])
    clusters, stores = pd.factorize(keys.get_level_values("store_id"), sort=True)
    draws = np.random.default_rng(20261204).integers(len(stores), size=(2000, len(stores)))
    products = panel.series.iloc[ids]
    by_model, cost_rows, store_totals, scored_cuts = {}, {}, {}, []
    active = {**session["contenders"], "perfect-demand": {}}
    for name, status in active.items():
        if not isinstance(status, dict):
            continue
        is_oracle = name == "perfect-demand"
        replay = Replay(products, stocks)
        daily = []
        for j, cutoff in enumerate(dates):
            dow = cutoff.day_of_week
            h = panel.horizons[dow, ids]
            orderable = panel.orderable[dow, ids]
            if is_oracle:
                perfect = demands[j : j + H].T[..., None].astype(np.float32)
                preds = np.broadcast_to(perfect, (len(ids), H, len(QUANTILES)))
            else:
                preds = read_predictions(forecasts / name / f"{cutoff.date()}.parquet", keys, h, cutoff)
                if cutoff in cutoffs:
                    ix = panel.dates.get_loc(cutoff)
                    use = np.arange(H)[None, :] < h[:, None]
                    score = metrics(demands[j : j + H].T, preds, use, panel.observed(ix, ids), clusters, draws)
                    scored_cuts.append({"model": name, "cutoff": str(cutoff.date()), **score})
            outcome = replay.step(preds, h, orderable, demands[j])
            by_store = outcome.groupby(clusters, sort=True).sum()
            daily.append(by_store.assign(date=str(targets[j].date()), store_id=stores))
        daily = pd.concat(daily, ignore_index=True)
        by_model[name] = daily
        store_costs = daily.groupby("store_id")[COSTS].sum().reindex(stores)
        totals = store_costs.sum().to_dict()
        store_totals[name] = store_costs.sum(axis=1)
        cost_rows[name] = {
            **totals,
            "total_mxn": sum(totals.values()),
            "total_ci95": cluster_interval(store_costs.sum(axis=1).to_numpy(), draws),
        }
    oracle = cost_rows.pop("perfect-demand")
    store_totals.pop("perfect-demand")
    oracle["lower_cost_contenders"] = sorted(
        name for name, row in cost_rows.items() if row["total_mxn"] < oracle["total_mxn"]
    )
    published_cuts = pd.DatetimeIndex(
        pd.read_csv(public / "cuts.csv", usecols=["cutoff"])["cutoff"].drop_duplicates()
    ).sort_values()
    full = len(ids) == SAMPLE and cutoffs.equals(published_cuts) and session["lightgbm_trains_on_full_panel"]
    pairs = paired_differences(pd.DataFrame(store_totals), draws) if len(store_totals) > 1 else []
    contenders, carried = carried_rows(
        session["contenders"],
        carry,
        cost_rows,
        {
            "first_cutoff": str(cutoffs[0].date()),
            "last_cutoff": str(cutoffs[-1].date()),
            "cohort_series": len(ids),
            "cohort_stores": len(stores),
        },
    )
    ranking = {
        "schema_version": 1,
        "first_cutoff": str(cutoffs[0].date()),
        "last_cutoff": str(cutoffs[-1].date()),
        "weekly_cutoffs": len(cutoffs),
        "replay_days": len(dates),
        "cohort_series": len(ids),
        "cohort_stores": len(stores),
        "full_comparison_window": full,
        "contenders": contenders,
        "costs": {**cost_rows, **carried},
        "pairs": pairs,
        "perfect_demand": oracle,
        "decision": select_winner(pairs, full and all(name in cost_rows for name in (*CORE, *FOUNDATION))),
        "by_cut": scored_cuts,
    }
    if not cost_rows:
        raise ValueError("no contenders supplied results")
    output.mkdir(parents=True, exist_ok=True)
    pd.concat([frame.assign(model=name) for name, frame in by_model.items()]).to_parquet(
        output / "replay_by_store.parquet", index=False
    )
    (output / "leaderboard.json").write_text(json.dumps(ranking, indent=2, sort_keys=True, allow_nan=False) + "\n")
    return ranking
