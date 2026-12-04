"""make data: generate the fictitious chain's tables with a fixed seed and write MANIFEST.json."""

from __future__ import annotations

import hashlib
import io
import json
import sys
from pathlib import Path

import pandas as pd

from .catalog import SUPPLIERS, build_catalog
from .cuts import cut_table, cutoffs
from .simulate import Config, simulate

ROOT = Path(__file__).resolve().parents[3]
OUT = ROOT / "data" / "generated"
TRUTH = ROOT / "data" / "truth"
MANIFEST = ROOT / "data" / "MANIFEST.json"
AREAS = ROOT / "geo" / "trade_areas.csv"
PROVENANCE = ROOT / "geo" / "trade_areas.provenance.json"


def content_hash(df: pd.DataFrame) -> str:
    """Hash of the values, independent of how the file is encoded.

    Floats are rounded first: exp/log differ in the last bit between macOS and Linux libm, and the
    committed manifest has to verify on both.
    """
    df = df.assign(**{c: df[c].round(9) for c in df.select_dtypes("floating")})
    h = hashlib.sha256()
    h.update(",".join(f"{c}:{t}" for c, t in df.dtypes.astype(str).items()).encode())
    h.update(pd.util.hash_pandas_object(df, index=False).to_numpy().tobytes())
    return h.hexdigest()


def load_areas(path: Path = AREAS, provenance: Path = PROVENANCE) -> tuple[pd.DataFrame, dict]:
    """Read the trade areas and the provenance that describes exactly the bytes read, or refuse the pair."""
    raw = path.read_bytes()
    record = json.loads(provenance.read_text())
    if hashlib.sha256(raw).hexdigest() != record["trade_areas_csv_sha256"]:
        raise SystemExit(f"{path.name} does not match {provenance.name}; run `make areas` and commit both")
    stores = pd.read_csv(io.BytesIO(raw), dtype={"cvegeo_manzana": str})
    return stores.sort_values("store_id").reset_index(drop=True), record


def load_stores(path: Path = AREAS, provenance: Path = PROVENANCE) -> pd.DataFrame:
    return load_areas(path, provenance)[0]


def build(cfg: Config, stores: pd.DataFrame) -> dict[str, pd.DataFrame]:
    catalog = build_catalog(cfg.seed)
    suppliers = SUPPLIERS.assign(delivery_days=SUPPLIERS["delivery_days"].map(lambda d: " ".join(map(str, d))))
    tables = simulate(stores, catalog, cfg)
    # The true base rate is a generator parameter: it lives with the truth, not in the public catalog.
    tables.update(
        stores=stores,
        products=catalog.drop(columns="base_rate"),
        truth_product_rates=catalog[["product_id", "base_rate"]],
        suppliers=suppliers,
    )
    last = tables["daily"]["date"].max()
    tables["cuts"] = cut_table(cutoffs(last))
    return tables


def write(
    tables: dict[str, pd.DataFrame],
    cfg: Config,
    out: Path = OUT,
    truth: Path = TRUTH,
    manifest: Path = MANIFEST,
    *,
    provenance: dict,
) -> dict:
    """`provenance` is the record load_areas returned for the areas the tables were built from."""
    out.mkdir(parents=True, exist_ok=True)
    truth.mkdir(parents=True, exist_ok=True)
    places = {
        "daily": out / "daily.parquet",
        "stores": out / "stores.csv",
        "products": out / "products.csv",
        "suppliers": out / "suppliers.csv",
        "cuts": out / "cuts.csv",
        "truth_demand": truth / "demand.parquet",
        "truth_zone_effects": truth / "zone_effects.csv",
        "truth_product_rates": truth / "product_rates.csv",
        "truth_calendar_effects": truth / "calendar_effects.csv",
    }
    files = {}
    for name, path in places.items():
        df = tables[name]
        if path.suffix == ".parquet":
            df.to_parquet(path, index=False)
        else:
            df.to_csv(path, index=False)
        files[f"{path.parent.name}/{path.name}"] = {
            "rows": len(df),
            "columns": list(df.columns),
            "content_sha256": content_hash(df),
        }
    daily = tables["daily"]
    m = {
        "seed": cfg.seed,
        "start": cfg.start,
        "end": cfg.end,
        "stores": len(tables["stores"]),
        "products": len(tables["products"]),
        "sales_units": int(daily["units_sold"].sum()),
        "stockout_rows": int(daily["stockout"].sum()),
        "waste_units": int(daily["waste_units"].sum()),
        "files": files,
        "fictitious": "Sales, inventory and stores are synthetic. Geography and census are INEGI data.",
        "trade_areas_provenance": provenance,
    }
    manifest.write_text(json.dumps(m, indent=2, sort_keys=True) + "\n")
    return m


def main(argv: list[str]) -> None:
    cfg = Config()
    stores, provenance = load_areas()
    tables = build(cfg, stores)
    m = write(tables, cfg, provenance=provenance)
    print(
        f"{m['stores']} stores, {m['products']} products, {len(tables['daily']):,} store-product-days; "
        f"{m['sales_units']:,} units sold, {m['stockout_rows']:,} stockout days, {m['waste_units']:,} units wasted"
    )


if __name__ == "__main__":
    main(sys.argv)
