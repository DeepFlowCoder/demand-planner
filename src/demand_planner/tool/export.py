"""Precompute the manager web's data files: python -m demand_planner.tool.export --output web/data.

For every store and each of the last 13 weeks of the data it forecasts from what was sold up to that evening,
runs the order engine and stores next to each line what really happened over the days the order covers. Stores
that opened since 2025 also get their opening order, made before their first sale.
"""

from __future__ import annotations

import argparse
import json
import shutil
from pathlib import Path

import numpy as np
import pandas as pd

from demand_planner.bench.models import GLOBAL_WINDOW
from demand_planner.bench.panel import MIN_HISTORY
from demand_planner.data.catalog import REFERENCE_RATE
from demand_planner.forecaster import CHAIN, ChainForecaster
from demand_planner.geostat.frames import Chain, _cube, load_chain
from demand_planner.orders import DISPLAY_MIN, category_levels

from .engine import BINDING, LINE_FIELDS, line_arrays, load_levels, schedule, suggest_lines  # noqa: F401

WEEKS = 13
LAST_OFFSET = 7  # the last replay day is a week before the data ends, so what happened is known for every line
FORECASTER = CHAIN


def replay_days(chain: Chain) -> list[int]:
    last = len(chain.dates) - 1 - LAST_OFFSET
    return list(range(last - WEEKS * 7 + 1, last + 1))


def window_demand(demand: np.ndarray, start: int, store: int, horizon: np.ndarray) -> np.ndarray:
    """True demand of each product over the `horizon` days that start at day index `start`."""
    out = np.zeros(demand.shape[2])
    for p, h in enumerate(horizon):
        out[p] = demand[start : start + h, store, p].sum()
    return out


def day_payload(lines: pd.DataFrame, true_window: np.ndarray, rule_units: np.ndarray) -> dict:
    payload = line_arrays(lines)
    payload["D"] = true_window.astype(int).tolist()
    payload["ru"] = rule_units.astype(int).tolist()
    return payload


def build_days(
    chain: Chain, suppliers: pd.DataFrame, eod: np.ndarray, ordered: np.ndarray, levels: np.ndarray
) -> dict[str, dict]:
    """{store_id: {date: payload}} for every replay day on which the store had enough history to forecast."""
    n_products = len(chain.products)
    out: dict[str, dict] = {sid: {} for sid in chain.stores["store_id"]}
    forecaster = ChainForecaster()
    for i in replay_days(chain):
        stores = np.flatnonzero(chain.open_idx <= i - MIN_HISTORY + 1)
        if not len(stores):
            continue
        window = chain.sold[max(0, i + 1 - GLOBAL_WINDOW) : i + 1][:, stores, :]
        values = window.transpose(1, 2, 0).reshape(-1, window.shape[0])
        flags = chain.stockout[max(0, i + 1 - GLOBAL_WINDOW) : i + 1][:, stores, :].transpose(1, 2, 0)
        preds = forecaster(values, chain.dates[i], flags.reshape(len(values), -1)).reshape(
            len(stores), n_products, 7, -1
        )
        horizon, orderable = schedule(chain.products, suppliers, chain.dates[i].day_of_week)
        for k, s in enumerate(stores):
            lines = suggest_lines(
                chain.products, preds[k], horizon, orderable, eod[i, s].astype(int), np.zeros(n_products, int), levels
            )
            true_window = window_demand(chain.demand, i + 1, s, horizon)
            out[chain.stores["store_id"][s]][chain.dates[i].date().isoformat()] = day_payload(
                lines, true_window, ordered[i, s]
            )
    return out


def build_openings(chain: Chain, suppliers: pd.DataFrame, levels: np.ndarray) -> dict[str, dict]:
    """The first order of each store that opened since 2025, placed the evening before its first sale."""
    from demand_planner.geostat.fit import quantiles
    from demand_planner.geostat.new_stores import (
        HORIZON,
        TEMPLATE_DAYS,
        cutoff_index,
        forecast_group,
        new_store_index,
    )

    n_products = len(chain.products)
    case = chain.products["case_size"].to_numpy()
    reference = chain.products["category"].map(REFERENCE_RATE).to_numpy(float)
    template = np.ceil(reference * TEMPLATE_DAYS / case) * case
    stores = new_store_index(chain)
    cuts = {s: cutoff_index(chain, s) for s in stores}
    out = {}
    for cut in sorted(set(cuts.values())):
        group = [s for s in stores if cuts[s] == cut]
        forecasts, _ = forecast_group(chain, cut, group)
        for s in group:
            mean, phi = forecasts["lightgbm-area"][s]
            first = int(chain.open_idx[s])
            eve_weekday = chain.dates[first - 1].day_of_week
            horizon, _ = schedule(chain.products, suppliers, eve_weekday)
            # The opening delivery reaches every supplier's products, whatever its usual days.
            lines = suggest_lines(
                chain.products,
                quantiles(mean, phi)[:, :HORIZON],
                horizon,
                np.ones(n_products, bool),
                np.zeros(n_products, int),
                np.zeros(n_products, int),
                levels,
            )
            out[chain.stores["store_id"][s]] = {
                "date": chain.dates[first - 1].date().isoformat(),
                "opens": chain.dates[first].date().isoformat(),
                **day_payload(lines, window_demand(chain.demand, first, s, horizon), template),
            }
    return out


