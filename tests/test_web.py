"""GeoJSON for the QGIS project and the regional view: simplified GeoJSON of the
stores, trade areas and boroughs, small enough for a web page."""

import json
from pathlib import Path

import pandas as pd
import pytest

pytest.importorskip("shapely")
from shapely.geometry import Point, shape  # noqa: E402

WEB = Path(__file__).parents[1] / "geo" / "web"
RESULTS = Path(__file__).parents[1] / "results"
BOROUGHS = 16
BUDGET_BYTES = {"areas.geojson": 400_000, "alcaldias.geojson": 250_000, "stores.geojson": 60_000}


def features(name):
    collection = json.loads((WEB / name).read_text())
    assert collection["type"] == "FeatureCollection"
    return collection["features"]


def test_files_are_small_enough_for_a_page():
    for name, budget in BUDGET_BYTES.items():
        assert (WEB / name).stat().st_size < budget, name


def test_one_store_point_one_area_per_store_and_sixteen_boroughs():
    seed = pd.read_csv(WEB.parent / "stores_seed.csv", dtype=str)
    for name in ("stores.geojson", "areas.geojson"):
        assert sorted(f["properties"]["store_id"] for f in features(name)) == sorted(seed["store_id"])
    assert len(features("alcaldias.geojson")) == BOROUGHS


def test_every_store_lies_in_its_own_area_and_inside_mexico_city():
    areas = {f["properties"]["store_id"]: shape(f["geometry"]) for f in features("areas.geojson")}
    for f in features("stores.geojson"):
        lon, lat = f["geometry"]["coordinates"]
        assert -99.4 < lon < -98.9 and 19.0 < lat < 19.65, f["properties"]["store_id"]
        # Simplifying to 40 m can move an edge past a store that sits on it, so a tolerance of 100 m is allowed.
        assert areas[f["properties"]["store_id"]].buffer(0.001).contains(Point(lon, lat)), f["properties"]["store_id"]


def test_areas_cover_the_borough_boundaries_they_tile():
    areas = [shape(f["geometry"]) for f in features("areas.geojson")]
    city = [shape(f["geometry"]) for f in features("alcaldias.geojson")]
    covered, total = sum(a.area for a in areas), sum(b.area for b in city)
    assert covered == pytest.approx(total, rel=0.02)


def test_properties_are_the_published_results():
    spatial = json.loads((RESULTS / "spatial.json").read_text())
    by_id = {row["store_id"]: row for row in spatial["areas"]}
    for f in features("areas.geojson"):
        row, p = by_id[f["properties"]["store_id"]], f["properties"]
        assert p["lost_mxn"] == row["lost_mxn"] and p["waste_mxn"] == row["waste_mxn"]
        assert p["lisa_area"] == row["lisa"]["lightgbm-area"]["cluster"]
        assert p["error_area"] == row["error"]["lightgbm-area"]
        assert p["true_units"] == row["true_units"]
        assert p["forecast_area"] == row["forecast_units"]["lightgbm-area"]
