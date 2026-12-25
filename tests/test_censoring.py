"""Intent (DEP-25, decision 008): the chain's LightGBM must not learn the shelf's limit as if it were demand."""

import numpy as np
import pytest

from demand_planner.bench import censoring


def one_weekday(sold, flagged, filler=3.0):
    """A 35-day series whose last weekday group (columns 6, 13, 20, 27, 34) holds `sold`; every other day sells 3."""
    values, out = np.full((1, 35), filler), np.zeros((1, 35), bool)
    columns = [6, 13, 20, 27, 34]
    values[0, columns], out[0, [columns[i] for i in flagged]] = sold, True
    return values, out


def test_a_stockout_day_is_raised_to_the_estimate_of_its_five_week_window():
    # Hand worked: the window sells 4, 6, 5 (stocked out), 8, 9. The other four days' median is 7. Kaplan-Meier
    # leaves 0.2, 0.267, 0.267 and 0.267 of the demand at 4, 6, 8 and 9: the demands of at least 5 are 6, 8, 9 with
    # equal weight, whose median is 8.
    values, out = one_weekday([4, 6, 5, 8, 9], [2])
    assert censoring.uncensor(values, out, "median", weeks=5)[0, 20] == 7.0
    assert censoring.uncensor(values, out, "km", weeks=5)[0, 20] == 8.0


@pytest.mark.parametrize("method", censoring.METHODS)
def test_only_stockout_days_change_and_never_downwards(method):
    values, out = one_weekday([9, 6, 12, 8, 9], [2])
    result = censoring.uncensor(values, out, method, weeks=5)
    assert result[0, 20] >= 12.0  # a stockout day that sold more than the window's estimate is never lowered
    assert (result[~out] == values[~out]).all()


@pytest.mark.parametrize("method", ["median", "km"])
def test_a_window_with_no_other_sale_and_a_closed_day_keep_what_was_seen(method):
    values, out = one_weekday([np.nan, 5, np.nan, np.nan, np.nan], [1])
    result = censoring.uncensor(values, out, method, weeks=5)
    assert result[0, 13] == 5.0 and np.isnan(result[0, [6, 20, 27, 34]]).all()


def test_the_kaplan_meier_estimate_is_less_biased_than_the_median_when_stockouts_are_frequent():
    # Demand of 10 a day against a shelf that holds 6 to 14: 44% of the days stock out. The median of the days that
    # did not stock out is those where demand was low, so it falls short; the Kaplan-Meier estimate falls less short.
    rng = np.random.default_rng(20261224)
    demand = rng.poisson(10, (2000, 63)).astype(float)
    sold = np.minimum(demand, rng.integers(6, 15, demand.shape))
    out = sold < demand
    assert 0.4 < out.mean() < 0.5
    gap = {m: (demand - censoring.uncensor(sold, out, m))[out].mean() for m in censoring.METHODS}
    assert gap["km"] > 0 and gap["median"] > gap["km"] + 1


def test_the_end_of_a_window_is_the_same_whether_or_not_the_start_is_read():
    rng = np.random.default_rng(7)
    demand = rng.poisson(8, (50, 150)).astype(float)
    sold = np.minimum(demand, rng.integers(4, 12, demand.shape))
    out = sold < demand
    for method in censoring.METHODS:
        whole = censoring.uncensor(sold, out, method)[:, -21:]
        assert np.array_equal(censoring.uncensor_tail(sold, out, method, 21), whole)


def test_only_the_poisson_estimate_reads_demand_above_a_shelf_that_never_changed():
    # Demand of 10 a day against a shelf that always holds 9: the days that sold 9 are the days that stocked out or
    # sold exactly 9, so no sale in any window is above 9. The two estimators that read the sales alone stay at 9.
    rng = np.random.default_rng(20261224)
    demand = rng.poisson(10, (500, 224)).astype(float)
    sold = np.minimum(demand, 9)
    out = demand > 9
    raised = {m: censoring.uncensor(sold, out, m, weeks=31)[out].mean() for m in censoring.METHODS}
    assert raised["median"] == raised["km"] == 9.0
    # A stockout day means demand above 9. A Poisson of 10 averages 10 P(D >= 9) / P(D >= 10) = 12.31 there; the
    # 31-week window leaves the fitted mean close enough to 10 (a 9-week window overshoots, 12.9, from few days).
    assert 12.2 < raised["poisson"] < 12.6
