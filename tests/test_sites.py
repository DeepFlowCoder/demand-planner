"""Where to open store 101. Intent: recommend a site for the next store of the chain with QGIS-measured
candidates, counting what the new store takes from the stores around it (the sites piece of the suggested-order tool).

The chain is the real one on the real candidates: one point per urban AGEB of Mexico City."""

from pathlib import Path

import numpy as np
import pandas as pd
import pytest

pytest.importorskip("scipy")

from demand_planner.geostat import sites  # noqa: E402
from demand_planner.geostat.frames import build_chain  # noqa: E402

CANDIDATES = Path(__file__).parents[1] / "geo" / "sites_candidates.csv"
RESULTS = Path(__file__).parents[1] / "results" / "sites.json"


@pytest.fixture(scope="module")
def candidates():
    return pd.read_csv(CANDIDATES, dtype={"cvegeo_ageb": str})


@pytest.fixture(scope="module")
def chain(tables):
    stores, daily = tables["stores"], tables["daily"]
    return build_chain(stores, tables["products"], tables["suppliers"], daily, tables["truth_demand"])


@pytest.fixture(scope="module")
def result(tables, chain, candidates):
    margin = sites.margin_per_unit(tables["products"], tables["daily"])
    rates = sites.chain_rates(tables["truth_product_rates"], tables["products"])
    return sites.run(chain, candidates, margin, rates)


def test_candidates_cover_every_urban_ageb_once(candidates):
    assert len(candidates) == 2431
    assert candidates["cvegeo_ageb"].is_unique
    assert candidates["pobtot"].sum() == 9_138_524  # Censo 2020, urban AGEBs of Mexico City


def test_a_site_claims_the_agebs_nearer_to_it_than_to_their_store_and_charges_those_stores_for_their_residents(
    chain, candidates
):
    site = 1200
    takeover = sites.Takeover(candidates, chain.stores)
    xy, store_xy = candidates[["x", "y"]].to_numpy(), chain.stores[["x", "y"]].to_numpy()
    pop = candidates["pobtot"].to_numpy(float)
    owner = [int(np.argmin(np.hypot(*(store_xy - point).T))) for point in xy]
    claimed = [np.hypot(*(xy[i] - xy[site])) < np.hypot(*(store_xy[owner[i]] - xy[i])) for i in range(len(xy))]
    expected = np.zeros(len(chain.stores))
    for j in range(len(chain.stores)):
        held = sum(pop[i] for i in range(len(xy)) if owner[i] == j)
        taken = sum(pop[i] for i in range(len(xy)) if owner[i] == j and claimed[i])
        expected[j] = taken / held
    assert np.allclose(takeover.share[site], expected)
    assert takeover.area["pobtot"].iloc[site] == sum(pop[i] for i in range(len(xy)) if claimed[i])


def test_the_charge_for_cannibalization_is_each_neighbours_sales_times_the_share_taken(chain, candidates):
    takeover = sites.Takeover(candidates, chain.stores)
    flat = lambda area, xy: np.full(len(xy), 100.0)  # noqa: E731
    scores = sites.score_sites(takeover, candidates, flat)
    charge = 100.0 * takeover.share.sum(axis=1)
    assert np.allclose(scores["cannibalized_units"], charge)
    assert np.allclose(scores["net_units"], 100.0 - charge)
    # A site that takes half of a neighbour's residents must cost more than one that takes a tenth.
    assert charge.max() > 2 * np.median(charge) > 0


def test_the_sales_model_ranks_stores_it_never_saw(chain):
    units, steady = sites.mature_units(chain)
    truth, _ = sites.mature_units(chain, demand=True)
    check = sites.cross_validate(chain, units, truth, steady)
    # A log-linear fit on the same variables scored 0.46 here; saturating shapes lift it above 0.8.
    assert check["spearman_with_true_demand"] > 0.8
    assert check["mean_abs_pct_error_of_sales"] < 0.2


def test_the_model_never_prices_an_area_outside_what_the_stores_span(chain, result):
    record, scores = result
    units, steady = sites.mature_units(chain)
    model = sites.fit_sales(chain, steady, units)
    takeover = sites.Takeover(pd.read_csv(CANDIDATES, dtype={"cvegeo_ageb": str}), chain.stores)
    outside = ~model.supported(takeover.area)
    assert outside.any()
    assert not scores.loc[outside, "eligible"].any()
    assert record["eligible"] == int(scores["eligible"].sum()) < record["candidates"]


def test_the_shortlist_is_ordered_apart_and_eligible(result, candidates):
    record, scores = result
    shortlist = record["shortlist"]
    assert [s["rank"] for s in shortlist] == list(range(1, 11))
    assert [s["net_units_day"] for s in shortlist] == sorted((s["net_units_day"] for s in shortlist), reverse=True)
    assert record["recommended"] == {k: v for k, v in shortlist[0].items() if k != "rank"}
    for s in shortlist:
        assert s["nearest_store_m"] >= sites.MIN_STORE_DISTANCE_M
        assert s["taken_from_neighbours_units_day"] > 0
    points = np.array([[s["x"], s["y"]] for s in shortlist])
    gaps = np.hypot(*(points[:, None] - points[None]).transpose(2, 0, 1))
    assert gaps[np.triu_indices(10, 1)].min() >= sites.SEPARATION_M
    assert (scores["rank"] > 0).sum() == 10 and scores.loc[scores["rank"] > 0, "eligible"].all()


def test_counting_cannibalization_agrees_better_with_the_generators_true_effects(result):
    record, _ = result
    against = record["against_generator"]
    ignoring = against["ignoring_cannibalization"]
    assert against["spearman_over_eligible_sites"] > 0.9
    assert against["spearman_over_eligible_sites"] > ignoring["spearman_over_eligible_sites"] + 0.2
    assert against["pick_share_of_best"] > 0.7
    assert against["pick_true_rank"] <= 0.02 * record["eligible"]


def test_the_recommendation_is_stable_to_the_neighbour_correction(result):
    record, _ = result
    ranks = [row["rank_of_recommended"] for row in record["sensitivity"]]
    assert max(ranks) <= 5


def test_the_committed_result_is_what_the_code_gives(result):
    import json

    record, _ = result
    committed = json.loads(RESULTS.read_text())
    assert record["recommended"]["cvegeo_ageb"] == committed["recommended"]["cvegeo_ageb"]
    assert record["recommended"]["net_units_day"] == pytest.approx(committed["recommended"]["net_units_day"], abs=0.1)
