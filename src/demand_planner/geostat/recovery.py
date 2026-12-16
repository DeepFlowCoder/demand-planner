"""Does the area model learn what the generator put in? Learned effect of each variable against the true one.

The effect of a variable on a store is how much its demand differs from the demand it would have with that
variable at the chain median, as a log ratio. The model's effect comes from its predictions with the store's
own area and with the variable replaced; the true effect comes from the generator's own function with the
same replacement. Both are read on ordinary weekdays of mature stores, per category.
"""

from __future__ import annotations

import dataclasses

import numpy as np
import pandas as pd

from demand_planner.data.catalog import CATEGORIES
from demand_planner.data.simulate import zone_effects, zone_reference

from .fit import FEATURES, FOLDS, SEED, fit_lightgbm, store_folds
from .frames import AGE_CAP, AREA, WINDOW_DAYS, Chain, area_features, feature_frame, training_rows

REFERENCE_WEEK = pd.date_range("2026-03-02", "2026-03-08")  # Monday to Sunday, no payday or event in it
VARIABLES = {
    "poblacion": "pobtot",
    "competidores": "n_abarrotes + n_minisuper",
    "escolaridad": "graproes",
    "autos": "vph_autom / tvivhab",
}
AREA_COLUMNS = ["pobtot", "p_15ymas", "graproes", "vph_autom", "tvivhab", "n_abarrotes", "n_minisuper", "area_km2"]


def at_median(stores: pd.DataFrame, variable: str) -> pd.DataFrame:
    """The stores with one variable set to the chain median; the others keep their own values."""
    out = stores.copy()
    if variable == "poblacion":
        out["pobtot"] = stores["pobtot"].median()
    elif variable == "competidores":
        out[["n_abarrotes", "n_minisuper"]] = stores[["n_abarrotes", "n_minisuper"]].median().to_numpy()
    elif variable == "escolaridad":
        out["graproes"] = stores["graproes"].median()
    else:
        out["vph_autom"] = (stores["vph_autom"] / stores["tvivhab"]).median() * stores["tvivhab"]
    return out


def true_effect(stores: pd.DataFrame, variable: str) -> pd.DataFrame:
    """log(effect with the store's own value / effect at the median), per store (rows) and category."""
    reference = zone_reference(stores)
    actual = zone_effects(stores, reference)[CATEGORIES]
    return np.log(actual / zone_effects(at_median(stores, variable), reference)[CATEGORIES])


def category_rates(model, chain: Chain, stores: pd.DataFrame) -> pd.DataFrame:
    """Mean predicted units per day, summed over each category's products, per store (rows) and category."""
    n_stores, n_products = len(stores), len(chain.products)
    day = np.searchsorted(chain.dates, REFERENCE_WEEK)
    flags = chain.flags.iloc[day]
    assert not flags[["payday", "buen_fin", "christmas", "wc_match", "wc_window", "closed_dip"]].any().any()
    s, p, d = np.meshgrid(np.arange(n_stores), np.arange(n_products), day, indexing="ij")
    area = area_features(stores).iloc[s.ravel()]
    rows = feature_frame(chain, d.ravel(), s.ravel(), p.ravel(), age=np.full(s.size, AGE_CAP), area=area)
    rate = model.predict(rows[FEATURES["lightgbm-area"]]).reshape(n_stores, n_products, len(day)).mean(axis=2)
    return pd.DataFrame(rate).T.groupby(chain.products["category"].to_numpy()).sum().T[CATEGORIES]


def compare(learned: np.ndarray, true: np.ndarray) -> dict:
    flat = float(np.ptp(true)) < 1e-9  # the generator gives this category no such effect
    return {
        "true_range": round(float(np.ptp(true)), 4),
        "learned_range": round(float(np.ptp(learned)), 4),
        "correlation": None if flat else round(float(np.corrcoef(learned, true)[0, 1]), 4),
        "slope": None if flat else round(float(np.polyfit(true, learned, 1)[0]), 4),
        "mean_abs_error": round(float(np.abs(learned - true).mean()), 4),
    }


def recover(chain: Chain, fitted_on: pd.DataFrame) -> dict:
    """Effects read on stores the model did not train on: each store-grouped fold is held out of its own fit.

    `fitted_on` holds the stores' areas as the model sees them; a fit that read a store's area vector on that
    store's own rows could use it as an identifier and "recover" effects that are not there."""
    last = len(chain.dates)
    seen_chain = dataclasses.replace(chain, stores=fitted_on)
    fold = store_folds(len(chain.stores))
    names = ["seen", *VARIABLES]
    rates = {name: np.zeros((len(chain.stores), len(CATEGORIES))) for name in names}
    for k in range(FOLDS):
        held = fold == k
        features, target, _ = training_rows(seen_chain, last - WINDOW_DAYS, last, np.flatnonzero(~held))
        model, _ = fit_lightgbm(features, target, FEATURES["lightgbm-area"])
        for name in names:
            stores = fitted_on if name == "seen" else at_median(fitted_on, name)
            rates[name][held] = category_rates(model, seen_chain, stores).to_numpy()[held]
    out = {}
    for name in VARIABLES:
        learned = pd.DataFrame(np.log(rates["seen"] / rates[name]), columns=CATEGORIES)
        true = true_effect(chain.stores, name)
        by_category = {c: compare(learned[c].to_numpy(), true[c].to_numpy()) for c in CATEGORIES}
        active = [v for v in by_category.values() if v["correlation"] is not None]
        out[name] = {
            "definition": VARIABLES[name],
            "by_category": by_category,
            "categories_with_true_effect": len(active),
            "mean_correlation": round(float(np.mean([v["correlation"] for v in active])), 4) if active else None,
            "mean_abs_error_all_categories": round(
                float(np.mean([v["mean_abs_error"] for v in by_category.values()])), 4
            ),
        }
    return out


def run(chain: Chain) -> dict:
    stores = chain.stores
    shuffled = stores.copy()
    order = np.random.default_rng(SEED).permutation(len(stores))
    shuffled[AREA_COLUMNS] = stores[AREA_COLUMNS].iloc[order].to_numpy()
    return {
        "schema_version": 1,
        "window_days": WINDOW_DAYS,
        "stores": len(stores),
        "area_features": AREA,
        "effect": "log ratio of demand with the store's own value against the chain median, on held-out stores",
        "variables": recover(chain, stores),
        "control_shuffled_areas": recover(chain, shuffled),
    }
