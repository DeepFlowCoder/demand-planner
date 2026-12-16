"""Where do the models miss? Moran's I and LISA of the per-store error, against the generator's hidden field.

Each store is held out in a store-grouped cross-fit of the daily area model, so its error is an out-of-store
forecast of the last 26 weeks. The error is the forecast minus the true demand over those weeks, as a share of
the true demand: positive means the model over-forecasts the store.
"""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd
from scipy import stats
from shapely.geometry import shape
from shapely.strtree import STRtree

from .fit import FEATURES, FOLDS, SEED, fit_lightgbm, store_folds
from .frames import WINDOW_DAYS, Chain, feature_frame

PERMUTATIONS = 9999
ALPHA = 0.05
TOLERANCE_DEG = 0.0015  # about 160 m: simplifying each polygon on its own opens gaps between neighbours
CLUSTERS = {1: "HH", 2: "LH", 3: "LL", 4: "HL"}
VARIANTS = ("lightgbm-no-area", "lightgbm-area")


def neighbours(geojson: Path, key: str) -> tuple[list[str], dict[str, list[str]]]:
    """Contiguity of the polygons: two are neighbours when they touch once each is widened by the tolerance."""
    features = json.loads(geojson.read_text())["features"]
    ids = [f["properties"][key] for f in features]
    polygons = [shape(f["geometry"]) for f in features]
    tree = STRtree(polygons)
    graph = {
        ids[i]: sorted(ids[j] for j in tree.query(polygons[i].buffer(TOLERANCE_DEG), predicate="intersects") if j != i)
        for i in range(len(polygons))
    }
    return ids, graph


def weights(graph: dict[str, list[str]], order: list[str]):
    from libpysal.weights import W

    w = W({k: graph.get(k, []) for k in order}, id_order=order)
    w.transform = "r"
    return w


def moran(error: np.ndarray, w) -> dict:
    from esda import Moran

    np.random.seed(SEED)  # esda's Moran draws its permutations from numpy's global generator
    result = Moran(error, w, permutations=PERMUTATIONS)
    return {
        "I": round(float(result.I), 4),
        "expected_I": round(float(result.EI), 4),
        "p_value": round(float(result.p_sim), 4),
        "z": round(float(result.z_sim), 3),
    }


def lisa(error: np.ndarray, w) -> pd.DataFrame:
    from esda import Moran_Local

    local = Moran_Local(error, w, permutations=PERMUTATIONS, seed=SEED, n_jobs=1)
    significant = local.p_sim < ALPHA
    return pd.DataFrame(
        {
            "local_i": local.Is.round(4),
            "p_value": local.p_sim.round(4),
            "cluster": [CLUSTERS[q] if s else "ns" for q, s in zip(local.q, significant, strict=True)],
        }
    )


def cross_fit(chain: Chain) -> pd.DataFrame:
    """Forecast and true demand summed over the window per store, for each variant, from held-out fits."""
    last = len(chain.dates)
    first = last - WINDOW_DAYS
    d, s, p = np.nonzero(np.isfinite(chain.sold[first:last]))
    features = feature_frame(chain, first + d, s, p)
    target = chain.sold[first:last][d, s, p]
    true = chain.demand[first:last][d, s, p]
    n = len(chain.stores)
    fold = store_folds(n)
    out = {"true_units": np.bincount(s, weights=true, minlength=n)}
    for variant in VARIANTS:
        columns = FEATURES[variant]
        predicted = np.zeros(len(target))
        for k in range(FOLDS):
            held = fold[s] == k
            model, _ = fit_lightgbm(features[~held], target[~held], columns)
            predicted[held] = model.predict(features.loc[held, columns])
        out[variant] = np.bincount(s, weights=predicted, minlength=n)
    return pd.DataFrame(out, index=chain.stores["store_id"])


def manager_outcomes(public: Path, chain: Chain) -> pd.DataFrame:
    """What the current ordering cost each store over the window: lost margin on unmet demand and wasted stock."""
    last = len(chain.dates)
    first = last - WINDOW_DAYS
    products = chain.products.set_index("product_id")
    daily = pd.read_parquet(
        public / "daily.parquet",
        columns=["store_id", "product_id", "waste_units"],
        filters=[[("date", ">=", chain.dates[first])]],
    )
    unit = products.loc[daily["product_id"]]
    waste = daily["waste_units"].to_numpy() * unit["unit_cost"].to_numpy()
    out = pd.DataFrame({"store_id": daily["store_id"].to_numpy(), "waste_mxn": waste})
    sold = chain.sold[first:last]
    unmet = np.nan_to_num(chain.demand[first:last] - sold) * (products["unit_price"] - products["unit_cost"]).to_numpy()
    lost = pd.Series(unmet.sum(axis=(0, 2)), index=chain.stores["store_id"], name="lost_mxn")
    return pd.concat([lost, out.groupby("store_id")["waste_mxn"].sum()], axis=1).round(2)


