"""Where to open store 101: what a store on each AGEB would sell, net of the sales it takes from its neighbours.

A store on a candidate point claims every AGEB that lies closer to it than to the store that serves it today:
the same Voronoi rule as the chain's trade areas. The claimed AGEBs are its trade area, priced by a sales model
fitted on the 100 stores. The same residents were buying from a neighbour, so each neighbour is charged its own
sales times the share of its residents the new store claims. A site ranks by its units minus that charge.

The sales model is fitted on what the stores sold; the generator's true demand only judges it. The generator has
no cannibalization event, so the charge is a stated assumption (customers move to the nearer store), not
something any data here confirms.
"""

from __future__ import annotations

from collections.abc import Callable

import numpy as np
import pandas as pd
from scipy import stats
from scipy.optimize import least_squares
from scipy.spatial.distance import cdist

from demand_planner.data.catalog import CATEGORIES
from demand_planner.data.simulate import zone_effects, zone_reference

from .fit import FOLDS, store_folds
from .frames import AGE_CAP, WINDOW_DAYS, Chain

BANDWIDTH_M = 3000.0  # stores this far apart share most of their unexplained sales
SHRINK = 1.0  # weight of "no neighbours" against the stores around: a site far from all of them gets no correction
MIN_STORE_DISTANCE_M = 400.0  # a candidate nearer than this to an existing store is not a new site
SEPARATION_M = 1500.0  # the shortlist keeps one site per neighbourhood
SHORTLIST = 10
DAYS_PER_YEAR = 365  # the chain sells every day
SUMS = [
    "pobtot",
    "p_15ymas",
    "grade",
    "vph_autom",
    "tvivhab",
    "n_abarrotes",
    "n_minisuper",
]  # grade: schooling x adults


def area_terms(area) -> tuple[np.ndarray, ...]:
    """Population, competitors of both kinds, schooling and cars per home of areas given by column."""

    def get(column: str) -> np.ndarray:
        return np.asarray(area[column], float)

    return get("pobtot"), get("n_abarrotes") + get("n_minisuper"), get("graproes"), get("vph_autom") / get("tvivhab")


class Sales:
    """Daily units of a store from its area: log units = a + log(p / (p + p0)) - log(1 + k / k0) + schooling + cars.

    Population saturates and competitors take a share, so an area twice as large does not sell twice as much and
    an area full of competitors sells less. A Gaussian-kernel average of the neighbouring stores' residuals then
    corrects what the variables miss and nearby stores share. A log-linear fit on the same variables ranked
    held-out stores much worse (README)."""

    BOUNDS = ([-10, 6, 1, -1, -3], [20, 16, 10, 1, 3])  # log a, log p0, log k0, schooling, cars

    def __init__(self, stores: pd.DataFrame, units: np.ndarray, bandwidth: float = BANDWIDTH_M):
        terms, target = area_terms(stores), np.log(units)
        # The two shape parameters are poorly placed by 89 stores: start from a grid of plausible ones, keep the best.
        fits = [
            least_squares(lambda t: self.link(t, terms) - target, [6.5, p0, k0, 0, 0], bounds=self.BOUNDS)
            for p0 in (10, 11.5, 13)
            for k0 in (4, 5.5, 7)
        ]
        self.theta = min(fits, key=lambda f: f.cost).x
        self.xy, self.bandwidth = stores[["x", "y"]].to_numpy(), bandwidth
        self.residual = target - self.link(self.theta, terms)
        # Beyond what the stores span the fit only extrapolates: sites outside this box are not scored.
        self.support = np.array([[t.min(), t.max()] for t in terms])

    @staticmethod
    def link(theta: np.ndarray, terms: tuple[np.ndarray, ...]) -> np.ndarray:
        log_a, log_p0, log_k0, schooling, cars = theta
        p, k, school, car = terms
        shape = np.log(p / (p + np.exp(log_p0))) - np.log1p(k / np.exp(log_k0))
        return log_a + shape + schooling * (school - 11) + cars * (car - 0.4)

    def correction(self, xy: np.ndarray) -> np.ndarray:
        if self.bandwidth <= 0:
            return np.zeros(len(xy))
        weight = np.exp(-0.5 * (cdist(xy, self.xy) / self.bandwidth) ** 2)
        return weight @ self.residual / (weight.sum(axis=1) + SHRINK)

    def price(self, area, xy: np.ndarray) -> np.ndarray:
        """Daily units of areas given by the columns of `area` (a frame or a dict of arrays), at points `xy`."""
        return np.exp(self.link(self.theta, area_terms(area)) + self.correction(xy))

    def supported(self, area) -> np.ndarray:
        terms = np.array(area_terms(area))
        return ((terms >= self.support[:, [0]]) & (terms <= self.support[:, [1]])).all(axis=0)


