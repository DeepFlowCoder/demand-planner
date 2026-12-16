"""Suggested-order engine: each quantity worked out by hand from the supplier calendar, the case size and the caps."""

import json
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from demand_planner.tool.engine import schedule, suggest_lines, window_cost

CASES = json.loads((Path(__file__).parent / "fixtures" / "outcome_cases.json").read_text())

SUPPLIERS = pd.DataFrame(
    {
        "supplier_id": ["PAN", "REF", "ALM"],
        "delivery_days": ["0 1 2 3 4 5 6", "0 2 4", "0 3"],
    }
)
MON, TUE, WED, SUN = 0, 1, 2, 6


def product(pid, category, supplier, case, life, capacity, cost=10.0, price=15.0):
    return {
        "product_id": pid, "category": category, "supplier_id": supplier, "case_size": case,
        "shelf_life_days": life, "shelf_capacity_units": capacity, "unit_cost": cost, "unit_price": price,
    }  # fmt: skip


def one(row, weekday, daily, on_hand=0, in_transit=0):
    """Suggested line of a single product; `daily` is one row per protected day, quantiles p10 p50 p80 p90 p95."""
    catalog = pd.DataFrame([row])
    horizon, orderable = schedule(catalog, SUPPLIERS, weekday)
    preds = np.array([daily], dtype=np.float32)
    return suggest_lines(catalog, preds, horizon, orderable, np.array([on_hand]), np.array([in_transit])).iloc[0]


def test_supplier_calendars_give_the_protection_window():
    """Orders go in the day before a delivery and must cover the days until the delivery after it."""
    alm = pd.DataFrame([product("A", "abarrotes", "ALM", 6, 700, 60)])
    # ALM delivers Monday and Thursday: Wednesday covers Thu-Sun, Sunday covers Mon-Wed.
    assert [x.tolist() for x in schedule(alm, SUPPLIERS, WED)] == [[4], [True]]
    assert [x.tolist() for x in schedule(alm, SUPPLIERS, SUN)] == [[3], [True]]
    # On Monday nothing can arrive Tuesday; the next delivery is Thursday, two selling days after tomorrow.
    assert [x.tolist() for x in schedule(alm, SUPPLIERS, MON)] == [[2], [False]]


def test_cola_cases_cover_service_quantile_plus_display_less_shelf_and_transit():
    """REF on Tuesday protects Wed and Thu. Service demand is 8 + 9 = 17 at the 95th percentile; plus 1 on display
    is 18; shelf 4 and 2 on the way leave 12 to order, which is exactly two cases of 6."""
    line = one(
        product("P1", "refrescos", "REF", 6, 212, 60), TUE,
        [[1, 3, 5, 6, 8], [2, 4, 6, 7, 9]], on_hand=4, in_transit=2,
    )  # fmt: skip
    assert line.horizon == 2 and line.orderable
    assert (line.low, line["median"], line.high) == (3, 7, 13)  # p10 1+2, p50 3+4, p90 6+7
    assert line.service_level == 0.95 and line.service_demand == 17
    assert line.target == 18 and line.need_units == 12 and line.uncapped == 12
    assert line.shelf_limit == 54  # floor((60 - 6) / 6) cases
    assert line.expiry_limit == np.inf
    assert line.units == 12 and line.binding == "ninguno"


def test_shelf_space_cuts_the_order_to_whole_cases_that_fit():
    """Wanting 36 units with capacity 24 and 6 on the shelf leaves room for floor(18 / 6) = 3 cases."""
    line = one(
        product("P1", "refrescos", "REF", 6, 212, 24), TUE,
        [[10, 18, 20, 20, 20], [10, 18, 20, 20, 20]], on_hand=6,
    )  # fmt: skip
    assert line.service_demand == 40 and line.uncapped == 36  # 41 target - 6 = 35 -> 6 cases
    assert line.shelf_limit == 18 and line.units == 18 and line.binding == "anaquel"


