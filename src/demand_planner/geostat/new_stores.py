"""First order of new stores: forecast their first four weeks before they sell anything of their own.

Three methods predict daily demand from the day the store opens, with nothing learned from the store itself:
the average of similar stores of its borough, and LightGBM without and with the variables of its trade area
(Censo 2020 and DENUE). Each forecast is fixed at the start of the opening month and then replayed through the
same ordering policy as the benchmark, starting from the chain's template opening stock.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from demand_planner.bench.replay import COSTS, Replay
from demand_planner.data.catalog import CATEGORIES, REFERENCE_RATE
from demand_planner.data.simulate import REMAINING_LIFE_BUCKETS

from .fit import FEATURES, fit_lightgbm, quantiles, similar_stores
from .frames import AGE_CAP, WINDOW_DAYS, Chain, feature_frame, training_rows

FIRST_OPENING = "2025-01-01"
DAYS = 28  # the first four weeks
HORIZON = 7  # ordering looks up to a week ahead
TEMPLATE_DAYS = 3.0  # the generator's opening stock: three days of the category's reference rate
METHODS = ("similar-stores", "lightgbm-no-area", "lightgbm-area")
DRAWS = 2000
COLUMNS = ["abs_error", "error", "demand", *COSTS]  # per-store sums the intervals are built from
SEED = 20261204


def new_store_index(chain: Chain) -> np.ndarray:
    """Stores that open from 2025 with their whole first four weeks (plus the look-ahead) inside the data."""
    opened = pd.to_datetime(chain.stores["opened"])
    inside = chain.open_idx + DAYS + HORIZON <= len(chain.dates)
    return np.flatnonzero((opened >= FIRST_OPENING).to_numpy() & ~chain.mature_at_start & inside)


def cutoff_index(chain: Chain, store: int) -> int:
    """Day the forecast is made: the first of the opening month, so it never sees a day on or after the opening."""
    opening = chain.dates[chain.open_idx[store]]
    return int(chain.dates.get_indexer([opening.replace(day=1)], method="bfill")[0])


def opening_stock(chain: Chain) -> np.ndarray:
    """The template stock every new store starts with, placed in the freshest lot like the generator does."""
    products = chain.products
    reference = products["category"].map(REFERENCE_RATE).to_numpy(float)
    units = np.ceil(reference * TEMPLATE_DAYS / products["case_size"].to_numpy()) * products["case_size"].to_numpy()
    life = products["shelf_life_days"].to_numpy()
    stock = np.zeros((len(products), REMAINING_LIFE_BUCKETS), dtype=np.int32)
    stock[np.arange(len(products)), np.minimum(life, REMAINING_LIFE_BUCKETS) - 1] = units
    return stock


def replay_first_weeks(chain: Chain, store: int, quantile_grid: np.ndarray) -> pd.DataFrame:
    """Daily costs of the first DAYS days. quantile_grid is (product, DAYS + HORIZON, quantile) from the opening day."""
    products = chain.products
    first = chain.open_idx[store]
    demand = chain.demand[first : first + DAYS, store, :].astype(np.int32)
    replay = Replay(products, opening_stock(chain))
    n = len(products)
    # The opening day sells the template stock; nothing can have been ordered for it.
    days = [replay.step(np.zeros((n, HORIZON, quantile_grid.shape[-1])), np.ones(n, int), np.zeros(n, bool), demand[0])]
    for k in range(DAYS - 1):
        dow = chain.dates[first + k].day_of_week
        horizon, orderable = chain.schedule[0][dow], chain.schedule[1][dow]
        days.append(replay.step(quantile_grid[:, k + 1 : k + 1 + HORIZON], horizon, orderable, demand[k + 1]))
    return pd.concat(days, ignore_index=True)


def forecast_group(chain: Chain, cut: int, group: list[int]) -> tuple[dict, set[int]]:
    """Per method and store: mean daily demand (product, DAYS + HORIZON) and the dispersion used for its quantiles.

    The second value holds the stores whose borough had no mature store, so similar-stores used the whole chain.
    """
    known = np.flatnonzero(chain.open_idx < cut)
    features, target, row_store = training_rows(chain, max(0, cut - WINDOW_DAYS), cut, known)
    boroughs = chain.stores["alcaldia"].to_numpy()
    out: dict = {m: {} for m in METHODS}
    fallback: set[int] = set()
    phi, models = {}, {}
    for method, columns in FEATURES.items():
        models[method], phi[method] = fit_lightgbm(features, target, columns)
    n_products = len(chain.products)
    for store in group:
        day = chain.open_idx[store] + np.arange(DAYS + HORIZON)
        grid = (
            np.tile(day, n_products),
            np.full(len(day) * n_products, store),
            np.repeat(np.arange(n_products), len(day)),
        )
        rows = feature_frame(chain, *grid)
        for method, columns in FEATURES.items():
            out[method][store] = (models[method].predict(rows[columns]).reshape(n_products, -1), phi[method])
        peers = similar_stores(features, target, boroughs[row_store] == boroughs[store], AGE_CAP)
        out["similar-stores"][store] = (peers.mean(rows["product"], rows["dow"]).reshape(n_products, -1), peers.phi)
        if not peers.same_borough:
            fallback.add(store)
    return out, fallback


def interval(values: np.ndarray) -> list[float]:
    return [round(float(v), 4) for v in np.quantile(values, [0.025, 0.975])]


def summarize(sums: np.ndarray, draws: np.ndarray) -> tuple[dict[str, dict], dict[str, np.ndarray]]:
    """Metrics of one method from its per-store sums (store, COLUMNS): value and a 95% interval over whole stores."""

    def metrics(totals: np.ndarray) -> dict[str, np.ndarray]:
        abs_error, error, demand, lost, waste, holding = totals.T
        return {
            "wape": abs_error / demand,
            "bias": error / demand,
            "lost_mxn": lost,
            "waste_mxn": waste,
            "holding_mxn": holding,
            "total_mxn": lost + waste + holding,
        }

    point, resampled = metrics(sums.sum(axis=0, keepdims=True)), metrics(sums[draws].sum(axis=1))
    return {k: {"value": round(float(point[k][0]), 4), "ci95": interval(resampled[k])} for k in point}, resampled


def run(chain: Chain) -> dict:
    stores = new_store_index(chain)
    cuts = {s: cutoff_index(chain, s) for s in stores}
    sums = {m: np.zeros((len(stores), len(COLUMNS))) for m in METHODS}
    fallback, by_store = [], []
    for cut in sorted(set(cuts.values())):
        group = [s for s in stores if cuts[s] == cut]
        forecasts, fell_back = forecast_group(chain, cut, group)
        for s in group:
            i = int(np.flatnonzero(stores == s)[0])
            first = chain.open_idx[s]
            true = chain.demand[first : first + DAYS, s, :].T
            if s in fell_back:
                fallback.append(chain.stores["store_id"][s])
            for m in METHODS:
                mean, phi = forecasts[m][s]
                costs = replay_first_weeks(chain, s, quantiles(mean, phi))[COSTS].sum()
                err = mean[:, :DAYS] - true
                sums[m][i] = [np.abs(err).sum(), err.sum(), true.sum(), *costs.to_numpy()]
    draws = np.random.default_rng(SEED).integers(len(stores), size=(DRAWS, len(stores)))
    summary, resampled = {}, {}
    for m in METHODS:
        summary[m], resampled[m] = summarize(sums[m], draws)
    point = {m: {k: v["value"] for k, v in summary[m].items()} for m in METHODS}
    differences = {}
    for a, b in (
        ("lightgbm-area", "lightgbm-no-area"),
        ("lightgbm-area", "similar-stores"),
        ("lightgbm-no-area", "similar-stores"),
    ):
        differences[f"{a} minus {b}"] = {
            k: {"value": round(point[a][k] - point[b][k], 4), "ci95": interval(resampled[a][k] - resampled[b][k])}
            for k in point[a]
        }
    for i, s in enumerate(stores):
        row = chain.stores.iloc[s]
        by_store.append(
            {
                "store_id": row["store_id"],
                "alcaldia": row["alcaldia"],
                "opened": row["opened"],
                **{m: dict(zip(COLUMNS, map(lambda v: round(float(v), 2), sums[m][i]), strict=True)) for m in METHODS},
            }
        )
    return {
        "schema_version": 1,
        "first_days": DAYS,
        "stores": len(stores),
        "opened_from": FIRST_OPENING,
        "opened_to": str(chain.stores["opened"].iloc[stores].max()),
        "categories": CATEGORIES,
        "methods": summary,
        "differences": differences,
        "verdict": verdict(differences["lightgbm-area minus lightgbm-no-area"]),
        "similar_stores_fell_back_to_chain": sorted(fallback),
        "by_store": by_store,
    }


def verdict(difference: dict) -> dict:
    """Do the area variables lower error and cost? Judged by the interval of the paired difference."""
    out = {}
    for metric in ("wape", "lost_mxn", "waste_mxn", "total_mxn"):
        low, high = difference[metric]["ci95"]
        out[metric] = "helps" if high < 0 else "hurts" if low > 0 else "no clear difference"
    return out