def true_units(areas: pd.DataFrame, reference: tuple[float, float], rates: np.ndarray) -> np.ndarray:
    """Daily units the generator's own area effects give, before the hidden field no recommender can know."""
    effects = zone_effects(areas.assign(store_id="-"), reference)[CATEGORIES].to_numpy()
    return effects @ rates


def chain_rates(base_rates: pd.DataFrame, products: pd.DataFrame) -> np.ndarray:
    """Base daily units of each category's products together, in CATEGORIES order."""
    base = base_rates.set_index("product_id")["base_rate"]
    return base.groupby(products.set_index("product_id")["category"]).sum()[CATEGORIES].to_numpy()


def mature_units(chain: Chain, demand: bool = False) -> tuple[np.ndarray, np.ndarray]:
    """Mean daily units of each store over the last 26 weeks, and the stores old enough to be in steady state.

    The units are what sold (censored by stockouts) unless `demand`, which reads the generator's true demand."""
    last = len(chain.dates)
    cube = chain.demand if demand else chain.sold
    units = np.nansum(cube[last - WINDOW_DAYS : last], axis=(0, 2)) / WINDOW_DAYS
    steady = chain.mature_at_start | (chain.open_idx <= last - WINDOW_DAYS - AGE_CAP)
    return units, np.flatnonzero(steady)


class Takeover:
    """What a store on each candidate point claims: its own area, and the share of each neighbour's residents."""

    def __init__(self, candidates: pd.DataFrame, stores: pd.DataFrame):
        points = candidates[["x", "y"]].to_numpy()
        to_store = cdist(points, stores[["x", "y"]].to_numpy())
        owner, nearest = to_store.argmin(axis=1), to_store.min(axis=1)
        claims = cdist(points, points) < nearest[:, None]  # [AGEB, candidate]: closer to a store there than to its own
        # INEGI hides schooling and cars of AGEBs with a handful of people; they weigh nothing.
        values = np.nan_to_num(
            np.column_stack(
                [
                    candidates["pobtot"],
                    candidates["p_15ymas"],
                    candidates["graproes"] * candidates["p_15ymas"],
                    candidates["vph_autom"],
                    candidates["tvivhab"],
                    candidates["n_abarrotes"],
                    candidates["n_minisuper"],
                ]
            ).astype(float)  # fmt: skip
        )
        claimed = dict(zip(SUMS, (claims.T @ values).T, strict=True))
        adults = claimed["p_15ymas"]
        self.area = pd.DataFrame(
            {
                "pobtot": claimed["pobtot"],
                "graproes": np.divide(claimed["grade"], adults, out=np.zeros_like(adults), where=adults > 0),
                "vph_autom": claimed["vph_autom"],
                "tvivhab": np.maximum(claimed["tvivhab"], 1.0),
                "n_abarrotes": claimed["n_abarrotes"],
                "n_minisuper": claimed["n_minisuper"],
            }
        )
        member = np.eye(len(stores))[owner]  # [AGEB, store]
        held = member.T @ values[:, 0]
        # Share of each store's residents the new store takes; the AGEB points only say what fraction goes.
        self.share = np.divide(
            claims.T @ (values[:, [0]] * member), held, out=np.zeros((len(points), len(held))), where=held > 0
        )
        self.stores = stores


def score_sites(takeover: Takeover, candidates: pd.DataFrame, price: Callable) -> pd.DataFrame:
    """Daily units of a store on each candidate, what it takes from the neighbours, and the net, under `price`.

    `price(area, xy)` gives the daily units of areas given by column; a neighbour is priced at its own point."""
    stores = takeover.stores
    gain = price(takeover.area, candidates[["x", "y"]].to_numpy())
    lost = takeover.share @ price(stores, stores[["x", "y"]].to_numpy())
    return pd.DataFrame({"gain_units": gain, "cannibalized_units": lost, "net_units": gain - lost})


