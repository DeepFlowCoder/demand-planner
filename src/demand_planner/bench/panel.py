"""Observed data only. The benchmark selects its comparison cohort before the first forecast."""

from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pandas as pd

from demand_planner.data.catalog import LEAD_TIME_DAYS
from demand_planner.orders import horizons

KEY = ["store_id", "product_id"]
CATALOG_COLUMNS = [
    "product_id",
    "category",
    "supplier_id",
    "case_size",
    "shelf_life_days",
    "shelf_capacity_units",
    "unit_cost",
    "unit_price",
]
QUANTILES = (0.10, 0.50, 0.80, 0.90, 0.95)
QCOLS = [f"q{q * 100:.0f}" for q in QUANTILES]
WINDOW = 84
MIN_HISTORY = 28
SAMPLE = 1000


@dataclass
class Panel:
    dates: pd.DatetimeIndex
    series: pd.DataFrame
    sold: np.ndarray
    stockout: np.ndarray
    horizons: np.ndarray
    orderable: np.ndarray
    cuts: pd.DatetimeIndex

    def observed(self, i: int, ids: np.ndarray, window: int = WINDOW) -> np.ndarray:
        return self.sold[max(0, i + 1 - window) : i + 1, ids].T.copy()

    def stockouts(self, i: int, ids: np.ndarray, window: int = WINDOW) -> np.ndarray:
        return self.stockout[max(0, i + 1 - window) : i + 1, ids].T.copy()

    def sample(self, first: int, size: int) -> np.ndarray:
        eligible = self.series[self.eligible(first)].copy()
        if len(eligible) <= size:
            return eligible.index.to_numpy()
        eligible["random"] = np.random.default_rng(20261204).random(len(eligible))
        eligible["age_band"] = (first - eligible["start"]).floordiv(90).clip(upper=3)
        eligible = eligible.sort_values(["alcaldia", "category", "age_band", "random"])
        # A seeded systematic sample from the ordered strata provides proportional allocation.
        positions = ((np.arange(size) + 0.5) * len(eligible) / size).astype(int)
        return np.sort(eligible.index.to_numpy()[positions])

    def eligible(self, i: int) -> np.ndarray:
        return self.series["start"].to_numpy() <= i - MIN_HISTORY + 1


def delivery_schedule(supplier_ids: pd.Series, delivery_days: dict[str, tuple[int, ...]]) -> np.ndarray:
    """Per weekday and series: the protection horizon and whether an order placed that day arrives on schedule."""
    return np.array([[horizons(dow, delivery_days[s], LEAD_TIME_DAYS) for s in supplier_ids] for dow in range(7)])


def load_public(path: Path, last_cutoff: str | None = None) -> Panel:
    cuts = pd.DatetimeIndex(
        pd.read_csv(path / "cuts.csv", usecols=["cutoff"])["cutoff"].drop_duplicates()
    ).sort_values()
    if last_cutoff is not None:
        cuts = cuts[cuts <= pd.Timestamp(last_cutoff)]
    if cuts.empty:
        raise ValueError("no weekly forecast cutoffs in range")
    sales = pd.read_parquet(
        path / "daily.parquet",
        columns=[*KEY, "date", "units_sold", "stockout"],
        filters=[[("date", "<=", cuts[-1])]],
    )
    frame = sales.pivot(index="date", columns=KEY, values="units_sold").astype(np.float32)
    flags = sales.pivot(index="date", columns=KEY, values="stockout").reindex(frame.index)
    dates = pd.date_range(frame.index.min(), cuts[-1], name="date")
    frame = frame.reindex(dates)
    flags = flags.reindex(dates).fillna(False).astype(bool)
    keys = frame.columns.to_frame(index=False)
    stores = pd.read_csv(path / "stores.csv", usecols=["store_id", "alcaldia", "opened"], parse_dates=["opened"])
    products = pd.read_csv(path / "products.csv", usecols=CATALOG_COLUMNS)
    series = keys.merge(stores, validate="many_to_one").merge(products, validate="many_to_one")
    if not series[KEY].equals(keys):
        raise ValueError("sales keys and catalog do not align")
    series["start"] = (series["opened"].clip(lower=dates[0]) - dates[0]).dt.days
    sales_array = frame.to_numpy(copy=False)
    for i, col in enumerate(sales_array.T):
        if not np.isfinite(col[series["start"].iat[i] :]).all():
            raise ValueError(f"missing observed sales for series {i}")

    suppliers = pd.read_csv(path / "suppliers.csv").set_index("supplier_id")["delivery_days"]
    days = {supplier: tuple(map(int, text.split())) for supplier, text in suppliers.items()}
    schedule = delivery_schedule(series["supplier_id"], days)
    return Panel(dates, series, sales_array, flags.to_numpy(), schedule[..., 0], schedule[..., 1].astype(bool), cuts)


def read_cohort(forecasts: Path, panel: Panel, size: int) -> tuple[pd.MultiIndex, np.ndarray]:
    keys = pd.MultiIndex.from_frame(pd.read_csv(forecasts / "cohort.csv"))
    ids = pd.MultiIndex.from_frame(panel.series[KEY]).get_indexer(keys)
    if (ids < 0).any() or not keys.is_unique or len(ids) != size:
        raise ValueError("comparison cohort conflicts with observed data")
    return keys, ids
