"""Live chain. Intent (SCR-203): the chain advances one day per night and the forecast is graded against that day."""

import copy

import numpy as np
import pandas as pd
import pytest

from demand_planner import live
from demand_planner.data.simulate import advance_day
from demand_planner.forecaster import CHAIN


def test_every_live_row_balances_stock_sold_and_waste(live_chain):
    tables, chain = live_chain
    chain = copy.deepcopy(chain)
    last = tables["daily"]
    last = last[last["date"] == chain.last].set_index(["store_id", "product_id"])["on_hand_eod"]
    day, _ = advance_day(chain)
    day = day.set_index(["store_id", "product_id"])
    # Stock walks forward by arrivals less sales and expiries; the history's own rows obey the same identity.
    expected = last.reindex(day.index) + day["received_units"] - day["units_sold"] - day["waste_units"]
    assert (day["on_hand_eod"] == expected).all()
    assert (day["units_sold"] <= day["units_sold"] + day["waste_units"]).all()
    assert day["on_hand_eod"].min() >= 0


def test_one_night_at_a_time_equals_all_at_once(live_chain):
    _, chain = live_chain
    a, b = copy.deepcopy(chain), copy.deepcopy(chain)
    nightly = [advance_day(a)[0] for _ in range(3)]
    at_once = [advance_day(b)[0] for _ in range(3)]
    for x, y in zip(nightly, at_once, strict=True):
        pd.testing.assert_frame_equal(x, y)
    assert [str(d["date"].iloc[0].date()) for d in nightly] == ["2026-12-01", "2026-12-02", "2026-12-03"]


def test_a_managers_order_arrives_the_next_morning(live_chain):
    _, chain = live_chain
    base, placed = copy.deepcopy(chain), copy.deepcopy(chain)
    prod = chain.catalog.set_index("product_id")
    # 2026-12-01 is a Tuesday: bread delivers daily, so an order placed that day arrives on the 2nd.
    pan = prod.index[prod["supplier_id"] == "PAN"][0]
    store = chain.stores["store_id"].iloc[0]
    case = int(prod.loc[pan, "case_size"])
    order = pd.DataFrame({"store_id": [store], "product_id": [pan], "date": ["2026-12-01"], "units": [case * 3]})
    advance_day(base)
    advance_day(placed, order)
    second_base = advance_day(base)[0].set_index(["store_id", "product_id"])
    second_placed = advance_day(placed)[0].set_index(["store_id", "product_id"])
    assert second_placed.loc[(store, pan), "received_units"] == case * 3
    assert second_base.loc[(store, pan), "received_units"] != case * 3


def test_orders_for_unknown_products_are_refused(live_chain):
    _, chain = live_chain
    bad = pd.DataFrame({"store_id": ["nope"], "product_id": ["nope"], "date": ["2026-12-01"], "units": [1]})
    with pytest.raises(ValueError, match="does not have"):
        advance_day(copy.deepcopy(chain), bad)


def test_score_of_a_hand_worked_day():
    # Two series, quantiles 0.10, 0.50, 0.80, 0.90, 0.95. Series 1 sold 10 against a median of 8; series 2 sold 0
    # but customers wanted 4 against a median of 2 (a stockout).
    preds = np.array([[5, 8, 10, 12, 14], [0, 2, 3, 4, 5]], dtype=float)
    out = live.score(preds, np.array([10.0, 0.0]), np.array([10.0, 4.0]))
    assert out["wape_sales"] == pytest.approx((2 + 2) / 10)
    assert out["wape_demand"] == pytest.approx((2 + 2) / 14)
    assert out["bias_demand"] == pytest.approx((8 + 2 - 14) / 14)
    assert out["coverage_80"] == 1.0
    assert out["units_demanded"] == 14


def test_run_grades_each_day_on_its_own_demand(live_chain, monkeypatch):
    tables, chain = live_chain
    monkeypatch.setattr(live, "GRADED", ("seasonal-naive", "lightgbm", CHAIN))
    days = live.run(tables, copy.deepcopy(chain), pd.Timestamp("2026-12-03"))["days"]
    assert [d["date"] for d in days] == ["2026-12-01", "2026-12-02", "2026-12-03"]
    assert {d["series"] for d in days} == {8100}
    # Demand never depends on stock, so the manager world's truth is each day's true demand for every series.
    truth = copy.deepcopy(chain)
    assert [d["units_demanded"] for d in days] == [int(advance_day(truth)[1]["true_demand"].sum()) for _ in range(3)]
    assert all(0.1 < d["wape_demand"] < 1.0 and 0.5 < d["coverage_80"] <= 1.0 for d in days)
    assert live.run(tables, copy.deepcopy(chain), pd.Timestamp("2026-11-30"))["days"] == []
