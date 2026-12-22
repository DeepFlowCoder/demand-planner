"""Suggested order of one store: the numbers behind each line and how a window of real demand scores an order."""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd

from demand_planner.bench.panel import QUANTILES
from demand_planner.data.catalog import LEAD_TIME_DAYS
from demand_planner.data.simulate import REMAINING_LIFE_BUCKETS
from demand_planner.orders import (
    DISPLAY_MIN,
    category_levels,
    expiry_demand,
    horizons,
    service_demand,
    suggest_order,
)

BINDING = ("ninguno", "anaquel", "caducidad", "sin_faltante", "sin_entrega")
LOW, MEDIAN, HIGH = (QUANTILES.index(q) for q in (0.10, 0.50, 0.90))
# Short keys keep a store's 91 days small; the web reads them by these names.
LINE_FIELDS = {
    "h": "horizon", "ok": "orderable", "lo": "low", "md": "median", "hi": "high", "sd": "service_demand",
    "oh": "on_hand", "it": "in_transit", "tg": "target", "ne": "need_units", "un": "uncapped",
    "sh": "shelf_limit", "ex": "expiry_limit", "su": "units", "bd": "binding",
}  # fmt: skip


WHOLE_UNITS = {"uncapped", "shelf_limit"}  # whole cases, so they never carry a decimal


def delivery_days(suppliers: pd.DataFrame) -> dict[str, tuple[int, ...]]:
    return {r.supplier_id: tuple(map(int, r.delivery_days.split())) for r in suppliers.itertuples()}


def schedule(catalog: pd.DataFrame, suppliers: pd.DataFrame, weekday: int) -> tuple[np.ndarray, np.ndarray]:
    """Protected selling days and whether an order placed on `weekday` can arrive on the supplier's schedule."""
    days = delivery_days(suppliers)
    pairs = [horizons(weekday, days[s], LEAD_TIME_DAYS) for s in catalog["supplier_id"]]
    return np.array([p[0] for p in pairs]), np.array([p[1] for p in pairs])


def load_levels(path: Path | None, products: pd.DataFrame) -> np.ndarray:
    """Each product's chosen level, or its category's when no file is given."""
    if path is None:
        return category_levels(products["category"])
    chosen = json.loads(path.read_text())["products"]
    return np.array([chosen[pid]["level"] for pid in products["product_id"]])


def suggest_lines(
    catalog: pd.DataFrame,
    preds: np.ndarray,
    horizon: np.ndarray,
    orderable: np.ndarray,
    on_hand: np.ndarray,
    in_transit: np.ndarray,
    levels: np.ndarray | None = None,
) -> pd.DataFrame:
    """One row per product with every number that leads to the suggested units.

    `preds` holds daily demand quantiles (product, day, QUANTILES) starting the day after the order is placed.
    The service quantile is the product's own level, or its category's when `levels` is not given. Low and high
    are the 10th and 90th percentile daily quantiles summed over the protected days, which is the range the
    manager sees.
    """
    life = catalog["shelf_life_days"].to_numpy()
    case = catalog["case_size"].to_numpy()
    capacity = catalog["shelf_capacity_units"].to_numpy()
    levels = category_levels(catalog["category"]) if levels is None else levels
    q_idx = np.array([QUANTILES.index(level) for level in levels])
    valid = np.arange(preds.shape[1])[None, :] < horizon[:, None]
    service = service_demand(preds, horizon, q_idx)
    expiry = expiry_demand(preds, horizon, life, life > REMAINING_LIFE_BUCKETS)
    display = np.full(len(catalog), DISPLAY_MIN)
    order = suggest_order(service, expiry, on_hand, in_transit, case, capacity, display)

    units = np.where(orderable, order.units, 0)
    no_gap = order.uncapped == 0
    binding = np.where(
        ~orderable,
        "sin_entrega",
        np.where(
            no_gap,
            "sin_faltante",
            np.where(
                order.units == order.uncapped,
                "ninguno",
                np.where(order.shelf_limit <= order.expiry_limit, "anaquel", "caducidad"),
            ),
        ),
    )
    return pd.DataFrame(
        {
            "product_id": catalog["product_id"].to_numpy(),
            "supplier_id": catalog["supplier_id"].to_numpy(),
            "orderable": orderable,
            "horizon": horizon,
            "service_level": levels,
            "low": (preds[:, :, LOW] * valid).sum(axis=1),
            "median": (preds[:, :, MEDIAN] * valid).sum(axis=1),
            "high": (preds[:, :, HIGH] * valid).sum(axis=1),
            "service_demand": service,
            "display": display,
            "on_hand": on_hand,
            "in_transit": in_transit,
            "target": order.target,
            "need_units": np.maximum(0, order.target - on_hand - in_transit),
            "uncapped": order.uncapped,
            "shelf_limit": order.shelf_limit,
            "expiry_limit": order.expiry_limit,
            "units": units.astype(np.int32),
            "binding": binding,
        }
    )


def window_cost(
    supply: np.ndarray,
    units: np.ndarray,
    demand: np.ndarray,
    horizon: np.ndarray,
    margin: np.ndarray,
    unit_cost: np.ndarray,
    life: np.ndarray,
) -> dict[str, np.ndarray]:
    """Score an order on the window it covers: margin lost to shortage plus the cost of the units left over.

    Leftover units are charged the share of their cost that expires in one more cover period, h / shelf life
    (at most all of it), which is a fixed estimate for one window, not a replay. The web repeats this formula
    in `web/src/outcome.js`; tests/fixtures/outcome_cases.json is read by both.
    """
    available = supply + units
    sold = np.minimum(demand, available)
    lost = demand - sold
    leftover = available - sold
    waste_share = np.minimum(1.0, horizon / life)
    cost = lost * margin + leftover * unit_cost * waste_share
    return {"sold": sold, "lost": lost, "leftover": leftover, "cost": cost}


def line_arrays(lines: pd.DataFrame) -> dict[str, list]:
    out = {}
    for key, column in LINE_FIELDS.items():
        values = lines[column]
        if column == "binding":
            out[key] = [BINDING.index(b) for b in values]
        elif column == "orderable":
            out[key] = values.astype(int).tolist()
        elif column == "expiry_limit":
            out[key] = [None if not np.isfinite(v) else int(v) for v in values]
        elif column in WHOLE_UNITS:
            out[key] = values.astype(int).tolist()
        elif values.dtype.kind == "f":
            out[key] = np.round(values.to_numpy(float), 1).tolist()
        else:
            out[key] = values.astype(int).tolist()
    return out
