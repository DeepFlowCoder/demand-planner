"""The manager web's files: what a day's order may see, and what 'what happened' reads."""

import json
import shutil
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from demand_planner.tool.export import LINE_FIELDS, export, replay_days
from fixtures.bench_chain import bench_chain


@pytest.fixture(scope="module")
def chain_dir(tmp_path_factory):
    path = tmp_path_factory.mktemp("tool-chain")
    bench_chain(path)
    return path


def run(chain_dir, public, out):
    export(public, chain_dir / "truth", Path("geo/web"), out, openings=False)
    return out


def test_a_days_order_ignores_sales_after_that_evening(chain_dir, tmp_path):
    """Changing every sale after the first replay day cannot change that day's suggestion or shelf."""
    public = chain_dir / "generated"
    base = run(chain_dir, public, tmp_path / "base")
    # The fixture is short, so the first day worth testing is the first with any store that has 28 days of history.
    first = min(d for p in (base / "stores").glob("*.json") for d in json.loads(p.read_text())["days"])
    altered = tmp_path / "altered"
    shutil.copytree(public, altered)
    daily = pd.read_parquet(altered / "daily.parquet")
    later = daily["date"] > pd.Timestamp(first)
    daily.loc[later, "units_sold"] = daily.loc[later, "units_sold"] * 3 + 7
    daily.to_parquet(altered / "daily.parquet", index=False)
    other = run(chain_dir, altered, tmp_path / "other")
    checked = 0
    for path in sorted((base / "stores").glob("*.json")):
        a = json.loads(path.read_text())["days"]
        b = json.loads((other / "stores" / path.name).read_text())["days"]
        if first in a:
            checked += 1
            assert a[first]["su"] == b[first]["su"] and a[first]["md"] == b[first]["md"]
            assert a[first]["oh"] == b[first]["oh"]
    assert checked > 0


def test_what_happened_is_the_true_demand_of_the_covered_days(chain_dir, tmp_path):
    """For one store, product and day the stored demand equals the truth table summed over the protected days."""
    out = run(chain_dir, chain_dir / "generated", tmp_path / "out")
    index = json.loads((out / "index.json").read_text())
    truth = pd.read_parquet(chain_dir / "truth" / "demand.parquet")
    store = next(p.stem for p in (out / "stores").glob("*.json") if json.loads(p.read_text())["days"])
    days = json.loads((out / "stores" / f"{store}.json").read_text())["days"]
    date = sorted(days)[-1]
    payload = days[date]
    for position in (0, 30, 60):
        h = payload["h"][position]
        pid = index["products"][position]["id"]
        covered = pd.date_range(pd.Timestamp(date) + pd.Timedelta(days=1), periods=h)
        rows = truth[(truth["store_id"] == store) & (truth["product_id"] == pid) & truth["date"].isin(covered)]
        assert len(rows) == h
        assert payload["D"][position] == rows["true_demand"].sum()
    assert set(LINE_FIELDS) <= set(payload) and len(payload["su"]) == len(index["products"])
    assert np.all(np.array(payload["su"]) % np.array([p["case"] for p in index["products"]]) == 0)


def test_replay_window_is_thirteen_weeks_ending_a_week_before_the_data(chain_dir):
    from demand_planner.geostat.frames import load_chain

    chain = load_chain(chain_dir / "generated", chain_dir / "truth")
    days = replay_days(chain)
    assert len(days) == 91 and days[-1] == len(chain.dates) - 8


def test_the_export_uses_each_products_level_from_the_service_file(chain_dir, tmp_path):
    """A product set to the 50th percentile orders for the median demand (its service demand equals its median);
    the index tells the web both the product's level and its category's."""
    public = chain_dir / "generated"
    products = pd.read_csv(public / "products.csv")
    levels = {pid: {"level": 0.5 if i % 2 == 0 else 0.9} for i, pid in enumerate(products["product_id"])}
    service = tmp_path / "service.json"
    service.write_text(json.dumps({"products": levels}))
    out = tmp_path / "out"
    export(public, chain_dir / "truth", Path("geo/web"), out, openings=False, service=service)
    index = json.loads((out / "index.json").read_text())
    assert [p["level"] for p in index["products"][:3]] == [0.5, 0.9, 0.5]
    assert index["products"][0]["category_level"] == 0.95  # the first product is a soft drink
    store = next(p for p in (out / "stores").glob("*.json") if json.loads(p.read_text())["days"])
    payload = sorted(json.loads(store.read_text())["days"].items())[-1][1]
    for i in range(0, len(products), 2):
        assert payload["sd"][i] == payload["md"][i]
    assert any(payload["sd"][i] > payload["md"][i] for i in range(1, len(products), 2))


def test_the_latest_live_day_joins_each_store_and_the_page_gets_the_record_without_grades(tmp_path):
    # Intent (DEP-14): Pedido del día opens on the latest live day, whose demand is not known yet.
    import json

    from demand_planner.tool.export import add_live

    live = tmp_path / "results"
    live.mkdir()
    line = {"su": [3], "D": None, "ru": [2]}
    (live / "live_orders.json").write_text(
        json.dumps({"date": "2026-12-22", "forecaster": "autoets", "stores": {"S001": line}})
    )
    (live / "live.json").write_text(
        json.dumps({"days": [1], "grades": {"days": {"2026-12-01": {}}}, "champion": "autoets"})
    )
    days, index = {"S001": {"2026-11-23": {"su": [1]}}}, {}
    add_live(days, index, live, tmp_path / "data")
    assert days["S001"]["2026-12-22"] == line and "2026-11-23" in days["S001"]
    assert (index["live_date"], index["live_forecaster"]) == ("2026-12-22", "autoets")
    assert json.loads((tmp_path / "data" / "live.json").read_text()) == {"days": [1], "champion": "autoets"}
