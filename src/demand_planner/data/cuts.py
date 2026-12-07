"""Weekly forecast cuts: what a forecaster may see at a cutoff date, and what it must predict."""

from __future__ import annotations

from dataclasses import dataclass

import pandas as pd

from .calendar import event_flags

HORIZONS = range(1, 8)
CUT_MONTHS = 6
# Store columns that hold at any date. The trade-area columns are left out: the Voronoi areas are cut
# with the final network (stores that open later) and the DENUE edition has no proven reference date.
STORE_COLUMNS = ["store_id", "store_name", "alcaldia", "opened", "cvegeo_manzana", "x", "y"]
# Tables with a date column that a cut must truncate at the cutoff.
TIMED_TABLES = {"daily": "date"}


@dataclass(frozen=True)
class CutView:
    cutoff: pd.Timestamp
    tables: dict[str, pd.DataFrame]


def cutoffs(last_date: pd.Timestamp, months: int = CUT_MONTHS) -> list[pd.Timestamp]:
    """Weekly cutoffs over the last `months` months, each with all 7 horizons inside the data."""
    last_cut = last_date - pd.Timedelta(days=max(HORIZONS))
    first = last_date - pd.DateOffset(months=months)
    out = []
    c = last_cut
    while c >= first:
        out.append(c)
        c -= pd.Timedelta(days=7)
    return sorted(out)


def cut_table(cut_dates: list[pd.Timestamp]) -> pd.DataFrame:
    return pd.DataFrame(
        [(c.date().isoformat(), h, (c + pd.Timedelta(days=h)).date().isoformat()) for c in cut_dates for h in HORIZONS],
        columns=["cutoff", "horizon", "target_date"],
    )


def history_until(df: pd.DataFrame, col: str, cutoff: pd.Timestamp) -> pd.DataFrame:
    return df[df[col] <= cutoff]


def cut_view(tables: dict[str, pd.DataFrame], cutoff: pd.Timestamp) -> CutView:
    """Everything known at the end of `cutoff`.

    Sales and inventory stop at the cutoff, stores that have not opened yet are hidden and the rest
    show only point-in-time columns. The calendar is public event flags (paydays, Buen Fin, World
    Cup dates), never the generator's multipliers, and extends over the horizons.
    """
    stores = tables["stores"]
    view = {
        "daily": history_until(tables["daily"], "date", cutoff),
        "stores": stores.loc[pd.to_datetime(stores["opened"]) <= cutoff, STORE_COLUMNS],
        "products": tables["products"],
        "suppliers": tables["suppliers"],
        "calendar": event_flags(pd.date_range(tables["daily"]["date"].min(), cutoff + pd.Timedelta(days=max(HORIZONS))))
        .rename_axis("date")
        .reset_index(),
    }
    return CutView(cutoff=cutoff, tables=view)


def leaks(view: CutView) -> list[str]:
    """Names of the tables in a view that contain data after the cutoff."""
    bad = []
    for name, col in TIMED_TABLES.items():
        if (view.tables[name][col] > view.cutoff).any():
            bad.append(name)
    if (pd.to_datetime(view.tables["stores"]["opened"]) > view.cutoff).any():
        bad.append("stores")
    return bad


def targets(daily: pd.DataFrame, cutoff: pd.Timestamp) -> pd.DataFrame:
    """Realized sales for the 7 days after the cutoff, for scoring only."""
    end = cutoff + pd.Timedelta(days=max(HORIZONS))
    t = daily[(daily["date"] > cutoff) & (daily["date"] <= end)].copy()
    t["horizon"] = (t["date"] - cutoff).dt.days
    return t
