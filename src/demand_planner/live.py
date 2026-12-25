"""The chain keeps living as a pilot: each night the fictitious chain advances one day under two rules at once.

The same chain, with the same customers every day, runs twice: in one world every store orders by the manager's
rule, in the other every store orders what the engine suggests. Fifty stores (the pilot) are read from the engine's
world and the other fifty (the control) from the manager's, which is what a real pilot would observe. The two worlds
together are the twin truth: what the engine really saves, to set beside what the pilot's estimate says.
Each night also grades every keyless forecaster's forecast of the day before and moves the champion only on a paired
95% interval. make live replays every live day since the history ended, so a nightly run needs no state beyond the
seed; the only thing it keeps from the last run is AutoETS's grade of days already scored, which costs minutes a day.
"""

from __future__ import annotations

import argparse
import copy
import hashlib
import json
from pathlib import Path

import numpy as np
import pandas as pd

from demand_planner import pilot
from demand_planner.bench.models import CORE, GLOBAL_WINDOW, H, autoets, finalize, last_week, uncensor
from demand_planner.bench.panel import QUANTILES
from demand_planner.data.catalog import LEAD_TIME_DAYS, SUPPLIERS, build_catalog
from demand_planner.data.generate import ROOT, load_stores
from demand_planner.data.simulate import Chain, Config, advance_day, simulate_chain
from demand_planner.forecaster import CHAIN, LIGHTGBM, ChainForecaster
from demand_planner.orders import HOLDING_RATE_PER_DAY, horizons
from demand_planner.tool.engine import line_arrays, load_levels, suggest_lines

OUTPUT = ROOT / "results" / "live.json"
PAGE_ORDERS = ROOT / "results" / "live_orders.json"
SERVICE = ROOT / "results" / "service_levels.json"
WINDOW = GLOBAL_WINDOW  # the forecaster trains on a year of history
RECENT = 21  # a series is forecast only if it sold on each of its last RECENT days
LOW, MEDIAN, HIGH = (QUANTILES.index(q) for q in (0.10, 0.50, 0.90))
PRE_WEEKS = 13  # the weeks before the first live day that the difference-in-differences compares against
GRADED = (*CORE, CHAIN)  # every forecaster that needs no key; AutoETS is the one worth caching
CACHED = "autoets"
CHAMPION_MIN_DAYS = 7  # a full week of grades first: Sundays stock out far more often than weekdays
GRADE_VERSION = 2  # bump when what a grade means changes, so old grades are not reused
BENCH_WINDOW = 84  # the window the benchmark gives the naive forecasters and AutoETS


def score(preds: np.ndarray, sold: np.ndarray, true_demand: np.ndarray) -> dict[str, float]:
    """One day's forecast of every series against what the store sold and what customers wanted.

    Sales are censored by stockouts, so the error against true demand is the one that shows whether the model
    learned the chain or only the manager's shelves.
    """
    median = preds[:, MEDIAN]
    inside = (sold >= preds[:, LOW]) & (sold <= preds[:, HIGH])
    return {
        "series": int(len(sold)),
        "units_sold": int(sold.sum()),
        "units_demanded": int(true_demand.sum()),
        "wape_sales": float(np.abs(median - sold).sum() / sold.sum()),
        "wape_demand": float(np.abs(median - true_demand).sum() / true_demand.sum()),
        "bias_demand": float((median - true_demand).sum() / true_demand.sum()),
        "coverage_80": float(inside.mean()),
    }


def history_window(chain: Chain, daily: pd.DataFrame, column: str = "units_sold", fill: float = np.nan) -> np.ndarray:
    """`column` per series over the history's last WINDOW days, `fill` where the store was closed."""
    n_s, n_p = len(chain.stores), len(chain.catalog)
    days = pd.date_range(end=chain.last, periods=WINDOW)
    recent = daily[daily["date"].isin(days)]
    s = pd.Index(chain.stores["store_id"]).get_indexer(recent["store_id"])
    p = pd.Index(chain.catalog["product_id"]).get_indexer(recent["product_id"])
    window = np.full((WINDOW, n_s, n_p), fill)
    window[days.get_indexer(recent["date"]), s, p] = recent[column].to_numpy()
    return window.reshape(WINDOW, -1)


