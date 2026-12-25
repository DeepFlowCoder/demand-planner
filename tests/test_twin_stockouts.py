"""Intent (DEP-25, decision 008): bread stockouts in the tool's world must not climb week after week.

The tool's world is a twin of the chain: the same customers every day, every store ordering what the engine
suggests. A forecaster that learns the shelf's limit as if it were demand under-orders, stocks out more, and learns
a lower limit the next week. This replica runs 26 weeks of bread, the product the climb was measured on, from a
history that ends on 2026-05-31 (a chain whose stores opened by 2026-01-01).
"""

import copy

import numpy as np
import pandas as pd

from demand_planner import live
from demand_planner.data.catalog import build_catalog
from demand_planner.data.simulate import Config, advance_day, simulate_chain
from demand_planner.forecaster import ChainForecaster

STORES, WEEKS = 50, 26
WARMUP = 2  # the first weeks move the chain from the manager's rule to the engine's


def weekly_stockout_share(areas, estimator) -> np.ndarray:
    cfg = Config(start="2025-03-01", end="2026-05-31")
    stores = areas[pd.to_datetime(areas["opened"]) <= pd.Timestamp("2026-01-01")].iloc[:STORES]
    catalog = build_catalog(cfg.seed)
    catalog = catalog[catalog["supplier_id"] == "PAN"].reset_index(drop=True)
    tables, chain = simulate_chain(stores, catalog, cfg)
    daily = tables["daily"]
    engine = live.Engine(
        chain,
        live.history_window(chain, daily),
        live.history_window(chain, daily, "stockout", 0).astype(bool),
    )
    engine.forecaster = ChainForecaster(estimator)
    world = copy.deepcopy(chain)
    share = [advance_day(world, policy=engine)[0]["stockout"].mean() for _ in range(WEEKS * 7)]
    return np.array(share).reshape(WEEKS, 7).mean(axis=1)


def test_the_tool_worlds_bread_stockouts_do_not_rise_week_after_week(areas):
    share = weekly_stockout_share(areas[0], ChainForecaster().estimator)
    trend = np.polyfit(np.arange(WEEKS - WARMUP), share[WARMUP:], 1)[0]
    assert trend < 0.0015, f"bread stockouts rise {trend:.2%} a week: {np.round(share, 3)}"
    assert share[-4:].mean() < 0.26
