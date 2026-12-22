"""What-ifs on the costs that remain with perfect demand: shelf space, delivery days and shelf capacity.

The order engine's defaults do not change: each what-if edits the inputs of the same replay the leaderboard uses
(`products["shelf_capacity_units"]`, the delivery days of a supplier) and scores the same stored forecasts.
"""

import json
from pathlib import Path

import numpy as np
import pandas as pd

from .evaluate import cluster_interval, read_predictions
from .models import H
from .panel import KEY, QUANTILES, WINDOW, delivery_schedule, load_public, read_cohort
from .replay import COSTS, Replay, opening_stock

CAPACITY_FACTOR = 1.5
ORACLE = "perfect-demand"
SCENARIOS = ("baseline", "reallocate-shelf", "extra-delivery-day", "capacity-x1.5")


def added_day(days: tuple[int, ...]) -> int:
    """The weekday that splits the longest gap between deliveries in half; the earlier gap wins a tie.

    A rule fixed from the schedule alone, so no weekday is picked by looking at which one scores best.
    """
    ordered = sorted(days)
    gaps = [((ordered[(i + 1) % len(ordered)] - day - 1) % 7 + 1, day) for i, day in enumerate(ordered)]
    longest, start = max(gaps, key=lambda gap: (gap[0], -gap[1]))
    return (start + longest // 2) % 7


def extra_delivery_days(delivery_days: dict[str, tuple[int, ...]]) -> dict[str, tuple[int, ...]]:
    return {
        supplier: tuple(sorted({*days, added_day(days)})) if len(days) < 7 else days
        for supplier, days in delivery_days.items()
    }


def reallocate_capacity(products: pd.DataFrame, stores: np.ndarray, weight: np.ndarray) -> np.ndarray:
    """Shelf units of each series after dividing its store's total in proportion to `weight`, in whole cases.

    Every series keeps at least one case, and a store's new total never exceeds its old one.
    """
    capacity = products["shelf_capacity_units"].to_numpy()
    case = products["case_size"].to_numpy()
    result = np.zeros(len(products), dtype=capacity.dtype)
    for store in np.unique(stores):
        rows = np.flatnonzero(stores == store)
        total, w, c = capacity[rows].sum(), weight[rows], case[rows]
        cases = np.maximum(1, np.floor(total * w / w.sum() / c)).astype(int)
        while (cases * c).sum() > total and (cases > 1).any():
            cases[np.argmax(np.where(cases > 1, cases * c / w, -np.inf))] -= 1
        while True:
            room = total - (cases * c).sum()
            fits = np.flatnonzero(c <= room)
            if not len(fits):
                break
            cases[fits[np.argmax(w[fits] / (cases[fits] * c[fits]))]] += 1
        result[rows] = cases * c
    return result


def scenario_inputs(products: pd.DataFrame, history: np.ndarray, delivery_days: dict[str, tuple[int, ...]]) -> dict:
    """Per what-if: the product table and the delivery schedule it replays with."""
    margin = (products["unit_price"] - products["unit_cost"]).to_numpy()
    demand = np.nanmean(history, axis=1)
    stores = products["store_id"].to_numpy()
    reallocated = products.assign(
        shelf_capacity_units=reallocate_capacity(products, stores, np.maximum(margin * demand, 1e-6))
    )
    bigger = products.assign(shelf_capacity_units=np.ceil(products["shelf_capacity_units"] * CAPACITY_FACTOR))
    more_days = extra_delivery_days(delivery_days)
    supplier = products["supplier_id"]
    return {
        "baseline": (products, delivery_schedule(supplier, delivery_days)),
        "reallocate-shelf": (reallocated, delivery_schedule(supplier, delivery_days)),
        "extra-delivery-day": (products, delivery_schedule(supplier, more_days)),
        "capacity-x1.5": (bigger, delivery_schedule(supplier, delivery_days)),
    }


def verdict(low: float, high: float) -> str:
    if low > 0:
        return "helps"
    if high < 0:
        return "hurts"
    return "not separable from no change"


def whatif(
    public: Path, truth: Path, forecasts: Path, output: Path, leaderboard: Path, forecaster: str = "lightgbm"
) -> dict:
    """Replay each what-if for perfect demand and for `forecaster`, whose stored forecasts are in `forecasts`."""
    forecasters = (ORACLE, forecaster)
    session = json.loads((forecasts / "session.json").read_text())
    board = json.loads(leaderboard.read_text())
    cutoffs = pd.DatetimeIndex(session["cutoffs"])
    if [str(cutoffs[0].date()), str(cutoffs[-1].date()), len(cutoffs)] != [
        board["first_cutoff"],
        board["last_cutoff"],
        board["weekly_cutoffs"],
    ]:
        raise ValueError("the forecasts do not cover the leaderboard's cutoffs")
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
    products = panel.series.iloc[ids].reset_index(drop=True)
    first = panel.dates.get_loc(cutoffs[0])
    suppliers = pd.read_csv(public / "suppliers.csv").set_index("supplier_id")["delivery_days"]
    delivery_days = {s: tuple(map(int, text.split())) for s, text in suppliers.items()}
    inputs = scenario_inputs(products, panel.observed(first, ids), delivery_days)
    replays = {(f, s): Replay(inputs[s][0], stocks) for f in forecasters for s in inputs}
    costs = {key: np.zeros((len(stores), len(COSTS))) for key in replays}
    for j, cutoff in enumerate(dates):
        dow = cutoff.day_of_week
        h = panel.horizons[dow, ids]
        for name in forecasters:
            if name == ORACLE:
                perfect = demands[j : j + H].T[..., None].astype(np.float32)
                preds = np.broadcast_to(perfect, (len(ids), H, len(QUANTILES)))
            else:
                preds = read_predictions(forecasts / name / f"{cutoff.date()}.parquet", keys, h, cutoff)
            for scenario, (_, schedule) in inputs.items():
                # The stored forecasts stop at the baseline horizon, so a what-if may only shorten it.
                shorter = schedule[dow, :, 0]
                if (shorter > h).any():
                    raise ValueError(f"the {scenario} schedule needs forecast days that were not stored")
                outcome = replays[name, scenario].step(preds, shorter, schedule[dow, :, 1].astype(bool), demands[j])
                costs[name, scenario] += outcome[COSTS].groupby(clusters, sort=True).sum().to_numpy()
    for name in forecasters:
        expected = board["perfect_demand"] if name == ORACLE else board["costs"][name]
        got = costs[name, "baseline"].sum()
        if not np.isclose(got, expected["total_mxn"], rtol=1e-9):
            raise ValueError(
                f"the {name} baseline costs {got:,.2f}, not the leaderboard's {expected['total_mxn']:,.2f}"
            )
    remaining = costs[ORACLE, "baseline"][:, 0].sum()
    results = {}
    for name in forecasters:
        base = costs[name, "baseline"]
        rows = {}
        for scenario in inputs:
            current = costs[name, scenario]
            totals = dict(zip(COSTS, current.sum(axis=0).tolist(), strict=True))
            saving, lost_saving = base.sum(axis=1) - current.sum(axis=1), base[:, 0] - current[:, 0]
            row = {
                **totals,
                "total_mxn": float(current.sum()),
                "total_ci95": cluster_interval(current.sum(axis=1), draws),
            }
            if scenario != "baseline":
                low, high = cluster_interval(saving, draws)
                row |= {
                    "saving_mxn": float(saving.sum()),
                    "saving_ci95": [low, high],
                    "stores_cheaper": int((saving > 0).sum()),
                    "stores": len(stores),
                    "lost_saving_mxn": float(lost_saving.sum()),
                    "lost_saving_ci95": cluster_interval(lost_saving, draws),
                    "share_of_remaining_lost_margin": float(lost_saving.sum() / remaining),
                    "verdict": verdict(low, high),
                }
            rows[scenario] = row
        results[name] = rows
    capacity = {s: int(inputs[s][0]["shelf_capacity_units"].sum()) for s in inputs}
    record = {
        "schema_version": 1,
        "first_cutoff": board["first_cutoff"],
        "last_cutoff": board["last_cutoff"],
        "replay_days": len(dates),
        "cohort_series": len(ids),
        "cohort_stores": len(stores),
        "remaining_lost_margin_mxn": float(remaining),
        "allocation_history_days": WINDOW,
        "scenarios": list(SCENARIOS),
        "added_delivery_days": {
            s: sorted(set(more) - set(delivery_days[s]))
            for s, more in extra_delivery_days(delivery_days).items()
            if set(more) != set(delivery_days[s])
        },
        "capacity_units": capacity,
        "results": results,
    }
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(record, indent=2, sort_keys=True, allow_nan=False) + "\n")
    return record