def slide(window: np.ndarray, day: np.ndarray) -> np.ndarray:
    return np.vstack([window[1:], day.astype(window.dtype)[None, :]])


def eligible_series(window: np.ndarray) -> np.ndarray:
    return np.isfinite(window.T[:, -RECENT:]).all(axis=1)


def forecast(
    name: str, window: np.ndarray, stockouts: np.ndarray, eligible: np.ndarray, cutoff, lightgbm: dict
) -> np.ndarray:
    """(eligible series, 7, quantiles) from `name`, the way the benchmark gives each its window.

    `lightgbm` holds the chain's two LightGBMs by name: the plain contender and the one that trains uncensored.
    """
    values = window.T[eligible]
    if name in lightgbm:
        return lightgbm[name](values, cutoff, stockouts.T[eligible])
    if name == "autoets":
        recent = values[:, -BENCH_WINDOW:]
        return finalize(autoets(recent, np.arange(len(recent)), cutoff, jobs=4), len(recent), name)
    if name == "stockout-aware-naive":
        flags = stockouts.T[eligible][:, -28:]
        return finalize(last_week(uncensor(values[:, -28:], flags), calibrated=True), len(values), name)
    return finalize(last_week(values[:, -BENCH_WINDOW:], calibrated=name == "seasonal-naive"), len(values), name)


def pinball_pesos(preds: np.ndarray, demand: np.ndarray, margin: np.ndarray) -> np.ndarray:
    """Each series' day-ahead quantile loss, in pesos of margin per unit of error (mean over the quantiles)."""
    q = np.array(QUANTILES)
    d = demand[:, None] - preds[:, 0, :]
    return np.maximum(q * d, (q - 1) * d).mean(axis=1) * margin


def costs_by_store(daily: pd.DataFrame, true_demand: np.ndarray, catalog: pd.DataFrame, n_stores: int) -> np.ndarray:
    """(3, stores): margin lost to stockouts, waste at cost and holding, in pesos, summed over the day's products."""
    price, cost = catalog["unit_price"].to_numpy(), catalog["unit_cost"].to_numpy()
    shape = (n_stores, len(catalog))
    sold = daily["units_sold"].to_numpy().reshape(shape)
    lost = (true_demand.reshape(shape) - sold) * (price - cost)
    waste = daily["waste_units"].to_numpy().reshape(shape) * cost
    holding = daily["on_hand_eod"].to_numpy().reshape(shape) * cost * HOLDING_RATE_PER_DAY
    return np.stack([lost.sum(axis=1), waste.sum(axis=1), holding.sum(axis=1)])


def before_costs(tables: dict[str, pd.DataFrame], chain: Chain) -> tuple[np.ndarray, np.ndarray]:
    """(days, stores) cost in pesos and (stores,) units sold per day, over the PRE_WEEKS weeks before the live days."""
    days = pd.date_range(end=chain.last, periods=PRE_WEEKS * 7)
    daily = tables["daily"]
    keep = daily["date"].isin(days).to_numpy()
    d, t = daily[keep], tables["truth_demand"][keep]
    if not (d[["store_id", "product_id", "date"]].to_numpy() == t[["store_id", "product_id", "date"]].to_numpy()).all():
        raise ValueError("the history's sales and demand rows do not line up")
    s = pd.Index(chain.stores["store_id"]).get_indexer(d["store_id"])
    p = pd.Index(chain.catalog["product_id"]).get_indexer(d["product_id"])
    price, cost = chain.catalog["unit_price"].to_numpy()[p], chain.catalog["unit_cost"].to_numpy()[p]
    total = (
        (t["true_demand"].to_numpy() - d["units_sold"].to_numpy()) * (price - cost)
        + d["waste_units"].to_numpy() * cost
        + d["on_hand_eod"].to_numpy() * cost * HOLDING_RATE_PER_DAY
    )
    cell = days.get_indexer(d["date"]) * len(chain.stores) + s
    size = len(days) * len(chain.stores)
    grid = np.bincount(cell, weights=total, minlength=size).reshape(len(days), -1)
    units = np.bincount(s, weights=d["units_sold"].to_numpy(), minlength=len(chain.stores)) / len(days)
    return grid, units


