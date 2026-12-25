"""The chain as arrays, and the training rows of the area models. Features are public data only."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pandas as pd

from demand_planner.data.calendar import event_flags
from demand_planner.data.catalog import CATEGORIES, LEAD_TIME_DAYS
from demand_planner.orders import horizons

AGE_CAP = 120  # days after which a store counts as mature; stores open before the data starts are always mature
WINDOW_DAYS = 182  # training history: the last 26 weeks before the cutoff
EVENTS = ["payday", "buen_fin", "christmas", "wc_match", "wc_window", "closed_dip"]
AREA = ["pobtot", "p_15ymas_share", "graproes", "cars_per_home", "n_abarrotes", "n_minisuper", "area_km2"]
CALENDAR_FEATURES = ["product", "category", "dow", *EVENTS, "age"]
CATEGORICAL = ["product", "category"]


@dataclass
class Chain:
    dates: pd.DatetimeIndex
    stores: pd.DataFrame
    products: pd.DataFrame
    sold: np.ndarray  # (day, store, product) observed units, NaN while the store is closed
    open_idx: np.ndarray  # first selling day of each store; stores that opened before the data start sit at 0
    mature_at_start: np.ndarray  # opened before the data starts, so their age is unknown and capped
    schedule: tuple[np.ndarray, np.ndarray]  # protection horizon and orderable flag, each (weekday, product)
    flags: pd.DataFrame
    demand: np.ndarray | None = None  # (day, store, product) true demand; only evaluation reads it
    stockout: np.ndarray | None = None  # (day, store, product) the public stockout flag, False while closed


def area_features(stores: pd.DataFrame) -> pd.DataFrame:
    return pd.DataFrame(
        {
            "pobtot": stores["pobtot"].to_numpy(float),
            "p_15ymas_share": (stores["p_15ymas"] / stores["pobtot"]).to_numpy(float),
            "graproes": stores["graproes"].to_numpy(float),
            "cars_per_home": (stores["vph_autom"] / stores["tvivhab"]).to_numpy(float),
            "n_abarrotes": stores["n_abarrotes"].to_numpy(float),
            "n_minisuper": stores["n_minisuper"].to_numpy(float),
            "area_km2": stores["area_km2"].to_numpy(float),
        }
    )


def _cube(frame: pd.DataFrame, value: str, dates, stores: pd.Index, products: pd.Index) -> np.ndarray:
    cube = np.full((len(dates), len(stores), len(products)), np.nan, dtype=np.float32)
    cube[
        dates.get_indexer(frame["date"]),
        stores.get_indexer(frame["store_id"]),
        products.get_indexer(frame["product_id"]),
    ] = frame[value].to_numpy()
    return cube


def build_chain(
    stores: pd.DataFrame,
    products: pd.DataFrame,
    suppliers: pd.DataFrame,
    daily: pd.DataFrame,
    true: pd.DataFrame | None = None,
) -> Chain:
    """`true` (the generator's demand) is read only by the evaluation steps, never by a fit or a forecast."""
    stores = stores.sort_values("store_id").reset_index(drop=True)
    delivery = suppliers.set_index("supplier_id")["delivery_days"]
    dates = pd.date_range(daily["date"].min(), daily["date"].max(), name="date")
    s_index, p_index = pd.Index(stores["store_id"]), pd.Index(products["product_id"])
    sold = _cube(daily, "units_sold", dates, s_index, p_index)
    demand = None if true is None else _cube(true, "true_demand", dates, s_index, p_index)
    flagged = None
    if "stockout" in daily:
        flagged = (
            np.nan_to_num(
                _cube(daily.assign(stockout=daily["stockout"].astype(np.float32)), "stockout", dates, s_index, p_index)
            )
            > 0
        )
    opened = pd.to_datetime(stores["opened"])
    open_idx = np.maximum(dates.get_indexer(opened, method="bfill"), 0)
    days = {s: tuple(map(int, delivery[s].split())) for s in delivery.index}
    table = np.array([[horizons(dow, days[s], LEAD_TIME_DAYS) for s in products["supplier_id"]] for dow in range(7)])
    return Chain(
        dates, stores, products, sold, open_idx, (opened <= dates[0]).to_numpy(),
        (table[..., 0], table[..., 1].astype(bool)), event_flags(dates), demand, flagged,
    )  # fmt: skip


def load_chain(public: Path, truth: Path | None = None) -> Chain:
    daily = pd.read_parquet(
        public / "daily.parquet", columns=["store_id", "product_id", "date", "units_sold", "stockout"]
    )
    true = None
    if truth is not None:
        true = pd.read_parquet(truth / "demand.parquet", columns=["store_id", "product_id", "date", "true_demand"])
    return build_chain(
        pd.read_csv(public / "stores.csv", dtype={"cvegeo_manzana": str}),
        pd.read_csv(public / "products.csv"),
        pd.read_csv(public / "suppliers.csv"),
        daily,
        true,
    )


def feature_frame(
    chain: Chain,
    day: np.ndarray,
    store: np.ndarray,
    product: np.ndarray,
    *,
    age: np.ndarray | None = None,
    area: pd.DataFrame | None = None,
) -> pd.DataFrame:
    """Features of (day, store, product) triples. `area`, one row per triple, replaces the store's own area."""
    flags = chain.flags.iloc[day]
    category = chain.products["category"].map({c: i for i, c in enumerate(CATEGORIES)}).to_numpy()
    if age is None:
        age = np.where(chain.mature_at_start[store], AGE_CAP, np.minimum(day - chain.open_idx[store], AGE_CAP))
    frame = pd.DataFrame(
        {
            "product": product.astype(np.int16),
            "category": category[product].astype(np.int8),
            "dow": flags["dow"].to_numpy().astype(np.int8),
            **{e: flags[e].to_numpy().astype(np.int8) for e in EVENTS},
            "age": np.asarray(age).astype(np.int16),
        }
    )
    if area is None:
        area = area_features(chain.stores).iloc[store].reset_index(drop=True)
    return pd.concat([frame, area.astype(np.float32).reset_index(drop=True)], axis=1)


def training_rows(
    chain: Chain, first: int, last: int, stores: np.ndarray
) -> tuple[pd.DataFrame, np.ndarray, np.ndarray]:
    """Observed sales on days [first, last) of the given stores, the features that were public then, and each
    row's store index."""
    block = chain.sold[first:last][:, stores, :]
    d, s, p = np.nonzero(np.isfinite(block))
    return feature_frame(chain, first + d, stores[s], p), block[d, s, p], stores[s]
