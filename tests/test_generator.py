"""Generator. Intent (project brief): a fixed-seed generator with stockouts, waste and truth."""

import numpy as np
import pandas as pd
import pytest

from demand_planner.data import generate
from demand_planner.data import simulate as simulate_module
from demand_planner.data.calendar import event_flags
from demand_planner.data.catalog import CATEGORIES, SUPPLIERS, build_catalog
from demand_planner.data.simulate import Config, simulate, zone_effects


def test_same_seed_gives_identical_tables_and_another_seed_does_not(tables):
    stores = generate.load_stores()
    again = generate.build(Config(), stores)
    for name in ("daily", "truth_demand", "products"):
        assert generate.content_hash(again[name]) == generate.content_hash(tables[name])
    other = generate.build(Config(seed=1), stores)
    assert generate.content_hash(other["daily"]) != generate.content_hash(tables["daily"])


def test_catalog_has_about_eighty_products_in_every_category(tables):
    p = tables["products"]
    assert 75 <= len(p) <= 85
    assert set(p["category"]) == set(CATEGORIES)
    assert (p["unit_price"] > p["unit_cost"]).all()
    assert (p["shelf_capacity_units"] >= p["case_size"]).all()


def test_supplier_delivery_days(tables):
    # Mon=0 ... Sun=6: bread and dairy daily, refrescos Mon/Wed/Fri,
    # botanas Tue/Thu/Sat, warehouse Mon/Thu.
    published = tables["suppliers"].set_index("supplier_id")["delivery_days"].to_dict()
    assert published == {"PAN": "0 1 2 3 4 5 6", "LAC": "0 1 2 3 4 5 6", "REF": "0 2 4", "BOT": "1 3 5", "ALM": "0 3"}
    sup = tables["products"].set_index("category")["supplier_id"]
    assert set(sup["pan"]) == {"PAN"} and set(sup["lacteos"]) == {"LAC"}
    assert set(sup["refrescos"]) == {"REF"} and set(sup["botanas"]) == {"BOT"}


def test_every_supplier_delivers_on_each_of_its_days(tables):
    d = tables["daily"]
    prod = tables["products"].set_index("product_id")["supplier_id"]
    opening = d["date"] == d.groupby("store_id")["date"].transform("min")
    received = d[(d["received_units"] > 0) & ~opening]
    weekdays = received.groupby(received["product_id"].map(prod))["date"].agg(lambda x: sorted(set(x.dt.day_of_week)))
    assert weekdays.to_dict() == {
        "PAN": list(range(7)),
        "LAC": list(range(7)),
        "REF": [0, 2, 4],
        "BOT": [1, 3, 5],
        "ALM": [0, 3],
    }


def test_deliveries_only_arrive_on_supplier_days(tables):
    d = tables["daily"]
    prod = tables["products"].set_index("product_id")["supplier_id"]
    received = d[d["received_units"] > 0].copy()
    received["sup"] = received["product_id"].map(prod)
    received["dow"] = received["date"].dt.day_of_week
    allowed = {r.supplier_id: set(r.delivery_days) for r in SUPPLIERS.itertuples()}
    first_day = received["date"] == received.groupby("store_id")["date"].transform("min")
    ok = [dow in allowed[s] for s, dow in zip(received["sup"], received["dow"], strict=True)]
    assert (np.array(ok) | first_day.to_numpy()).all(), "only the opening stock may arrive off-schedule"


def test_sales_never_exceed_demand_and_stockouts_hide_the_rest(tables):
    d = tables["daily"]
    t = tables["truth_demand"]
    assert (d[["store_id", "product_id", "date"]].to_numpy() == t[["store_id", "product_id", "date"]].to_numpy()).all()
    assert (d["units_sold"] <= t["true_demand"]).all()
    short = t["true_demand"] > d["units_sold"]
    assert (short == d["stockout"]).all()


def test_ordering_rule_produces_stockouts_and_waste_only_where_goods_expire(tables):
    d = tables["daily"].merge(tables["products"][["product_id", "category", "shelf_life_days"]], on="product_id")
    assert 0.02 < d["stockout"].mean() < 0.30
    assert d["waste_units"].sum() > 0
    assert (d.loc[d["shelf_life_days"] > 32, "waste_units"] == 0).all()
    assert d.groupby("category")["waste_units"].sum()["pan"] > 0


def test_stock_never_exceeds_shelf_capacity_plus_a_delivery(tables):
    d = tables["daily"].merge(tables["products"][["product_id", "shelf_capacity_units", "case_size"]], on="product_id")
    assert (d["on_hand_eod"] <= d["shelf_capacity_units"] + d["case_size"]).mean() > 0.999


