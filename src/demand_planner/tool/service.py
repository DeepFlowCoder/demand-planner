"""The service level that leaves each product the most profit: python -m demand_planner.tool.service.

Every candidate level is replayed day by day on every store with the order policy the tool uses (LightGBM
forecast, whole cases, shelf and expiry caps, FEFO stock). Profit is sales margin minus waste at cost and holding,
so the best level is the one with the lowest lost margin + waste + holding, the cost the benchmark scores. Products
share nothing in the replay, so one run per level covers all of them. Levels are chosen on the 13 weeks before the
tool's replay window and then scored on that window, which they never saw.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import numpy as np
import pandas as pd

from demand_planner.bench.models import GLOBAL_WINDOW
from demand_planner.bench.panel import MIN_HISTORY
from demand_planner.bench.replay import COSTS, Replay
from demand_planner.data.simulate import REMAINING_LIFE_BUCKETS
from demand_planner.forecaster import CHAIN, ChainForecaster
from demand_planner.geostat.frames import Chain, load_chain
from demand_planner.orders import CANDIDATE_LEVELS, SERVICE_LEVEL, category_levels

from .engine import schedule
from .export import WEEKS, replay_days

WARMUP = 14  # replay days whose cost is not counted, so the empty starting shelf does not decide a level


def segments(chain: Chain) -> dict[str, range]:
    first = replay_days(chain)[0]
    fit = range(first - WEEKS * 7, first)
    return {"warmup": range(fit[0] - WARMUP, fit[0]), "fit": fit, "holdout": range(first, first + WEEKS * 7)}


def costs_by_level(chain: Chain, suppliers: pd.DataFrame) -> dict[str, np.ndarray]:
    """Cost in MXN per (level, product) summed over stores, for the fit and the hold-out segment.

    Only stores with `MIN_HISTORY` days of sales before the first replayed day take part, so every day of every
    segment forecasts all of them.
    """
    spans = segments(chain)
    start = spans["warmup"][0]
    stores = np.flatnonzero(chain.open_idx <= start - MIN_HISTORY + 1)
    n_products = len(chain.products)
    series = chain.products.iloc[np.tile(np.arange(n_products), len(stores))].reset_index(drop=True)
    opening = np.zeros((len(series), REMAINING_LIFE_BUCKETS), dtype=np.int32)
    replays = [Replay(series, opening, np.full(len(series), level, dtype=float)) for level in CANDIDATE_LEVELS]
    out = {name: np.zeros((len(CANDIDATE_LEVELS), n_products)) for name in ("fit", "holdout")}
    forecaster = ChainForecaster()
    for name, days in spans.items():
        for i in days:
            window = chain.sold[max(0, i + 1 - GLOBAL_WINDOW) : i + 1][:, stores, :]
            values = window.transpose(1, 2, 0).reshape(-1, window.shape[0])
            flags = chain.stockout[max(0, i + 1 - GLOBAL_WINDOW) : i + 1][:, stores, :].transpose(1, 2, 0)
            preds = forecaster(values, chain.dates[i], flags.reshape(len(values), -1)).reshape(
                len(stores), n_products, 7, -1
            )
            horizon, orderable = schedule(chain.products, suppliers, chain.dates[i].day_of_week)
            preds = preds.reshape(len(series), 7, -1)
            h, ok = np.tile(horizon, len(stores)), np.tile(orderable, len(stores))
            demand = chain.demand[i + 1, stores, :].reshape(-1).astype(np.int32)
            for k, replay in enumerate(replays):
                day = replay.step(preds, h, ok, demand)[COSTS].sum(axis=1).to_numpy()
                if name != "warmup":
                    out[name][k] += day.reshape(len(stores), n_products).sum(axis=0)
    out["stores"] = stores
    return out


def choose(fit: np.ndarray) -> np.ndarray:
    """Index of the cheapest level of each product; a tie keeps the lower level, which stocks less."""
    return np.argmin(fit, axis=0)


def record(chain: Chain, suppliers: pd.DataFrame) -> dict:
    result = costs_by_level(chain, suppliers)
    fit, holdout = result["fit"], result["holdout"]
    pick = choose(fit)
    columns = np.arange(fit.shape[1])
    default = np.array([CANDIDATE_LEVELS.index(level) for level in category_levels(chain.products["category"])])
    spans = segments(chain)
    products = {}
    for p, row in enumerate(chain.products.itertuples()):
        products[row.product_id] = {
            "name": row.name,
            "category": row.category,
            "level": CANDIDATE_LEVELS[pick[p]],
            "category_level": CANDIDATE_LEVELS[default[p]],
            "fit_cost_mxn": {str(level): round(float(fit[k, p]), 2) for k, level in enumerate(CANDIDATE_LEVELS)},
            "holdout_cost_mxn": {
                str(level): round(float(holdout[k, p]), 2) for k, level in enumerate(CANDIDATE_LEVELS)
            },
        }  # fmt: skip
    own, base = holdout[pick, columns], holdout[default, columns]
    return {
        "schema_version": 1,
        "fictitious": True,
        "forecaster": CHAIN,
        "candidates": list(CANDIDATE_LEVELS),
        "stores_in_fit": len(result["stores"]),
        "fit_days": [chain.dates[spans["fit"][0]].date().isoformat(), chain.dates[spans["fit"][-1]].date().isoformat()],
        "holdout_days": [
            chain.dates[spans["holdout"][0]].date().isoformat(),
            chain.dates[spans["holdout"][-1]].date().isoformat(),
        ],
        "holdout_total_mxn": {
            "own_levels": round(float(own.sum()), 2),
            "category_levels": round(float(base.sum()), 2),
            "products_better": int((own < base).sum()),
            "products_worse": int((own > base).sum()),
            "products_changed": int((pick != default).sum()),
        },
        "levels_by_category": {
            c: {
                str(level): int(((pick == k) & (chain.products["category"] == c).to_numpy()).sum())
                for k, level in enumerate(CANDIDATE_LEVELS)
            }
            for c in SERVICE_LEVEL
        },  # fmt: skip
        "products": products,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--public", type=Path, default=Path("data/generated"))
    parser.add_argument("--truth", type=Path, default=Path("data/truth"))
    parser.add_argument("--output", type=Path, default=Path("results/service_levels.json"))
    args = parser.parse_args()
    chain = load_chain(args.public, args.truth)
    result = record(chain, pd.read_csv(args.public / "suppliers.csv"))
    args.output.write_text(json.dumps(result, indent=2, sort_keys=True, allow_nan=False) + "\n")
    print(f"wrote {args.output}: {json.dumps(result['holdout_total_mxn'])}")


if __name__ == "__main__":
    main()
