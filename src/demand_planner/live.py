"""The chain keeps living: advance the fictitious chain one day at a time and grade each day's forecast on it.

make live replays every live day since the history ended, so a nightly run needs no state beyond the seed.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import numpy as np
import pandas as pd

from demand_planner.bench.models import GLOBAL_WINDOW
from demand_planner.bench.panel import QUANTILES
from demand_planner.data.catalog import build_catalog
from demand_planner.data.generate import ROOT, load_stores
from demand_planner.data.simulate import Chain, Config, advance_day, simulate_chain
from demand_planner.forecaster import LIGHTGBM, ChainForecaster

OUTPUT = ROOT / "results" / "live.json"
WINDOW = GLOBAL_WINDOW  # the forecaster trains on a year of history
RECENT = 21  # a series is forecast only if it sold on each of its last RECENT days
LOW, MEDIAN, HIGH = (QUANTILES.index(q) for q in (0.10, 0.50, 0.90))


def score(preds: np.ndarray, sold: np.ndarray, true_demand: np.ndarray) -> dict[str, float]:
    """One day's forecast of every series against what the store sold and what customers wanted.

    Sales are censored by stockouts, so the error against true demand is the one that shows whether the model
    learned the chain or only the manager's shelves.
    """
    median = preds[:, MEDIAN]
    inside = (sold >= preds[:, LOW]) & (sold <= preds[:, HIGH])
    return {
        "series": int(len(sold)),
        "units_sold": int(sold.sum()),
        "units_demanded": int(true_demand.sum()),
        "wape_sales": float(np.abs(median - sold).sum() / sold.sum()),
        "wape_demand": float(np.abs(median - true_demand).sum() / true_demand.sum()),
        "bias_demand": float((median - true_demand).sum() / true_demand.sum()),
        "coverage_80": float(inside.mean()),
    }


def history_window(chain: Chain, daily: pd.DataFrame) -> np.ndarray:
    """Units sold per series over the history's last WINDOW days, NaN where the store was closed."""
    n_s, n_p = len(chain.stores), len(chain.catalog)
    days = pd.date_range(end=chain.last, periods=WINDOW)
    recent = daily[daily["date"].isin(days)]
    s = pd.Index(chain.stores["store_id"]).get_indexer(recent["store_id"])
    p = pd.Index(chain.catalog["product_id"]).get_indexer(recent["product_id"])
    window = np.full((WINDOW, n_s, n_p), np.nan)
    window[days.get_indexer(recent["date"]), s, p] = recent["units_sold"].to_numpy()
    return window.reshape(WINDOW, -1)


def run(chain: Chain, daily: pd.DataFrame, through: pd.Timestamp, orders: pd.DataFrame | None = None) -> list[dict]:
    """Advance the chain to `through`; each day is forecast from the days before it, then scored."""
    window = history_window(chain, daily)
    forecaster = ChainForecaster()
    scores = []
    while chain.last < through:
        values = window.T
        eligible = np.isfinite(values[:, -RECENT:]).all(axis=1)
        preds = forecaster(values[eligible], chain.last)[:, 0]
        day, truth = advance_day(chain, orders)
        sold = day["units_sold"].to_numpy(float)
        scores.append(
            {
                "date": str(chain.last.date()),
                **score(preds, sold[eligible], truth["true_demand"].to_numpy(float)[eligible]),
            }
        )
        window = np.vstack([window[1:], sold])
    return scores


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--through", default=str(pd.Timestamp.now("UTC").date()), help="last day to simulate")
    parser.add_argument("--orders", type=Path, help="CSV of manager orders: store_id, product_id, date, units")
    parser.add_argument("--output", type=Path, default=OUTPUT)
    args = parser.parse_args(argv)
    cfg = Config()
    catalog = build_catalog(cfg.seed)
    tables, chain = simulate_chain(load_stores(), catalog, cfg)
    orders = pd.read_csv(args.orders) if args.orders else None
    days = run(chain, tables["daily"], pd.Timestamp(args.through), orders)
    record = {"seed": cfg.seed, "history_end": cfg.end, "forecaster": LIGHTGBM, "days": days}
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(record, indent=2) + "\n")
    print(f"{len(days)} live days after {cfg.end}" + (f"; last {days[-1]}" if days else ""))


if __name__ == "__main__":
    main()
