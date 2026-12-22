"""The forecasters the tool runs, chosen by the benchmark's paired comparison (docs/decisions/006).

Both beat seasonal-naive with a paired 95% interval that excludes zero, need no key and run on a CPU:
LightGBM where a whole chain's history is at hand (the nightly live run's pilot orders, the manager page's
replay, the service levels; the live run's champion may differ, decision 007),
AutoETS on one store's own sales file (the command line and MCP), where there is no panel to train on.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from demand_planner.bench.models import GLOBAL_WINDOW, GlobalLightGBM, H, autoets, finalize

LIGHTGBM = "lightgbm"
AUTOETS = "autoets"


class ChainForecaster:
    """Global LightGBM quantiles for every series of a chain, refit when a week has passed since the last fit."""

    name = LIGHTGBM

    def __init__(self) -> None:
        self._model = GlobalLightGBM()

    def __call__(self, history: np.ndarray, cutoff: pd.Timestamp) -> np.ndarray:
        """(series, 7, quantiles) for the week after `cutoff`.

        `history` holds units sold per series, the last GLOBAL_WINDOW days ending on `cutoff`, NaN while the store
        was closed. Every series must have sold on each of its last 21 days; the model trains on all of them.
        """
        history = history[:, -GLOBAL_WINDOW:]
        ids = np.arange(len(history))
        preds = self._model.forecast(cutoff, history[:, -3 * H :], ids, lambda: (history, ids))
        return finalize(preds, len(history), f"lightgbm at {cutoff.date()}")


def store_forecast(values: np.ndarray, last: pd.Timestamp, source: str) -> np.ndarray:
    """(series, 7, quantiles) for the week after `last` from one store's own daily sales, one row per product."""
    preds = autoets(values, np.arange(len(values)), last)
    return finalize(preds, len(values), source)
