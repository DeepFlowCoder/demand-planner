"""Geostatistics of the fictitious chain. Intent: the first order of new stores (forecast of their first four
weeks, with an interval), what the area model recovers of the true effects, and where its error clusters."""

import dataclasses
import json
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

pytest.importorskip("lightgbm")
pytest.importorskip("esda")

from demand_planner.bench.panel import QUANTILES  # noqa: E402
from demand_planner.data.catalog import CATEGORIES  # noqa: E402
from demand_planner.geostat import new_stores, recovery, spatial  # noqa: E402
from demand_planner.geostat.fit import SEED, dispersion, quantiles  # noqa: E402
from demand_planner.geostat.frames import build_chain  # noqa: E402


def chain_of(tables, store_ids=None):
    daily, truth, stores = tables["daily"], tables["truth_demand"], tables["stores"]
    if store_ids is not None:
        stores = stores[stores["store_id"].isin(store_ids)]
        daily, truth = (t[t["store_id"].isin(store_ids)] for t in (daily, truth))
    return build_chain(stores, tables["products"], tables["suppliers"], daily, truth)


@pytest.fixture(scope="module")
def chain(tables):
    return chain_of(tables)


@pytest.fixture(scope="module")
def small(tables):
    """The first new store of 2025 with the stores that were open before it, and nothing else."""
    stores = tables["stores"]
    first_new = stores[stores["opened"] >= new_stores.FIRST_OPENING].sort_values("opened").iloc[0]["store_id"]
    peers = stores[stores["opened"] < new_stores.FIRST_OPENING].head(24)["store_id"]
    return chain_of(tables, {first_new, *peers})


def test_new_stores_are_the_33_that_open_in_2025_and_2026(chain):
    ids = chain.stores["store_id"].iloc[new_stores.new_store_index(chain)]
    opened = chain.stores.set_index("store_id").loc[ids, "opened"]
    assert len(ids) == 18 + 15
    assert opened.min() >= "2025-01-01" and opened.max() <= "2026-08-31"


def test_forecast_of_a_new_store_ignores_sales_from_its_cutoff_on_and_reads_the_ones_before(small):
    store = new_stores.new_store_index(small)[0]
    cut = new_stores.cutoff_index(small, store)
    assert cut <= small.open_idx[store]
    baseline, _ = new_stores.forecast_group(small, cut, [store])

    def forecast_after(change):
        sold = small.sold.copy()
        change(sold)
        # The true demand is evaluation only: a forecast that read it would fail here.
        return new_stores.forecast_group(dataclasses.replace(small, sold=sold, demand=None), cut, [store])[0]

    later = forecast_after(lambda sold: sold.__setitem__(slice(cut, None), sold[cut:] * 3))
    earlier = forecast_after(lambda sold: sold.__setitem__(slice(cut - 30, cut), sold[cut - 30 : cut] * 3))
    for method in new_stores.METHODS:
        assert np.array_equal(baseline[method][store][0], later[method][store][0]), method
    assert not np.array_equal(baseline["similar-stores"][store][0], earlier["similar-stores"][store][0])
    assert not np.array_equal(baseline["lightgbm-no-area"][store][0], earlier["lightgbm-no-area"][store][0])


def test_template_opening_stock_is_what_the_generator_delivered_on_opening_day(tables, chain):
    daily = tables["daily"]
    store = new_stores.new_store_index(chain)[0]
    row = chain.stores.iloc[store]
    received = daily[(daily["store_id"] == row["store_id"]) & (daily["date"] == pd.Timestamp(row["opened"]))]
    received = received.set_index("product_id")["received_units"].reindex(chain.products["product_id"])
    assert (new_stores.opening_stock(chain).sum(axis=1) == received.to_numpy()).all()


def test_perfect_forecast_loses_less_margin_than_never_ordering(chain):
    store = new_stores.new_store_index(chain)[0]
    first = chain.open_idx[store]
    true = chain.demand[first : first + new_stores.DAYS + new_stores.HORIZON, store, :].T
    oracle = np.broadcast_to(true[..., None], (*true.shape, len(QUANTILES)))
    never = np.zeros_like(oracle)
    ordered = new_stores.replay_first_weeks(chain, store, oracle)["lost_mxn"].sum()
    only_template = new_stores.replay_first_weeks(chain, store, never)["lost_mxn"].sum()
    assert ordered < only_template


def test_dispersion_recovers_the_overdispersion_of_negative_binomial_counts():
    rng = np.random.default_rng(7)
    mean = rng.uniform(1, 12, 200_000)
    phi = 0.3
    counts = rng.negative_binomial(1 / phi, (1 / phi) / (1 / phi + mean))
    assert dispersion(counts, mean) == pytest.approx(phi, rel=0.1)


def test_quantiles_of_a_poisson_like_demand_are_ordered_and_bracket_its_mean():
    q = quantiles(np.array([2.0, 10.0]), 0.05)
    assert (np.diff(q, axis=-1) >= 0).all()
    assert (q[:, 0] <= [2, 10]).all() and (q[:, -1] >= [2, 10]).all()


def test_verdict_calls_an_interval_that_excludes_zero_a_help_or_a_harm():
    ci = {
        "wape": {"ci95": [-0.05, -0.01]},
        "lost_mxn": {"ci95": [100.0, 400.0]},
        "waste_mxn": {"ci95": [-30.0, 20.0]},
        "total_mxn": {"ci95": [-9.0, -1.0]},
    }
    assert new_stores.verdict(ci) == {
        "wape": "helps",
        "lost_mxn": "hurts",
        "waste_mxn": "no clear difference",
        "total_mxn": "helps",
    }