def index_record(chain: Chain, suppliers: pd.DataFrame, geo: dict, openings: dict, levels: np.ndarray) -> dict:
    dates = [chain.dates[i].date().isoformat() for i in replay_days(chain)]
    points = {f["properties"]["store_id"]: f["geometry"]["coordinates"] for f in geo["features"]}
    stores = chain.stores
    category = category_levels(chain.products["category"])
    return {
        "fictitious": True,
        "forecaster": FORECASTER,
        "data_end": chain.dates[-1].date().isoformat(),
        "dates": dates,
        "display_min": DISPLAY_MIN,
        "binding": list(BINDING),
        "stores": [
            {
                "id": r.store_id,
                "name": r.store_name,
                "alcaldia": r.alcaldia,
                "opened": str(r.opened),
                "lon": points[r.store_id][0],
                "lat": points[r.store_id][1],
                "opening": r.store_id in openings,
            }
            for r in stores.itertuples()
        ],
        "products": [
            {
                "id": r.product_id,
                "name": r.name,
                "category": r.category,
                "supplier": r.supplier_id,
                "case": int(r.case_size),
                "life": int(r.shelf_life_days),
                "cost": float(r.unit_cost),
                "price": float(r.unit_price),
                "capacity": int(r.shelf_capacity_units),
                "level": float(levels[i]),
                "category_level": float(category[i]),
            }
            for i, r in enumerate(chain.products.itertuples())
        ],
        "suppliers": [
            {"id": r.supplier_id, "name": r.supplier_name, "days": list(map(int, r.delivery_days.split()))}
            for r in suppliers.itertuples()
        ],
    }


def index_days(days: dict[str, dict]) -> set[str]:
    return {d for by_day in days.values() for d in by_day}


def write_json(path: Path, record: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(record, separators=(",", ":"), allow_nan=False, ensure_ascii=False))


def add_live(days: dict[str, dict], index: dict, live: Path, output: Path) -> None:
    """The latest live day's order lines join each store's days, and the pilot's record goes to the page unchanged.

    The latest live day has no `D` (what customers will want) yet, so the page shows its lines without an outcome.
    The grades of every forecaster stay in results/live.json; the page does not read them.
    """
    orders = live / "live_orders.json"
    if orders.exists():
        page = json.loads(orders.read_text())
        for sid, payload in page["stores"].items():
            days[sid][page["date"]] = payload
        index["live_date"], index["live_forecaster"] = page["date"], page["forecaster"]
    record = live / "live.json"
    if record.exists():
        trimmed = {k: v for k, v in json.loads(record.read_text()).items() if k != "grades"}
        write_json(output / "live.json", trimmed)


def export(
    public: Path,
    truth: Path,
    geo_web: Path,
    output: Path,
    *,
    openings: bool = True,
    service: Path | None = None,
    live: Path | None = None,
) -> None:
    """`service` is the per-product level file of `demand_planner.tool.service`; without it, categories' levels.

    `live` is the folder with the nightly run's results/live.json and live_orders.json; without it the page has no
    pilot and its newest day is the last replay day.
    """
    chain = load_chain(public, truth)
    suppliers = pd.read_csv(public / "suppliers.csv")
    daily = pd.read_parquet(
        public / "daily.parquet", columns=["store_id", "product_id", "date", "on_hand_eod", "ordered_units"]
    )
    s_index, p_index = pd.Index(chain.stores["store_id"]), pd.Index(chain.products["product_id"])
    eod = np.nan_to_num(_cube(daily, "on_hand_eod", chain.dates, s_index, p_index))
    ordered = np.nan_to_num(_cube(daily, "ordered_units", chain.dates, s_index, p_index))
    del daily
    levels = load_levels(service, chain.products)
    first_orders = build_openings(chain, suppliers, levels) if openings else {}
    days = build_days(chain, suppliers, eod, ordered, levels)
    if output.exists():
        shutil.rmtree(output)
    geo = json.loads((geo_web / "stores.geojson").read_text())
    index = index_record(chain, suppliers, geo, first_orders, levels)
    if live is not None:
        add_live(days, index, live, output)
    for sid, by_day in days.items():
        write_json(output / "stores" / f"{sid}.json", {"store": sid, "days": by_day, "opening": first_orders.get(sid)})
    write_json(output / "index.json", index)
    for name in ("stores", "areas", "alcaldias"):
        shutil.copy(geo_web / f"{name}.geojson", output / f"{name}.geojson")
    print(f"{len(days)} stores, {len(index_days(days))} replay days, {len(first_orders)} openings")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--public", type=Path, default=Path("data/generated"))
    parser.add_argument("--truth", type=Path, default=Path("data/truth"))
    parser.add_argument("--geo-web", type=Path, default=Path("geo/web"))
    parser.add_argument("--output", type=Path, default=Path("web/data"))
    parser.add_argument(
        "--no-openings", action="store_true", help="skip the new-store orders (needs the spatial group)"
    )
    parser.add_argument("--service", type=Path, default=Path("results/service_levels.json"))
    parser.add_argument("--live", type=Path, default=Path("results"))
    args = parser.parse_args()
    export(
        args.public, args.truth, args.geo_web, args.output, openings=not args.no_openings, service=args.service,
        live=args.live,
    )  # fmt: skip


if __name__ == "__main__":
    main()