def test_nothing_is_sold_before_a_store_opens(tables):
    first = tables["daily"].groupby("store_id")["date"].min()
    opened = pd.to_datetime(tables["stores"].set_index("store_id")["opened"])
    expected = opened.clip(lower=pd.Timestamp(Config().start))
    assert (first == expected.reindex(first.index)).all()


def test_zone_effect_saturates_with_population():
    base = {
        "store_id": ["a", "b", "c"],
        "pobtot": [10000.0, 10000.0 * 4, 10000.0],
        "n_abarrotes": 1,
        "n_minisuper": 0,
        "graproes": 10.0,
        "vph_autom": 1,
        "tvivhab": 4,
    }
    z = zone_effects(pd.DataFrame(base))
    # size = 2p / (p + median): median store 1.0, a 4x larger area 1.6x, not 4x.
    assert np.isclose(z.loc[1, "pan"] / z.loc[0, "pan"], 1.6, rtol=1e-6)


def test_world_cup_buen_fin_and_paydays():
    idx = pd.date_range("2026-06-10", "2026-06-25")
    f = event_flags(idx)
    assert list(idx[f["wc_match"] > 0].strftime("%m-%d")) == ["06-11", "06-18", "06-24"]
    bf = event_flags(pd.date_range("2024-11-01", "2026-11-30"))
    got = [d.strftime("%Y-%m-%d") for d in bf.index[bf["buen_fin"] > 0]]
    assert got == [f"2024-11-{d}" for d in (15, 16, 17, 18)] + [f"2025-11-{d}" for d in (14, 15, 16, 17)] + [
        f"2026-11-{d}" for d in (13, 14, 15, 16)
    ]
    pay = event_flags(pd.date_range("2025-02-01", "2025-02-28"))
    assert list(pay.index[pay["payday"] > 0].day) == [1, 15, 16, 28]


def test_manifest_matches_the_generated_tables(tables, areas, cfg, tmp_path):
    m = generate.write(
        tables,
        cfg,
        out=tmp_path / "generated",
        truth=tmp_path / "truth",
        manifest=tmp_path / "MANIFEST.json",
        provenance=areas[1],
    )
    committed = generate.MANIFEST.read_text()
    assert (tmp_path / "MANIFEST.json").read_text() == committed, "run make data and commit data/MANIFEST.json"
    assert m["files"]["generated/daily.parquet"]["rows"] == len(tables["daily"])
    assert (tmp_path / "truth" / "demand.parquet").exists()


def test_a_trade_areas_file_that_differs_from_its_provenance_is_refused(tmp_path):
    edited = tmp_path / "trade_areas.csv"
    edited.write_bytes(generate.AREAS.read_bytes().replace(b"\n", b"\r\n", 1))
    with pytest.raises(SystemExit, match="does not match"):
        generate.load_stores(edited)
    assert len(generate.load_stores()) == 100


def test_manifest_carries_the_provenance_verified_at_load_time(tables, cfg, tmp_path):
    verified = {"trade_areas_csv_sha256": "verified-at-load"}
    m = generate.write(
        tables, cfg, out=tmp_path / "g", truth=tmp_path / "t", manifest=tmp_path / "M.json", provenance=verified
    )
    assert m["trade_areas_provenance"] == verified


def test_shelf_capacity_does_not_encode_the_hidden_rate(tables):
    p = tables["products"].merge(tables["truth_product_rates"], on="product_id")
    groups = p.groupby(["category", "case_size"])
    assert (groups["shelf_capacity_units"].nunique() == 1).all()
    assert (groups["base_rate"].nunique() > 1).any()


def test_opening_stock_and_first_order_do_not_depend_on_the_hidden_rate(areas, monkeypatch):
    # Order noise is drawn after demand, so its stream moves with the rates; without it only the rule is compared.
    monkeypatch.setattr(simulate_module, "ORDER_NOISE_SD", 0.0)
    stores = areas[0].head(30)
    catalog = build_catalog(Config().seed)
    scaled = catalog.assign(base_rate=catalog["base_rate"] * 1.3)
    cfg = Config(end="2024-01-03")
    a = simulate(stores, catalog, cfg)["daily"]
    b = simulate(stores, scaled, cfg)["daily"]
    first = a["date"] == a["date"].min()
    assert (a.loc[first, "received_units"].to_numpy() == b.loc[first, "received_units"].to_numpy()).all()
    same_sales = first & (a["units_sold"].to_numpy() == b["units_sold"].to_numpy())
    assert same_sales.sum() > 100
    assert (a.loc[same_sales, "ordered_units"].to_numpy() == b.loc[same_sales, "ordered_units"].to_numpy()).all()
