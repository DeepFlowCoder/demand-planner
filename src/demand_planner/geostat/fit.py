"""Poisson LightGBM, the similar-stores average, and negative-binomial quantiles around either mean."""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd
from scipy.stats import nbinom

from demand_planner.bench.panel import QUANTILES

from .frames import AREA, CALENDAR_FEATURES, CATEGORICAL

SEED = 20261204
FOLDS = 10
FEATURES = {"lightgbm-no-area": CALENDAR_FEATURES, "lightgbm-area": [*CALENDAR_FEATURES, *AREA]}


def store_folds(n_stores: int) -> np.ndarray:
    """The fold each store belongs to, for fits that hold whole stores out."""
    return np.random.default_rng(SEED).permutation(n_stores) % FOLDS


SAMPLE = 0.25  # share of training rows each fit sees; seeded, so a run repeats exactly


def fit_lightgbm(features: pd.DataFrame, target: np.ndarray, columns: list[str]):
    """Poisson LightGBM on a seeded sample of the rows, and the overdispersion of its counts on that sample."""
    from lightgbm import LGBMRegressor

    keep = np.random.default_rng(SEED).random(len(target)) < SAMPLE
    model = LGBMRegressor(
        objective="poisson",
        n_estimators=200,
        learning_rate=0.1,
        num_leaves=31,
        min_child_samples=100,
        n_jobs=4,
        deterministic=True,
        force_col_wise=True,
        verbosity=-1,
        random_state=SEED,
    )
    x = features.loc[keep, columns]
    model.fit(x, target[keep], categorical_feature=[c for c in CATEGORICAL if c in columns])
    return model, dispersion(target[keep], model.predict(x))


def dispersion(target: np.ndarray, mean: np.ndarray) -> float:
    """Method-of-moments overdispersion of counts around their means: variance = mean + phi * mean**2."""
    return max(0.0, float(np.sum((target - mean) ** 2 - mean) / np.sum(mean**2)))


def quantiles(mean: np.ndarray, phi: float) -> np.ndarray:
    """Negative-binomial quantiles of demand with the given mean, shaped (*mean.shape, len(QUANTILES))."""
    mean = np.maximum(mean, 1e-9)[..., None]
    n = 1 / max(phi, 1e-6)
    return nbinom.ppf(np.array(QUANTILES), n, n / (n + mean)).astype(np.float32)


@dataclass(frozen=True)
class SimilarStores:
    """Average daily units per product and weekday over a borough's mature stores."""

    table: pd.Series
    phi: float
    same_borough: bool  # False when the borough had no mature store and the whole chain was used

    def mean(self, product: np.ndarray, dow: np.ndarray) -> np.ndarray:
        return self.table.reindex(pd.MultiIndex.from_arrays([product, dow])).fillna(0.0).to_numpy()


def similar_stores(features: pd.DataFrame, target: np.ndarray, in_borough: np.ndarray, min_age: int) -> SimilarStores:
    mature = features["age"].to_numpy() >= min_age
    same = mature & in_borough
    use = same if same.any() else mature
    used = pd.DataFrame({"product": features["product"], "dow": features["dow"], "y": target})[use]
    table = used.groupby(["product", "dow"])["y"].mean()
    mean = table.reindex(pd.MultiIndex.from_frame(used[["product", "dow"]])).to_numpy()
    return SimilarStores(table, dispersion(used["y"].to_numpy(), mean), bool(same.any()))