class Engine:
    """The order the engine suggests, placed every evening in its world with the forecaster the chain adopted."""

    def __init__(self, chain: Chain, window: np.ndarray, stockouts: np.ndarray) -> None:
        self.catalog, self.window, self.stockouts = chain.catalog, window, stockouts
        self.n_stores = len(chain.stores)
        self.forecaster = ChainForecaster()
        self.levels = load_levels(SERVICE if SERVICE.exists() else None, chain.catalog)
        self.days = {r.supplier_id: tuple(r.delivery_days) for r in SUPPLIERS.itertuples()}

    def schedule(self, weekday: int) -> tuple[np.ndarray, np.ndarray]:
        pairs = [horizons(weekday, self.days[s], LEAD_TIME_DAYS) for s in self.catalog["supplier_id"]]
        return np.array([p[0] for p in pairs]), np.array([p[1] for p in pairs])

    def lines(self, preds: np.ndarray, on_hand: np.ndarray, date: pd.Timestamp) -> list[pd.DataFrame]:
        """One table of order lines per store from (stores * products, 7, quantiles) forecasts and the stock left."""
        n_p = len(self.catalog)
        horizon, orderable = self.schedule(date.day_of_week)
        return [
            suggest_lines(
                self.catalog,
                preds[s * n_p : (s + 1) * n_p],
                horizon,
                orderable,
                on_hand[s].astype(int),
                np.zeros(n_p, int),
                self.levels,
            )
            for s in range(self.n_stores)
        ]

    def __call__(self, date: pd.Timestamp, sold: np.ndarray, on_hand: np.ndarray, stockout: np.ndarray) -> np.ndarray:
        self.window = slide(self.window, sold.ravel())
        self.stockouts = slide(self.stockouts, stockout.ravel())
        eligible = eligible_series(self.window)
        preds = np.zeros((len(eligible), H, len(QUANTILES)), dtype=np.float32)
        preds[eligible] = self.forecaster(self.window.T[eligible], date, self.stockouts.T[eligible])
        units = np.stack([t["units"].to_numpy(float) for t in self.lines(preds, on_hand, date)])
        # A series that did not sell on each of its last days has no forecast: the manager's rule keeps it.
        return np.where(eligible.reshape(units.shape), units, np.nan)


def window_digest(sold: np.ndarray, stockouts: np.ndarray) -> str:
    """What a forecast made now would read: the observed sales and stockout windows."""
    return hashlib.sha256(sold.tobytes() + stockouts.tobytes()).hexdigest()[:16]


def prior_grades(path: Path, store_ids: list[str], seed: int) -> dict[str, dict]:
    """The kept grades `run` may reuse: {"days": {date: {forecaster: losses}}, "digests": {date: digest}}.

    A grade is reused only when the observed windows its forecast read are the same now (see `run`), so a change to
    the engine, the arms, an orders file or the simulator that alters what stores sold discards it.
    """
    empty = {"days": {}, "digests": {}}
    if not path.exists():
        return empty
    record = json.loads(path.read_text())
    grades = record.get("grades", {})
    if record.get("seed") != seed or (grades.get("version"), grades.get("stores")) != (GRADE_VERSION, store_ids):
        return empty
    return {"days": grades.get("days", {}), "digests": grades.get("digests", {})}


def round2(values) -> list[float]:
    return [round(float(v), 2) for v in values]


def arm_costs(costs: np.ndarray, mask: np.ndarray) -> dict[str, float]:
    lost, waste, holding = (round(float(x), 2) for x in costs[:, mask].sum(axis=1))
    return {"lost_mxn": lost, "waste_mxn": waste, "holding_mxn": holding, "total_mxn": round(lost + waste + holding, 2)}


