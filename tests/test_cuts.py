"""Forecast cuts. Intent (project brief): a test fails if a cut sees later data."""

import pandas as pd
import pytest

from demand_planner.data import cuts


@pytest.fixture(scope="module")
def cutoff_list(tables):
    return cuts.cutoffs(tables["daily"]["date"].max())


def test_no_cut_sees_data_after_its_cutoff(tables, cutoff_list):
    for c in cutoff_list:
        view = cuts.cut_view(tables, c)
        assert cuts.leaks(view) == [], f"cut {c.date()} sees later data"
        assert view.tables["daily"]["date"].max() == c, "a cut should hold history up to its cutoff"


def test_cut_view_exposes_only_the_allowed_columns(tables, cutoff_list):
    """Forecasters may see these columns and no others; truth, rates and area attributes stay out."""
    allowed = {
        "daily": {
            "store_id",
            "product_id",
            "date",
            "units_sold",
            "stockout",
            "on_hand_eod",
            "waste_units",
            "received_units",
            "ordered_units",
        },
        "stores": {"store_id", "store_name", "alcaldia", "opened", "cvegeo_manzana", "x", "y"},
        "products": {
            "product_id",
            "category",
            "name",
            "supplier_id",
            "case_size",
            "shelf_life_days",
            "unit_cost",
            "unit_price",
            "shelf_capacity_units",
        },
        "suppliers": {"supplier_id", "supplier_name", "delivery_days"},
        "calendar": {"date", "dow", "payday", "buen_fin", "christmas", "wc_match", "wc_window", "closed_dip"},
    }
    view = cuts.cut_view(tables, cutoff_list[0])
    assert {name: set(t.columns) for name, t in view.tables.items()} == allowed


def test_detector_flags_a_view_with_a_later_row(tables, cutoff_list):
    c = cutoff_list[0]
    view = cuts.cut_view(tables, c)
    later = tables["daily"][tables["daily"]["date"] == c + pd.Timedelta(days=1)].head(1)
    leaky = cuts.CutView(c, {**view.tables, "daily": pd.concat([view.tables["daily"], later])})
    assert cuts.leaks(leaky) == ["daily"]
    hidden_store = tables["stores"][pd.to_datetime(tables["stores"]["opened"]) > c].head(1)
    leaky = cuts.CutView(c, {**view.tables, "stores": pd.concat([view.tables["stores"], hidden_store])})
    assert cuts.leaks(leaky) == ["stores"]


def test_cuts_are_weekly_over_six_months_with_seven_horizons(tables, cutoff_list):
    last = tables["daily"]["date"].max()
    assert pd.Series(cutoff_list).diff().dropna().eq(pd.Timedelta(days=7)).all()
    assert cutoff_list[0] >= last - pd.DateOffset(months=6)
    assert cutoff_list[0] < last - pd.DateOffset(months=6) + pd.Timedelta(days=7)
    assert cutoff_list[-1] + pd.Timedelta(days=7) == last
    table = tables["cuts"]
    assert sorted(table["horizon"].unique()) == [1, 2, 3, 4, 5, 6, 7]
    assert len(table) == 7 * len(cutoff_list)


def test_targets_start_the_day_after_the_cutoff(tables, cutoff_list):
    c = cutoff_list[3]
    t = cuts.targets(tables["daily"], c)
    assert t["date"].min() == c + pd.Timedelta(days=1)
    assert t["date"].max() == c + pd.Timedelta(days=7)
    assert sorted(t["horizon"].unique()) == [1, 2, 3, 4, 5, 6, 7]
