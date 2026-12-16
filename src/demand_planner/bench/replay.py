"""Continuous inventory replay with FEFO stock; the perfect-demand reference uses this same replay."""

from pathlib import Path

import numpy as np
import pandas as pd

from demand_planner.data.simulate import REMAINING_LIFE_BUCKETS
from demand_planner.orders import (
    DISPLAY_MIN,
    HOLDING_RATE_PER_DAY,
    category_levels,
    expiry_demand,
    service_demand,
    suggest_order,
)

from .panel import KEY, QUANTILES, Panel

COSTS = ["lost_mxn", "waste_mxn", "holding_mxn"]


def opening_stock(public: Path, panel: Panel, ids: np.ndarray, first: pd.Timestamp) -> np.ndarray:
    keys = pd.MultiIndex.from_frame(panel.series.loc[ids, KEY])
    dates = pd.date_range(end=first, periods=REMAINING_LIFE_BUCKETS, name="date")
    history = pd.read_parquet(
        public / "daily.parquet",
        columns=["date", *KEY, "received_units", "on_hand_eod"],
        filters=[[("date", ">=", dates[0]), ("date", "<=", dates[-1])]],
    )
    received = history.pivot(index="date", columns=KEY, values="received_units").reindex(index=dates, columns=keys)
    eod = history[history["date"] == first].set_index(KEY)["on_hand_eod"].reindex(keys).to_numpy(np.int32)
    stock = np.zeros((len(ids), len(dates)), dtype=np.int32)
    life = panel.series.loc[ids, "shelf_life_days"].to_numpy()
    shelf_stable = life > len(dates)
    stock[shelf_stable, -1] = eod[shelf_stable]
    remaining = np.where(shelf_stable, 0, eod)
    # FEFO removes the oldest units first, so surviving stock uses the most recent receipt lots.
    for age, receipt in enumerate(received.fillna(0).to_numpy(np.int32)[::-1], start=1):
        left = np.clip(life - age, 0, len(dates))
        take = np.where(left > 0, np.minimum(remaining, receipt), 0)
        stock[np.arange(len(ids)), left - 1] += take
        remaining -= take
    if remaining.any():
        raise ValueError("observed stock cannot be reconstructed from its surviving receipt lots")
    return stock


class Replay:
    def __init__(self, products: pd.DataFrame, opening: np.ndarray, levels: np.ndarray | None = None) -> None:
        """`levels` is each series' service level; by default its category's."""
        self.life = products["shelf_life_days"].to_numpy()
        self.case = products["case_size"].to_numpy()
        self.capacity = products["shelf_capacity_units"].to_numpy()
        self.cost = products["unit_cost"].to_numpy()
        self.margin = products["unit_price"].to_numpy() - self.cost
        levels = category_levels(products["category"]) if levels is None else levels
        self.q_idx = np.array([QUANTILES.index(level) for level in levels])
        self.shelf_stable = self.life > opening.shape[1]
        self.fresh = np.minimum(self.life, opening.shape[1]) - 1
        self.stock = opening.copy()

    def step(self, preds: np.ndarray, h: np.ndarray, orderable: np.ndarray, demand: np.ndarray) -> pd.DataFrame:
        n = len(preds)
        rows = np.arange(n)
        service = service_demand(preds, h, self.q_idx)
        expiry = expiry_demand(preds, h, self.life, self.shelf_stable)
        order = suggest_order(service, expiry, self.stock.sum(axis=1), 0, self.case, self.capacity, DISPLAY_MIN)
        received = np.where(orderable, order.units, 0)
        self.stock[rows, self.fresh] += received

        sold = np.minimum(demand, self.stock.sum(axis=1))
        older = np.cumsum(self.stock, axis=1) - self.stock
        self.stock -= np.clip(sold[:, None] - older, 0, self.stock)
        waste = np.where(self.shelf_stable, 0, self.stock[:, 0])
        self.stock[~self.shelf_stable, :-1] = self.stock[~self.shelf_stable, 1:]
        self.stock[~self.shelf_stable, -1] = 0
        eod = self.stock.sum(axis=1)
        return pd.DataFrame(
            {
                "received_units": received,
                "sold_units": sold,
                "lost_units": demand - sold,
                "waste_units": waste,
                "on_hand_eod": eod,
                "lost_mxn": (demand - sold) * self.margin,
                "waste_mxn": waste * self.cost,
                "holding_mxn": eod * self.cost * HOLDING_RATE_PER_DAY,
            }
        )
