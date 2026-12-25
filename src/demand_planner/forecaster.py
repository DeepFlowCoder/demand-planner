"""The forecasters the tool runs, chosen by the benchmark's paired comparison (docs/decisions/006 and 008).

Both beat seasonal-naive with a paired 95% interval that excludes zero, need no key and run on a CPU:
LightGBM trained on sales with the stockout days raised to estimated demand, where a whole chain's history is at
hand (the nightly live run's pilot orders, the manager page's replay, the service levels; the live run's champion
may differ, decision 007),
AutoETS on one store's own sales file (the command line and MCP), where there is no panel to train on.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from demand_planner.bench import censoring
from demand_planner.bench.models import GLOBAL_WINDOW, UNCENSORED, GlobalLightGBM, H, autoets, finalize

LIGHTGBM = "lightgbm"
AUTOETS = "autoets"
# What the chain's LightGBM learns demand from: sales with stockout days raised to estimated demand (decision 008).
ESTIMATOR = "poisson"


def name_of(estimator: str) -> str:
    """The benchmark contender that trains on sales uncensored with `estimator`."""
    return next(name for name, method in UNCENSORED.items() if method == estimator)


CHAIN = name_of(ESTIMATOR)


class ChainForecaster:
    """Global LightGBM quantiles for every series of a chain, refit when a week has passed since the last fit.

    With `estimator` the model trains on, and reads its lags from, sales whose stockout days are raised to the
    estimated demand (bench/censoring.py); without it, it learns the shelves too, as plain `lightgbm` does.
    """

    def __init__(self, estimator: str | None = ESTIMATOR) -> None:
        self.estimator = estimator
        self.name = LIGHTGBM if estimator is None else name_of(estimator)
        self._model = GlobalLightGBM()

    def __call__(self, history: np.ndarray, cutoff: pd.Timestamp, stockout: np.ndarray | None = None) -> np.ndarray:
        """(series, 7, quantiles) for the week after `cutoff`.

        `history` holds units sold per series, the last GLOBAL_WINDOW days ending on `cutoff`, NaN while the store
        was closed, and `stockout` the same days' stockout flags (needed unless the forecaster is plain). Every series
        must have sold on each of its last 21 days; the model trains on all of them.
        """
        history = history[:, -GLOBAL_WINDOW:]
        ids = np.arange(len(history))
        if self.estimator is None:
            recent, training = history[:, -3 * H :], lambda: (history, ids)
        else:
            if stockout is None or stockout.shape[0] != len(history):
                raise ValueError("an uncensoring forecaster needs the stockout flags of every series")
            flags = stockout[:, -GLOBAL_WINDOW:]
            recent = censoring.uncensor_tail(history, flags, self.estimator, 3 * H)
            training = lambda: (censoring.uncensor(history, flags, self.estimator), ids)  # noqa: E731
        preds = self._model.forecast(cutoff, recent, ids, training)
        return finalize(preds, len(history), f"{self.name} at {cutoff.date()}")


def store_forecast(values: np.ndarray, last: pd.Timestamp, source: str) -> np.ndarray:
    """(series, 7, quantiles) for the week after `last` from one store's own daily sales, one row per product."""
    preds = autoets(values, np.arange(len(values)), last)
    return finalize(preds, len(values), source)