def run(
    tables: dict[str, pd.DataFrame],
    chain: Chain,
    through: pd.Timestamp,
    orders: pd.DataFrame | None = None,
    cached: dict[str, dict] | None = None,
    page_orders: dict | None = None,
) -> dict:
    """Advance both worlds to `through`; each day grade the day-before forecasts and compare the arms.

    `cached` holds grades of earlier nights by date with the digest of the windows each read; only AutoETS's are
    reused, and only when today's digest for that date is the same. `page_orders`, when given, is
    filled with the order lines the champion suggests for tonight.
    """
    cached = cached or {"days": {}, "digests": {}}
    stores, catalog = chain.stores, chain.catalog
    ids = stores["store_id"].tolist()
    n_s, n_p = len(ids), len(catalog)
    before, volume = before_costs(tables, chain)
    arms = pilot.assign_arms(stores, pd.Series(volume, index=ids))
    is_pilot = (arms == pilot.PILOT).to_numpy()
    pilot_series = np.repeat(is_pilot, n_p)
    store_of = np.repeat(np.arange(n_s), n_p)
    margin = (catalog["unit_price"] - catalog["unit_cost"]).to_numpy()[None, :].repeat(n_s, 0).ravel()

    manager, engine_world = chain, copy.deepcopy(chain)
    daily = tables["daily"]
    sold_window = history_window(chain, daily)
    out_window = history_window(chain, daily, "stockout", 0).astype(bool)
    engine = Engine(engine_world, sold_window.copy(), out_window.copy())
    observed = {LIGHTGBM: ChainForecaster(None), CHAIN: ChainForecaster()}

    champion, graded = CHAIN, np.zeros((len(GRADED), n_s))
    names = list(GRADED)
    days, grades, switches = [], {}, []
    comparison: list[dict] = []
    post = {k: np.zeros(n_s) for k in ("observed", "manager", "engine")}
    pending: dict[str, np.ndarray] = {}
    eligible = eligible_series(sold_window)

    def make(name: str, cutoff: pd.Timestamp) -> np.ndarray:
        return forecast(name, sold_window, out_window, eligible, cutoff, observed)

    def kept(tomorrow: str) -> bool:
        return cached["digests"].get(tomorrow) == window_digest(sold_window, out_window) and tomorrow in cached["days"]

    nightly = {name: None for name in names}
    digests: dict[str, str] = {}
    digest = window_digest(sold_window, out_window)
    if chain.last < through:
        for name in names:
            if name != CACHED or not kept(str((manager.last + pd.Timedelta(days=1)).date())):
                nightly[name] = make(name, manager.last)
    while manager.last < through:
        day_m, truth = advance_day(manager, orders)
        day_e, _ = advance_day(engine_world, policy=engine)
        date = str(manager.last.date())
        demand = truth["true_demand"].to_numpy(float)
        pick = lambda m, e: np.where(pilot_series, e, m)  # noqa: E731
        sold = pick(day_m["units_sold"].to_numpy(float), day_e["units_sold"].to_numpy(float))
        pending, nightly = nightly, {}
        digests[date] = digest
        cost_m = costs_by_store(day_m, demand, catalog, n_s)
        cost_e = costs_by_store(day_e, demand, catalog, n_s)
        cost_o = np.where(is_pilot[None, :], cost_e, cost_m)
        for key, c in (("observed", cost_o), ("manager", cost_m), ("engine", cost_e)):
            post[key] += c.sum(axis=0)

        losses = {}
        for name in names:
            if pending[name] is None:
                losses[name] = np.array(cached["days"][date][name])
                continue
            loss = pinball_pesos(pending[name], demand[eligible], margin[eligible])
            losses[name] = np.round(np.bincount(store_of[eligible], weights=loss, minlength=n_s), 2)
        grades[date] = {name: round2(losses[name]) for name in names}
        graded += np.stack([losses[name] for name in names])
        record = {"date": date, **score(pending[CHAIN][:, 0], sold[eligible], demand[eligible])}
        record["arms"] = {"pilot": arm_costs(cost_o, is_pilot), "control": arm_costs(cost_o, ~is_pilot)}
        record["twin"] = {
            "manager": arm_costs(cost_m, np.ones(n_s, bool)),
            "engine": arm_costs(cost_e, np.ones(n_s, bool)),
        }
        before_champion = champion
        challengers = dict(zip(names, graded, strict=True))
        champion, comparison = pilot.choose_champion(challengers, champion, len(days) + 1, CHAMPION_MIN_DAYS)
        record["champion"] = champion
        if champion != before_champion:
            switches.append({"date": date, "from": before_champion, "to": champion})
        days.append(record)

        sold_window = slide(sold_window, sold)
        out_window = slide(out_window, pick(day_m["stockout"].to_numpy(), day_e["stockout"].to_numpy()))
        eligible = eligible_series(sold_window)
        digest = window_digest(sold_window, out_window)
        last_day = manager.last >= through
        for name in names:
            tomorrow = str((manager.last + pd.Timedelta(days=1)).date())
            skip = (name != champion) if last_day else (name == CACHED and kept(tomorrow))
            nightly[name] = None if skip else make(name, manager.last)

    result = {
        "days": days,
        "grades": grades,
        "digests": digests,
        "champion": champion,
        "switches": switches,
        "comparison": comparison,
    }
    if days and is_pilot.any() and not is_pilot.all():
        n = len(days)
        mean = {k: v / n for k, v in post.items()}
        pre = before.mean(axis=0)
        result["pilot"] = {
            "arms": {a: [i for i, m in zip(ids, arms == a, strict=True) if m] for a in (pilot.PILOT, pilot.CONTROL)},
            "did": pilot.difference_in_differences(pre, mean["observed"], is_pilot),
            "twin_pilot_stores": pilot.twin_saving(mean["manager"], mean["engine"], is_pilot),
            "twin_all_stores": pilot.twin_saving(mean["manager"], mean["engine"], np.ones(n_s, bool)),
            "before": [
                {"date": str(d.date()), "pilot": float(r[is_pilot].mean()), "control": float(r[~is_pilot].mean())}
                for d, r in zip(
                    pd.date_range(end=manager.last - pd.Timedelta(days=n), periods=len(before)), before, strict=True
                )
            ],
        }
    if page_orders is not None and days:
        suggest = nightly[champion]
        preds = np.zeros((len(eligible), H, len(QUANTILES)), dtype=np.float32)
        preds[eligible] = suggest
        on_hand = np.where(
            is_pilot[:, None],
            day_e["on_hand_eod"].to_numpy().reshape(n_s, n_p),
            day_m["on_hand_eod"].to_numpy().reshape(n_s, n_p),
        )
        rule = day_m["ordered_units"].to_numpy().reshape(n_s, n_p)
        tables_ = engine.lines(preds, on_hand, manager.last)
        page_orders.update(
            {
                "date": str(manager.last.date()),
                "forecaster": champion,
                "stores": {
                    sid: {**line_arrays(t), "D": None, "ru": rule[s].astype(int).tolist()}
                    for s, (sid, t) in enumerate(zip(ids, tables_, strict=True))
                },
            }
        )
    return result


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--through", default=str(pd.Timestamp.now("UTC").date()), help="last day to simulate")
    parser.add_argument("--orders", type=Path, help="CSV of manager orders: store_id, product_id, date, units")
    parser.add_argument("--output", type=Path, default=OUTPUT)
    parser.add_argument("--page-orders", type=Path, default=PAGE_ORDERS)
    parser.add_argument("--fresh", action="store_true", help="ignore the grades kept from earlier nights")
    args = parser.parse_args(argv)
    cfg = Config()
    catalog = build_catalog(cfg.seed)
    stores = load_stores()
    tables, chain = simulate_chain(stores, catalog, cfg)
    orders = pd.read_csv(args.orders) if args.orders else None
    cached = None if args.fresh else prior_grades(args.output, stores["store_id"].tolist(), cfg.seed)
    page: dict = {}
    result = run(tables, chain, pd.Timestamp(args.through), orders, cached, page)
    days = result["days"]
    record = {
        "seed": cfg.seed,
        "history_end": cfg.end,
        "forecaster": CHAIN,
        "pilot_seed": pilot.PILOT_SEED,
        **result,
    }
    record["grades"] = {
        "version": GRADE_VERSION,
        "stores": stores["store_id"].tolist(),
        "digests": record.pop("digests"),
        "days": record["grades"],
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(record, indent=1) + "\n")
    if page:
        args.page_orders.write_text(json.dumps(page, separators=(",", ":")) + "\n")
    print(
        f"{len(days)} live days after {cfg.end}"
        + (f"; last {days[-1]['date']}, champion {result['champion']}" if days else "")
    )


if __name__ == "__main__":
    main()