def fit_sales(chain: Chain, steady: np.ndarray, units: np.ndarray, bandwidth: float = BANDWIDTH_M) -> Sales:
    return Sales(chain.stores.iloc[steady], units[steady], bandwidth)


def cross_validate(chain: Chain, units: np.ndarray, truth: np.ndarray, steady: np.ndarray) -> dict:
    """Predict each steady store's sales from the other stores only (whole folds held out)."""
    fold = store_folds(len(units))[steady]
    predicted = np.zeros(len(steady))
    for k in range(FOLDS):
        train, held = steady[fold != k], steady[fold == k]
        model = fit_sales(chain, train, units)
        predicted[fold == k] = model.price(chain.stores.iloc[held], chain.stores[["x", "y"]].to_numpy()[held])
    return {
        "stores": int(len(steady)),
        "spearman_with_sales": round(float(stats.spearmanr(predicted, units[steady]).statistic), 4),
        "spearman_with_true_demand": round(float(stats.spearmanr(predicted, truth[steady]).statistic), 4),
        "mean_abs_pct_error_of_sales": round(float(np.mean(np.abs(predicted - units[steady]) / units[steady])), 4),
    }


def margin_per_unit(products: pd.DataFrame, daily: pd.DataFrame) -> float:
    """Average margin of a unit sold across the chain's mix, MXN."""
    units = daily.groupby("product_id")["units_sold"].sum()
    margin = (products.set_index("product_id")["unit_price"] - products.set_index("product_id")["unit_cost"]).reindex(
        units.index
    )
    return float((margin * units).sum() / units.sum())


def shortlist(scores: pd.DataFrame, candidates: pd.DataFrame) -> list[int]:
    """The best eligible sites by net units, no two within SEPARATION_M of each other."""
    order = scores.index[scores["eligible"]].to_numpy()
    order = order[np.argsort(-scores.loc[order, "net_units"].to_numpy(), kind="stable")]
    xy = candidates[["x", "y"]].to_numpy()
    chosen: list[int] = []
    for i in order:
        if all(np.hypot(*(xy[i] - xy[j])) >= SEPARATION_M for j in chosen):
            chosen.append(int(i))
        if len(chosen) == SHORTLIST:
            break
    return chosen


def versus_truth(rank_by: np.ndarray, true_net: np.ndarray, eligible: np.ndarray, pick: int) -> dict:
    """How a ranking of sites compares with the generator's own area effects on the same takeover."""
    ok = np.flatnonzero(eligible)
    best = ok[np.argmax(true_net[ok])]
    top_ranked, top_true = set(ok[np.argsort(-rank_by[ok])[:10]]), set(ok[np.argsort(-true_net[ok])[:10]])
    return {
        "spearman_over_eligible_sites": round(float(stats.spearmanr(rank_by[ok], true_net[ok]).statistic), 4),
        "top10_overlap": len(top_ranked & top_true),
        "pick_ranked_value": round(float(rank_by[pick]), 1),
        "pick_true_net_units": round(float(true_net[pick]), 1),
        "best_true_net_units": round(float(true_net[best]), 1),
        "pick_share_of_best": round(float(true_net[pick] / true_net[best]), 4),
        "pick_true_rank": int((true_net[ok] > true_net[pick]).sum()) + 1,
    }


def most_affected(takeover: Takeover, model: Sales, site: int) -> list[dict]:
    """The three stores that lose most units a day to a store at `site`."""
    stores = takeover.stores
    lost = takeover.share[site] * model.price(stores, stores[["x", "y"]].to_numpy())
    return [
        {"store_id": stores["store_id"].iloc[j], "daily_units_lost": round(float(lost[j]), 1)}
        for j in np.argsort(-lost)[:3]
    ]


def sensitivity(chain, units, steady, takeover, candidates, eligible, pick) -> list[dict]:
    """Where the recommended site ranks when the neighbours' correction is dropped or widened."""
    rows = []
    for bandwidth in (0.0, BANDWIDTH_M, 2 * BANDWIDTH_M):
        net = score_sites(takeover, candidates, fit_sales(chain, steady, units, bandwidth).price)[
            "net_units"
        ].to_numpy()
        order = np.argsort(-np.where(eligible, net, -np.inf))
        rows.append(
            {
                "bandwidth_m": bandwidth,
                "rank_of_recommended": int(np.flatnonzero(order == pick)[0]) + 1,
                "best_site": candidates["cvegeo_ageb"].iloc[order[0]],
            }
        )
    return rows