def test_bread_order_is_cut_to_what_sells_before_it_expires():
    """Daily bread with a 2-day life: median 4 today plus 4 more on the second day is 8 sellable; one case of 6 fits,
    two (12) would not sell, even though the 80th percentile plus display asks for 7 -> 12."""
    line = one(product("B1", "pan", "PAN", 6, 2, 60), TUE, [[2, 4, 6, 7, 9]])
    assert line.horizon == 1 and line.service_level == 0.80 and line.service_demand == 6
    assert line.target == 7 and line.uncapped == 12
    assert line.expiry_limit == 6  # floor((4 + 4 * (2 - 1)) / 6) cases
    assert line.units == 6 and line.binding == "caducidad"


def test_supplier_that_does_not_deliver_tomorrow_gets_no_order():
    """REF delivers Monday, Wednesday and Friday, so an order placed on Wednesday could only arrive Friday."""
    line = one(product("P1", "refrescos", "REF", 6, 212, 60), WED, [[1, 3, 5, 6, 8], [2, 4, 6, 7, 9]])
    assert not line.orderable and line.units == 0 and line.binding == "sin_entrega"
    assert line.horizon == 1  # Thursday alone is protected until Friday's delivery


def test_enough_stock_orders_nothing():
    line = one(product("P1", "refrescos", "REF", 6, 212, 60), TUE, [[1, 3, 5, 6, 8], [2, 4, 6, 7, 9]], on_hand=30)
    assert line.need_units == 0 and line.units == 0 and line.binding == "sin_faltante"


def test_every_product_is_independent_in_one_call():
    """Two products of different suppliers in the same store and day keep their own horizon and cases."""
    catalog = pd.DataFrame(
        [product("P1", "refrescos", "REF", 6, 212, 60), product("A1", "abarrotes", "ALM", 12, 700, 120)]
    )
    horizon, orderable = schedule(catalog, SUPPLIERS, WED)
    preds = np.zeros((2, 4, 5), dtype=np.float32)
    preds[1, :, :] = 3  # abarrotes: 3 a day at every quantile, 4 protected days -> 12 + display 1
    lines = suggest_lines(catalog, preds, horizon, orderable, np.zeros(2, int), np.zeros(2, int))
    assert lines["horizon"].tolist() == [1, 4] and lines["orderable"].tolist() == [False, True]
    assert lines["units"].tolist() == [0, 24]  # 13 units wanted -> two cases of 12


@pytest.mark.parametrize("case", CASES, ids=[c["why"][:50] for c in CASES])
def test_window_cost_matches_hand_computed_cases(case):
    given = {
        k: np.array([case[k]], dtype=float)
        for k in ("supply", "units", "demand", "horizon", "margin", "unit_cost", "life")
    }
    got = window_cost(**given)
    for key, value in case["expect"].items():
        assert got[key][0] == pytest.approx(value), key


def test_a_products_own_service_level_replaces_its_categorys():
    """Soft drinks default to the 95th percentile (17 over two days); at the 50th the same forecast asks for the
    median, 3 + 4 = 7, plus 1 on display."""
    row = product("P1", "refrescos", "REF", 6, 212, 60)
    daily = [[1, 3, 5, 6, 8], [2, 4, 6, 7, 9]]
    catalog = pd.DataFrame([row])
    horizon, orderable = schedule(catalog, SUPPLIERS, TUE)
    args = (catalog, np.array([daily], dtype=np.float32), horizon, orderable, np.array([0]), np.array([0]))
    own = suggest_lines(*args, levels=np.array([0.50])).iloc[0]
    assert own.service_level == 0.50 and own.service_demand == 7
    assert own.target == 8 and own.units == 12  # 8 -> two cases of 6
    default = suggest_lines(*args).iloc[0]
    assert default.service_level == 0.95 and default.service_demand == 17 and default.units == 18