def test_summary_interval_resamples_whole_stores():
    # Two stores with exactly known sums: the point value is their total and every resample is a mix of them.
    sums = np.array([[10.0, 4.0, 100.0, 5.0, 1.0, 1.0], [30.0, -2.0, 100.0, 15.0, 3.0, 1.0]])
    draws = np.array([[0, 0], [0, 1], [1, 1], [1, 0]])
    summary, _ = new_stores.summarize(sums, draws)
    assert summary["wape"]["value"] == pytest.approx(40 / 200)
    assert summary["total_mxn"]["value"] == pytest.approx(26.0)
    assert summary["total_mxn"]["ci95"][0] >= 14 and summary["total_mxn"]["ci95"][1] <= 38


def test_true_effects_follow_the_generator_structure(chain):
    stores = chain.stores
    above = (stores["pobtot"] > stores["pobtot"].median()).to_numpy()
    size = recovery.true_effect(stores, "poblacion")
    assert (size.loc[above] > 0).all().all() and (size.loc[~above] < 0).all().all()
    cars = recovery.true_effect(stores, "autos")
    drinks_and_snacks = {"refrescos", "agua", "botanas"}
    assert all(np.ptp(cars[c]) > 0.01 for c in drinks_and_snacks)
    assert all(np.ptp(cars[c]) == 0 for c in set(CATEGORIES) - drinks_and_snacks)


def test_compare_reads_a_perfect_match_and_a_category_without_effect():
    true = np.array([-0.2, 0.0, 0.1, 0.3])
    perfect = recovery.compare(true.copy(), true)
    assert (perfect["correlation"], perfect["slope"], perfect["mean_abs_error"]) == (1.0, 1.0, 0.0)
    flat = recovery.compare(np.array([0.1, -0.1, 0.0, 0.2]), np.zeros(4))
    assert flat["correlation"] is None and flat["mean_abs_error"] == 0.1


def test_moran_flags_a_smooth_field_and_not_a_shuffled_one(chain):
    ids, graph = spatial.neighbours(Path("geo/web/areas.geojson"), "store_id")
    order = chain.stores["store_id"].tolist()
    w = spatial.weights(graph, order)
    x = chain.stores["x"].to_numpy()
    smooth = spatial.moran(x, w)
    shuffled = spatial.moran(np.random.default_rng(3).permutation(x), w)
    assert smooth["I"] > 0.5 and smooth["p_value"] < 0.001
    assert abs(shuffled["I"]) < 0.25 and shuffled["p_value"] > 0.01
    east = spatial.lisa(x, w)
    assert east.loc[chain.stores["x"].idxmax(), "cluster"] == "HH"


def test_coincidence_reads_an_error_that_mirrors_the_hidden_field():
    hidden = np.exp(np.array([-0.3, -0.2, 0.2, 0.3]))
    error = np.array([0.1, 0.05, -0.05, -0.1])
    flagged = pd.DataFrame({"cluster": ["HH", "ns", "ns", "LL"]})
    mirror = pd.DataFrame({"cluster": ["LL", "ns", "ns", "HH"]})
    out = spatial.coincidence(error, hidden, flagged, mirror)
    assert out["pearson"] < -0.95
    assert out["stores_in_significant_error_clusters"] == 2
    assert out["of_those_with_the_opposite_sign_to_the_hidden_field"] == 2
    assert out["stores_significant_in_both"] == 2 and out["of_those_with_mirrored_cluster"] == 2


def test_neighbours_ignore_polygons_whose_boxes_overlap_but_do_not_touch(tmp_path):
    def square(x, y):
        return {"type": "Polygon", "coordinates": [[[x, y], [x + 1, y], [x + 1, y + 1], [x, y + 1], [x, y]]]}

    # b shares an edge with a; the corner square lies in the triangle's bounding box but 1.4 degrees from it.
    triangle = {"type": "Polygon", "coordinates": [[[10, 10], [14, 10], [10, 14], [10, 10]]]}
    far_corner = square(13, 13)
    features = [
        {"type": "Feature", "properties": {"id": k}, "geometry": g}
        for k, g in {"a": square(0, 0), "b": square(1, 0), "tri": triangle, "corner": far_corner}.items()
    ]
    path = tmp_path / "p.geojson"
    path.write_text(json.dumps({"type": "FeatureCollection", "features": features}))
    _, graph = spatial.neighbours(path, "id")
    assert graph["a"] == ["b"] and graph["b"] == ["a"]
    assert graph["tri"] == [] and graph["corner"] == []


def test_recovery_of_a_variable_does_not_survive_shuffling_the_areas(chain):
    shuffled = chain.stores.copy()
    order = np.random.default_rng(SEED).permutation(len(shuffled))
    shuffled[recovery.AREA_COLUMNS] = chain.stores[recovery.AREA_COLUMNS].iloc[order].to_numpy()
    real = recovery.recover(chain, chain.stores)["competidores"]["mean_correlation"]
    control = recovery.recover(chain, shuffled)["competidores"]["mean_correlation"]
    assert real > 0.5
    assert abs(control) < 0.25