def run(chain: Chain, candidates: pd.DataFrame, margin: float, rates: np.ndarray) -> tuple[dict, pd.DataFrame]:
    """`margin` is MXN per unit sold; `rates` are the generator's base units per category, read only to judge."""
    stores = chain.stores
    units, steady = mature_units(chain)
    truth_units, _ = mature_units(chain, demand=True)
    takeover = Takeover(candidates, stores)
    model = fit_sales(chain, steady, units)
    scores = score_sites(takeover, candidates, model.price)
    scores["eligible"] = (candidates["nearest_store_m"] >= MIN_STORE_DISTANCE_M) & model.supported(takeover.area)
    scores["net_mxn_year"] = scores["net_units"] * margin * DAYS_PER_YEAR
    top = shortlist(scores, candidates)
    eligible = scores["eligible"].to_numpy()
    # What ignoring the neighbours would pick: the site whose own area sells the most.
    greedy = int(np.flatnonzero(eligible)[np.argmax(scores["gain_units"].to_numpy()[eligible])])

    reference = zone_reference(stores)
    truth_scores = score_sites(takeover, candidates, lambda area, xy: true_units(pd.DataFrame(area), reference, rates))
    true_net = truth_scores["net_units"].to_numpy()
    against = versus_truth(scores["net_units"].to_numpy(), true_net, eligible, top[0])
    against["ignoring_cannibalization"] = versus_truth(scores["gain_units"].to_numpy(), true_net, eligible, greedy)
    against["not_judged"] = "neighbours' reaction to a new store; the hidden spatial field at a new site"

    def describe(i: int) -> dict:
        row, score = candidates.iloc[i], scores.iloc[i]
        return {
            "cvegeo_ageb": row["cvegeo_ageb"],
            "alcaldia": row["alcaldia"],
            "x": row["x"],
            "y": row["y"],
            "area_population": int(takeover.area["pobtot"].iloc[i]),
            "nearest_store": row["nearest_store"],
            "nearest_store_m": round(float(row["nearest_store_m"]), 0),
            "own_units_day": round(float(score["gain_units"]), 1),
            "taken_from_neighbours_units_day": round(float(score["cannibalized_units"]), 1),
            "net_units_day": round(float(score["net_units"]), 1),
            "net_mxn_year": round(float(score["net_mxn_year"]), -2),
            "cannibalized_share": round(float(score["cannibalized_units"] / score["gain_units"]), 3),
            "most_affected_stores": most_affected(takeover, model, i),
        }

    record = {
        "schema_version": 1,
        "model": {
            "kind": "saturating population, competitor share, schooling and cars, plus neighbours' residuals",
            "bandwidth_m": BANDWIDTH_M,
            "stores_fitted": int(len(steady)),
            "margin_per_unit_mxn": round(margin, 2),
            "min_store_distance_m": MIN_STORE_DISTANCE_M,
            "supported_range": {
                name: [round(float(lo), 2), round(float(hi), 2)]
                for name, (lo, hi) in zip(
                    ("population", "competitors", "schooling", "cars_per_home"), model.support, strict=True
                )
            },
        },
        "cross_validation": cross_validate(chain, units, truth_units, steady),
        "against_generator": against,
        "candidates": int(len(candidates)),
        "eligible": int(eligible.sum()),
        "recommended": describe(top[0]),
        "shortlist": [{"rank": k + 1, **describe(i)} for k, i in enumerate(top)],
        "ignoring_cannibalization": describe(greedy),
        "sensitivity": sensitivity(chain, units, steady, takeover, candidates, eligible, top[0]),
    }
    ranked = scores.assign(rank=0)
    ranked.loc[top, "rank"] = np.arange(1, len(top) + 1)
    out = candidates[["cvegeo_ageb", "alcaldia", "x", "y"]].join(ranked)
    return record, out.round({"gain_units": 2, "cannibalized_units": 2, "net_units": 2, "net_mxn_year": -1})