def coincidence(error: np.ndarray, hidden: np.ndarray, local: pd.DataFrame, hidden_local: pd.DataFrame) -> dict:
    """How closely the error follows the hidden field. A hidden effect the model cannot see leaves the opposite
    sign in its error: demand above the model's forecast where the field is high."""
    log_field = np.log(hidden)
    pearson = stats.pearsonr(error, log_field)
    spearman = stats.spearmanr(error, log_field)
    flagged = local["cluster"].isin(["HH", "LL"]).to_numpy()
    both = flagged & hidden_local["cluster"].isin(["HH", "LL"]).to_numpy()
    mirrored = {"HH": "LL", "LL": "HH"}
    return {
        "pearson": round(float(pearson.statistic), 4),
        "pearson_p_value": round(float(pearson.pvalue), 4),
        "spearman": round(float(spearman.statistic), 4),
        "stores_in_significant_error_clusters": int(flagged.sum()),
        "of_those_with_the_opposite_sign_to_the_hidden_field": int(
            (np.sign(error[flagged]) == -np.sign(log_field[flagged])).sum()
        ),
        "stores_significant_in_both": int(both.sum()),
        "of_those_with_mirrored_cluster": int(
            sum(
                mirrored.get(a) == b for a, b in zip(local["cluster"][both], hidden_local["cluster"][both], strict=True)
            )
        ),
    }


def run(public: Path, truth: Path, chain: Chain, areas: Path, boroughs: Path) -> dict:
    order = chain.stores["store_id"].tolist()
    ids, graph = neighbours(areas, "store_id")
    assert set(ids) == set(order), "the areas file must hold one polygon per store"
    w = weights(graph, order)
    fits = cross_fit(chain)
    hidden = pd.read_csv(truth / "zone_effects.csv").set_index("store_id").loc[order, "hidden_field"].to_numpy()
    error = {v: (fits[v] / fits["true_units"] - 1).to_numpy() for v in VARIANTS}
    hidden_signal = np.log(hidden)
    hidden_local = lisa(hidden_signal, w)
    rng = np.random.default_rng(SEED)
    out = {
        "schema_version": 1,
        "window_days": WINDOW_DAYS,
        "cross_fit_folds": FOLDS,
        "permutations": PERMUTATIONS,
        "error": "forecast minus true demand over the window, as a share of true demand; stores held out by fold",
        "weights": {
            "areas": {
                "stores": len(order),
                "contiguity": f"polygons touching within {TOLERANCE_DEG} degrees, row-standardised",
                "mean_neighbours": round(float(np.mean(list(w.cardinalities.values()))), 2),
                "islands": len(w.islands),
            }
        },
        "moran": {v: moran(error[v], w) for v in VARIANTS},
        "moran_shuffled_control": {v: moran(rng.permutation(error[v]), w) for v in VARIANTS},
        "hidden_field": {"moran": moran(hidden_signal, w)},
    }
    local = {v: lisa(error[v], w) for v in VARIANTS}
    for v in VARIANTS:
        out["hidden_field"][v] = coincidence(error[v], hidden, local[v], hidden_local)
    stores = chain.stores
    outcomes = manager_outcomes(public, chain)
    out["areas"] = [
        {
            "store_id": sid,
            "alcaldia": stores["alcaldia"][i],
            "error": {v: round(float(error[v][i]), 4) for v in VARIANTS},
            "true_units": round(float(fits["true_units"].iloc[i]), 2),
            "forecast_units": {v: round(float(fits[v].iloc[i]), 2) for v in VARIANTS},
            "lisa": {
                v: {k: local[v][k][i].item() if k != "cluster" else local[v][k][i] for k in local[v]} for v in VARIANTS
            },
            "hidden_field": round(float(hidden[i]), 4),
            **outcomes.loc[sid].to_dict(),
        }
        for i, sid in enumerate(order)
    ]
    out["alcaldias"] = by_borough(chain, fits, boroughs)
    return out


def by_borough(chain: Chain, fits: pd.DataFrame, boroughs: Path) -> dict:
    """The same statistics with each borough as the unit: pooled error and contiguity of the borough polygons."""
    stores = chain.stores
    key = stores["cvegeo_manzana"].str[:5].to_numpy()
    ids, graph = neighbours(boroughs, "cvegeo")
    names = dict(zip(key, stores["alcaldia"], strict=True))
    order = sorted(set(key))
    w = weights(graph, order)
    pooled = fits.groupby(key).sum()
    error = {v: (pooled[v] / pooled["true_units"] - 1).loc[order].to_numpy() for v in VARIANTS}
    local = {v: lisa(error[v], w) for v in VARIANTS}
    return {
        "units": len(order),
        "moran": {v: moran(error[v], w) for v in VARIANTS},
        "rows": [
            {
                "cvegeo": k,
                "alcaldia": names[k],
                "stores": int((key == k).sum()),
                "error": {v: round(float(error[v][i]), 4) for v in VARIANTS},
                "lisa": {
                    v: {c: local[v][c][i].item() if c != "cluster" else local[v][c][i] for c in local[v]}
                    for v in VARIANTS
                },
            }
            for i, k in enumerate(order)
        ],
    }
