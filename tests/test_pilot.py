"""The pilot. Intent (DEP-14): 50 pilot and 50 control stores drawn with a fixed seed stratified by zone and size,
a difference-in-differences estimate with a store-bootstrap interval, and a champion that changes only on a paired
95% interval."""

import numpy as np
import pandas as pd
import pytest

from demand_planner import live, pilot
from demand_planner.forecaster import CHAIN


@pytest.fixture(scope="module")
def volume(live_chain):
    tables, chain = live_chain
    _, per_store = live.before_costs(tables, chain)
    return pd.Series(per_store, index=chain.stores["store_id"])


def test_the_hundred_stores_split_fifty_fifty_inside_every_zone_and_size(live_chain, volume):
    _, chain = live_chain
    arms = pilot.assign_arms(chain.stores, volume)
    assert arms.value_counts().to_dict() == {pilot.PILOT: 50, pilot.CONTROL: 50}
    zone = chain.stores.set_index("store_id")["alcaldia"]
    size = np.where(volume >= volume.median(), "grande", "chica")
    table = pd.DataFrame({"arm": arms, "zone": zone, "size": pd.Series(size, index=volume.index)})
    split = table.groupby(["zone", "size"])["arm"].agg(lambda a: (a == pilot.PILOT).sum() - (a == pilot.CONTROL).sum())
    assert split.abs().max() <= 1


def test_arms_do_not_depend_on_row_order_and_do_on_the_seed(live_chain, volume):
    _, chain = live_chain
    arms = pilot.assign_arms(chain.stores, volume)
    shuffled = chain.stores.sample(frac=1, random_state=3)
    pd.testing.assert_series_equal(arms, pilot.assign_arms(shuffled, volume).reindex(arms.index))
    pd.testing.assert_series_equal(arms, pilot.assign_arms(chain.stores, volume))
    assert not arms.equals(pilot.assign_arms(chain.stores, volume, seed=pilot.PILOT_SEED + 1))


def test_difference_in_differences_of_a_hand_worked_pilot():
    # Both arms cost 100 a day before. Pilot stores fall by 5 each, control stores by 1: the pilot saves 4 more.
    pre = np.full(8, 100.0)
    post = np.array([95.0] * 4 + [99.0] * 4)
    out = pilot.difference_in_differences(pre, post, np.array([True] * 4 + [False] * 4))
    assert out["mxn_per_store_day"] == pytest.approx(-4.0)
    assert out["ci95"] == pytest.approx([-4.0, -4.0])  # every store in an arm moves the same: no sampling noise


def test_the_interval_is_wide_when_stores_disagree():
    pre = np.zeros(8)
    post = np.array([-10.0, 0, 0, 10] + [0.0] * 4)
    low, high = pilot.difference_in_differences(pre, post, np.array([True] * 4 + [False] * 4))["ci95"]
    assert low < 0 < high


def test_twin_saving_counts_the_stores_the_engine_helped():
    manager = np.array([10.0, 10.0, 10.0, 10.0])
    engine = np.array([8.0, 9.0, 11.0, 7.0])
    out = pilot.twin_saving(manager, engine, np.ones(4, bool))
    assert out["mxn_per_store_day"] == pytest.approx(1.25)
    assert (out["stores"], out["stores_cheaper"]) == (4, 3)


def test_the_champion_changes_only_when_the_paired_interval_excludes_zero():
    current = np.full(20, 10.0)
    steady = np.full(20, 9.0)  # cheaper on every store
    lucky = np.where(np.arange(20) == 0, -40.0, 10.5)  # a lower total, from one store alone
    winner, rows = pilot.choose_champion({"a": current, "steady": steady, "lucky": lucky}, "a")
    assert winner == "steady"
    by_name = {r["challenger"]: r for r in rows}
    assert by_name["lucky"]["saving"] > 0 and not by_name["lucky"]["wins"]
    assert pilot.choose_champion({"a": current, "lucky": lucky}, "a")[0] == "a"


def test_policy_orders_arrive_the_next_morning(live_chain):
    import copy

    from demand_planner.data.simulate import advance_day

    _, chain = live_chain
    chain = copy.deepcopy(chain)
    prod = chain.catalog.set_index("product_id")
    pan = int(np.flatnonzero(prod["supplier_id"] == "PAN")[0])
    case = int(prod["case_size"].iloc[pan])

    seen = {}

    def policy(date, sold, on_hand, stockout):
        seen["stockout"] = stockout
        grid = np.full(sold.shape, np.nan)
        grid[0, pan] = 7 * case
        return grid

    first, _ = advance_day(chain, policy=policy)
    # Intent (decision 008): the engine reads the day's public stockout flags, the same ones the history publishes.
    assert (seen["stockout"].ravel() == first["stockout"].to_numpy()).all() and seen["stockout"].any()
    second, _ = advance_day(chain)
    assert second["received_units"].to_numpy().reshape(len(chain.stores), -1)[0, pan] == 7 * case
    with pytest.raises(ValueError, match="not both"):
        advance_day(chain, pd.DataFrame({"store_id": [], "product_id": [], "date": [], "units": []}), policy)


