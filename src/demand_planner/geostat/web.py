"""Join the results onto the simplified GeoJSON that QGIS and the regional dashboard view read."""

from __future__ import annotations

import json
from pathlib import Path

import pandas as pd

AREA_PROPERTIES = ["store_name", "alcaldia", "opened", "area_km2", "pobtot", "n_abarrotes", "n_minisuper"]


def _rewrite(path: Path, properties: dict[str, dict], key: str) -> None:
    """Replace each feature's properties with its record, keeping the geometry QGIS wrote."""
    collection = json.loads(path.read_text())
    for feature in collection["features"]:
        feature["properties"] = {key: feature["properties"][key], **properties[feature["properties"][key]]}
    path.write_text(json.dumps(collection, separators=(",", ":"), ensure_ascii=False) + "\n")


def store_records(areas_csv: Path, spatial: dict, new_stores: dict) -> dict[str, dict]:
    base = pd.read_csv(areas_csv, dtype={"cvegeo_manzana": str}).set_index("store_id")
    first = {row["store_id"]: row for row in new_stores["by_store"]}
    records = {}
    for row in spatial["areas"]:
        sid = row["store_id"]
        record = {c: base.loc[sid, c].item() if c not in ("store_name", "alcaldia", "opened") else base.loc[sid, c]
                  for c in AREA_PROPERTIES}  # fmt: skip
        record.update(
            lost_mxn=row["lost_mxn"],
            waste_mxn=row["waste_mxn"],
            error_area=row["error"]["lightgbm-area"],
            true_units=row["true_units"],
            forecast_area=row["forecast_units"]["lightgbm-area"],
            error_no_area=row["error"]["lightgbm-no-area"],
            lisa_area=row["lisa"]["lightgbm-area"]["cluster"],
            lisa_no_area=row["lisa"]["lightgbm-no-area"]["cluster"],
        )
        if sid in first:
            record.update({f"first_weeks_total_mxn_{m}": first[sid][m]["lost_mxn"] + first[sid][m]["waste_mxn"]
                           + first[sid][m]["holding_mxn"] for m in new_stores["methods"]})  # fmt: skip
        records[sid] = record
    return records


def attach(web: Path, spatial_json: Path, new_stores_json: Path, areas_csv: Path) -> None:
    spatial, new_stores = json.loads(spatial_json.read_text()), json.loads(new_stores_json.read_text())
    records = store_records(areas_csv, spatial, new_stores)
    _rewrite(web / "areas.geojson", records, "store_id")
    _rewrite(web / "stores.geojson", records, "store_id")
    boroughs = {
        row["cvegeo"]: {
            "alcaldia": row["alcaldia"],
            "stores": row["stores"],
            "error_area": row["error"]["lightgbm-area"],
            "lisa_area": row["lisa"]["lightgbm-area"]["cluster"],
        }
        for row in spatial["alcaldias"]["rows"]
    }
    _rewrite(web / "alcaldias.geojson", boroughs, "cvegeo")
    print(f"attached results to {len(records)} areas, {len(records)} stores and {len(boroughs)} boroughs")