@pytest.fixture(scope="module")
def two_nights(live_chain, monkeypatch_module):
    """Three live days run fresh and then again with the earlier grades kept; seasonal-naive stands in for AutoETS.

    Also run with every store in one arm: the observed world must then be that arm's world, and a kept grade whose
    inputs changed with the arms must be recomputed. The first live day's orders arrive on the second, so the
    worlds first part in sales on the second day and a forecast first reads that on the third.
    """
    import copy

    tables, chain = live_chain
    # AutoETS takes minutes a day; the cheap forecasters exercise the same grading and caching.
    monkeypatch_module.setattr(
        live, "GRADED", ("seasonal-naive", "stockout-aware-naive", "manager-last-week", "lightgbm", CHAIN)
    )
    monkeypatch_module.setattr(live, "CACHED", "seasonal-naive")
    through = pd.Timestamp("2026-12-03")
    fresh = live.run(tables, copy.deepcopy(chain), through)
    kept = {"days": fresh["grades"], "digests": fresh["digests"]}
    again = live.run(tables, copy.deepcopy(chain), through, cached=kept)
    everyone = {}
    for arm in (pilot.PILOT, pilot.CONTROL):
        monkeypatch_module.setattr(
            pilot, "assign_arms", lambda stores, volume, arm=arm: pd.Series(arm, index=stores["store_id"])
        )
        everyone[arm] = live.run(tables, copy.deepcopy(chain), through, cached=kept if arm == pilot.PILOT else None)
    monkeypatch_module.undo()
    return fresh, again, everyone


@pytest.fixture(scope="module")
def monkeypatch_module():
    with pytest.MonkeyPatch.context() as patch:
        yield patch


def test_the_same_night_twice_is_identical_with_or_without_kept_grades(two_nights):
    fresh, again, _ = two_nights
    assert fresh == again


def test_the_two_worlds_part_only_after_the_first_order_arrives(two_nights):
    fresh, _, _ = two_nights
    first, second, _ = fresh["days"]
    # An order placed on the first live day arrives on the second, so the worlds still agree on the first.
    assert first["twin"]["manager"] == first["twin"]["engine"]
    assert second["twin"]["manager"] != second["twin"]["engine"]
    assert second["arms"]["pilot"]["total_mxn"] > 0 and second["arms"]["control"]["total_mxn"] > 0


def test_every_keyless_forecaster_is_graded_on_every_store(two_nights, live_chain):
    fresh, _, _ = two_nights
    _, chain = live_chain
    for day in fresh["grades"].values():
        assert sorted(day) == sorted(["lightgbm", CHAIN, "manager-last-week", "seasonal-naive", "stockout-aware-naive"])
        assert all(len(losses) == len(chain.stores) for losses in day.values())


def test_a_store_in_the_pilot_arm_lives_in_the_engine_world_and_one_in_control_in_the_manager_world(two_nights):
    # Intent: pilot stores order what the engine suggests, control stores keep the manager rule.
    _, _, everyone = two_nights
    for day in everyone[pilot.PILOT]["days"]:
        assert day["arms"]["pilot"] == day["twin"]["engine"]
    for day in everyone[pilot.CONTROL]["days"]:
        assert day["arms"]["control"] == day["twin"]["manager"]


def test_a_kept_grade_is_reused_only_while_the_sales_its_forecast_read_are_unchanged(two_nights):
    # Intent: a night run twice gives the same result, so a kept grade must not outlive a change in what stores sold.
    fresh, _, everyone = two_nights
    stale = everyone[pilot.PILOT]["grades"]
    first, _, third = sorted(fresh["grades"])
    assert stale[first] == fresh["grades"][first]
    assert stale[third]["seasonal-naive"] != fresh["grades"][third]["seasonal-naive"]


def test_no_champion_switch_before_a_week_of_grades():
    # Intent: Sundays stock out far more than weekdays, so a switch needs a full week of grades, however clear.
    losses = {"a": np.full(20, 10.0), "b": np.full(20, 9.0)}
    assert pilot.choose_champion(losses, "a", graded_days=6, min_days=7)[0] == "a"
    assert pilot.choose_champion(losses, "a", graded_days=7, min_days=7)[0] == "b"
    assert pilot.choose_champion(losses, "a", graded_days=6, min_days=7)[1][0]["wins"]
