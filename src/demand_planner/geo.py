"""INEGI geography for Mexico City: download, derived tables, store placement, area checks.

Usage: python -m demand_planner.geo
{download|prepare|stores|check [csv]|validate gpkg csv|provenance csv out|sites nearest out}
"""

from __future__ import annotations

import hashlib
import io
import json
import os
import re
import shutil
import struct
import subprocess
import sys
import urllib.request
import zipfile
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
RAW = ROOT / "data" / "raw" / "inegi"
DERIVED = ROOT / "geo" / "work"
GEO = ROOT / "geo"

# INEGI serves these files to a plain GET; a HEAD request answers with an HTML page.
SOURCES = {
    "ageb_mza_urbana_09_cpv2020_csv.zip": (
        "https://www.inegi.org.mx/contenidos/programas/ccpv/2020/datosabiertos/"
        "ageb_manzana/ageb_mza_urbana_09_cpv2020_csv.zip",
        10_000_000,
    ),
    "09_ciudaddemexico.zip": (
        "https://www.inegi.org.mx/contenidos/productos/prod_serv/contenidos/espanol/"
        "bvinegi/productos/geografia/marcogeo/889463807469/09_ciudaddemexico.zip",
        50_000_000,
    ),
    "denue_09_csv.zip": ("https://www.inegi.org.mx/contenidos/masiva/denue/denue_09_csv.zip", 20_000_000),
}
CENSUS_MEMBER = "ageb_mza_urbana_09_cpv2020/conjunto_de_datos/conjunto_de_datos_ageb_urbana_09_cpv2020.csv"
DENUE_MEMBER = "conjunto_de_datos/denue_inegi_09_.csv"
MARCO_PREFIXES = ("09m", "09a", "09ent", "09mun")
COMPETITOR_CODES = {"461110": "abarrotes", "462112": "minisuper"}
CENSUS_COLUMNS = ["POBTOT", "VIVTOT", "TVIVHAB", "GRAPROES", "VPH_AUTOM", "P_15YMAS"]

N_STORES = 100
STORE_SEED = 20261204
# Stores opened per year: 2019-2023 are the established chain, 2024-2026 give new stores.
OPENINGS_PER_YEAR = {2019: 10, 2020: 8, 2021: 10, 2022: 12, 2023: 15, 2024: 12, 2025: 18, 2026: 15}
LAST_OPENING = "2026-08-31"


def _valid_zip(path: Path, min_bytes: int) -> bool:
    if not path.exists() or path.stat().st_size < min_bytes:
        return False
    try:
        with zipfile.ZipFile(path) as z:
            return z.testzip() is None
    except zipfile.BadZipFile:
        return False


def download() -> None:
    RAW.mkdir(parents=True, exist_ok=True)
    for name, (url, min_bytes) in SOURCES.items():
        dest = RAW / name
        if _valid_zip(dest, min_bytes):
            print(f"{name}: already downloaded")
            continue
        part = dest.with_suffix(".part")
        with urllib.request.urlopen(url, timeout=120) as r, open(part, "wb") as f:
            while chunk := r.read(1 << 20):
                f.write(chunk)
        if not _valid_zip(part, min_bytes):
            part.unlink(missing_ok=True)
            raise SystemExit(f"{name}: download is not the expected zip (HTML error page or truncated)")
        part.replace(dest)
        print(f"{name}: {dest.stat().st_size:,} bytes")


def _cve_ageb(df: pd.DataFrame) -> pd.Series:
    return df["ENTIDAD"] + df["MUN"] + df["LOC"] + df["AGEB"]


def read_census(zip_path: Path | None = None) -> pd.DataFrame:
    zip_path = zip_path or RAW / "ageb_mza_urbana_09_cpv2020_csv.zip"
    with zipfile.ZipFile(zip_path) as z, z.open(CENSUS_MEMBER) as f:
        return pd.read_csv(f, dtype=str, encoding="utf-8-sig")


def census_ageb(census: pd.DataFrame) -> pd.DataFrame:
    """One row per AGEB with numeric columns; INEGI's '*' (confidential) and 'N/D' become NaN."""
    a = census[(census["MZA"] == "000") & (census["AGEB"] != "0000")].copy()
    a["CVEGEO"] = _cve_ageb(a)
    a["MUN_NAME"] = a["NOM_MUN"]
    out = a[["CVEGEO", "MUN", "MUN_NAME", *CENSUS_COLUMNS]].copy()
    for c in CENSUS_COLUMNS:
        out[c] = pd.to_numeric(out[c], errors="coerce")
    return out.reset_index(drop=True)


def census_manzana(census: pd.DataFrame) -> pd.DataFrame:
    m = census[(census["MZA"] != "000") & (census["AGEB"] != "0000")].copy()
    m["CVEGEO"] = _cve_ageb(m) + m["MZA"]
    m["POBTOT"] = pd.to_numeric(m["POBTOT"], errors="coerce")
    return m[["CVEGEO", "MUN", "NOM_MUN", "POBTOT"]].reset_index(drop=True)


def read_denue_competitors(zip_path: Path | None = None) -> pd.DataFrame:
    zip_path = zip_path or RAW / "denue_09_csv.zip"
    chunks = []
    with zipfile.ZipFile(zip_path) as z, z.open(DENUE_MEMBER) as f:
        reader = pd.read_csv(
            io.TextIOWrapper(f, encoding="latin-1"),
            dtype=str,
            usecols=["CODIGO_ACT", "CVEGEO", "CVE_AGEB", "LATITUD", "LONGITUD", "FECHA_ALTA"],
            chunksize=100_000,
        )
        for ch in reader:
            chunks.append(ch[ch["CODIGO_ACT"].isin(COMPETITOR_CODES)])
    d = pd.concat(chunks, ignore_index=True)
    d["ageb"] = d["CVEGEO"].str[:13]
    d["type"] = d["CODIGO_ACT"].map(COMPETITOR_CODES)
    d["lat"] = pd.to_numeric(d["LATITUD"])
    d["lon"] = pd.to_numeric(d["LONGITUD"])
    return d[["ageb", "type", "lat", "lon"]]


def read_dbf_column(path: Path, column: str) -> list[str]:
    """Read one text column of a dBase file; avoids a GDAL dependency for the Marco's key lists."""
    b = path.read_bytes()
    n_rows, header_len, row_len = struct.unpack("<IHH", b[4:12])
    offset, found = 1, None  # the first byte of every record is the deletion flag
    for i in range(32, header_len - 1, 32):
        name = b[i : i + 11].split(b"\0")[0].decode()
        width = b[i + 16]
        if name == column:
            found = (offset, width)
        offset += width
    if found is None:
        raise KeyError(column)
    start, width = found
    return [
        b[header_len + r * row_len + start : header_len + r * row_len + start + width].decode("latin-1").strip()
        for r in range(n_rows)
    ]


def competitor_counts(d: pd.DataFrame, ageb_keys: list[str]) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Counts per Marco 2020 AGEB (zeros included) and, apart, DENUE points whose key is not in the Marco."""
    known = d["ageb"].isin(set(ageb_keys))
    c = d[known].groupby(["ageb", "type"]).size().unstack(fill_value=0)
    c = c.reindex(index=sorted(ageb_keys), columns=list(COMPETITOR_CODES.values()), fill_value=0).fillna(0).astype(int)
    c = c.rename(columns={"abarrotes": "abarrotes_461110", "minisuper": "minisuper_462112"})
    c.index.name = "cvegeo_ageb"
    unassigned = d[~known].groupby("type").size().reindex(list(COMPETITOR_CODES.values()), fill_value=0)
    unassigned = unassigned.rename_axis("type").reset_index(name="points")
    return c.reset_index(), unassigned


def prepare() -> None:
    DERIVED.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(RAW / "09_ciudaddemexico.zip") as z:
        for info in z.infolist():
            stem = Path(info.filename).name.split(".")[0]
            if info.filename.startswith("conjunto_de_datos/") and stem in MARCO_PREFIXES:
                z.extract(info, DERIVED / "marco")
    census = read_census()
    census_ageb(census).to_csv(DERIVED / "census_ageb.csv", index=False)
    # OGR types every CSV column as text unless a .csvt says otherwise; QGIS sums need numbers.
    (DERIVED / "census_ageb.csvt").write_text('"String","String","String"' + ',"Real"' * len(CENSUS_COLUMNS) + "\n")
    census_manzana(census).to_csv(DERIVED / "census_manzana.csv", index=False)
    d = read_denue_competitors()
    d.to_csv(DERIVED / "competitors.csv", index=False)
    (DERIVED / "competitors.csvt").write_text('"String","String","Real","Real"\n')
    keys = read_dbf_column(DERIVED / "marco" / "conjunto_de_datos" / "09a.dbf", "CVEGEO")
    counts, unassigned = competitor_counts(d, keys)
    counts.to_csv(GEO / "competitors_by_ageb.csv", index=False)
    unassigned.to_csv(GEO / "competitors_unassigned.csv", index=False)
    print(
        f"census AGEB rows {len(census_ageb(census)):,}; Marco AGEBs {len(keys):,}; competitors {len(d):,}, "
        f"{int(unassigned['points'].sum()):,} not in the Marco (see geo/competitors_unassigned.csv)"
    )


def pick_stores(manzanas: pd.DataFrame, seed: int = STORE_SEED) -> pd.DataFrame:
    """Draw N_STORES distinct real blocks with probability proportional to population."""
    m = manzanas.dropna(subset=["POBTOT"])
    m = m[m["POBTOT"] > 0].sort_values("CVEGEO").reset_index(drop=True)
    rng = np.random.default_rng(seed)
    idx = rng.choice(len(m), size=N_STORES, replace=False, p=m["POBTOT"] / m["POBTOT"].sum())
    stores = m.iloc[idx].reset_index(drop=True)
    dates = []
    for year, n in OPENINGS_PER_YEAR.items():
        start = pd.Timestamp(f"{year}-01-01")
        end = min(pd.Timestamp(f"{year}-12-31"), pd.Timestamp(LAST_OPENING))
        span = (end - start).days
        dates += [start + pd.Timedelta(days=int(d)) for d in rng.integers(0, span + 1, size=n)]
    rng.shuffle(dates)
    stores = stores.assign(opened=[d.date().isoformat() for d in dates])
    stores = stores.sort_values("opened").reset_index(drop=True)
    stores.insert(0, "store_id", [f"S{i:03d}" for i in range(1, len(stores) + 1)])
    stores.insert(1, "store_name", [f"Tienda Ficticia {i:03d}" for i in range(1, len(stores) + 1)])
    return stores.rename(columns={"CVEGEO": "cvegeo_manzana", "NOM_MUN": "alcaldia"})[
        ["store_id", "store_name", "cvegeo_manzana", "alcaldia", "opened"]
    ]


def stores() -> None:
    m = pd.read_csv(DERIVED / "census_manzana.csv", dtype={"CVEGEO": str, "MUN": str})
    s = pick_stores(m)
    s.to_csv(GEO / "stores_seed.csv", index=False)
    print(s.groupby(s["opened"].str[:4]).size().to_string())


AREA_COLUMNS = [
    "store_id", "store_name", "alcaldia", "opened", "cvegeo_manzana", "x", "y", "area_km2",
    "pobtot", "tvivhab", "p_15ymas", "graproes", "vph_autom", "n_abarrotes", "n_minisuper",
]  # fmt: skip


def check_areas(path: Path | None = None) -> pd.DataFrame:
    """Validate the QGIS output: every store has an area with every census feature."""
    path = path or GEO / "trade_areas.csv"
    a = pd.read_csv(path, dtype={"cvegeo_manzana": str})
    missing = [c for c in AREA_COLUMNS if c not in a]
    if missing:
        raise SystemExit(f"trade_areas.csv lacks columns {missing}")
    seed = pd.read_csv(GEO / "stores_seed.csv", dtype=str)
    if set(a["store_id"]) != set(seed["store_id"]) or a["store_id"].duplicated().any():
        raise SystemExit("trade areas do not match one-to-one with stores_seed.csv")
    block = a.set_index("store_id")["cvegeo_manzana"]
    if not block.equals(seed.set_index("store_id")["cvegeo_manzana"].reindex(block.index)):
        raise SystemExit("a trade area names a different block than stores_seed.csv")
    if a[AREA_COLUMNS].isna().any().any():
        raise SystemExit("trade areas have empty values")
    if (a["pobtot"] <= 0).any() or (a["area_km2"] <= 0).any():
        raise SystemExit("an area has no population or no extent")
    return a


def _ogr_value(qgis_bin: str, source: Path, sql: str, name: str) -> float:
    out = subprocess.run(
        [f"{qgis_bin}/ogrinfo", "-q", "-dialect", "sqlite", "-sql", sql, str(source)],
        check=True, capture_output=True, text=True,
    ).stdout  # fmt: skip
    return float(re.search(rf"{name} \(\w+\) = ([-\d.eE+]+)", out).group(1))


def validate_geometry(gpkg: Path, csv_path: Path) -> None:
    """Areas tile the city (no gap, no spill, no overlap), are valid, and each store sits in the block of the seed."""
    check_areas(csv_path)
    qgis_bin = os.environ["QGIS_BIN"]
    marco = DERIVED / "marco" / "conjunto_de_datos"
    # Work on a copy with the city boundary added, so one query can compare the union of the areas with it.
    probe = gpkg.with_suffix(".probe.gpkg")
    shutil.copy(gpkg, probe)
    try:
        subprocess.run(
            [f"{qgis_bin}/ogr2ogr", "-update", "-append", "-f", "GPKG", str(probe), str(marco / "09ent.shp"),
             "-nln", "city", "-a_srs", "EPSG:6372"],
            check=True, capture_output=True,
        )  # fmt: skip
        union = "(SELECT ST_Union(geom) FROM trade_areas)"
        city = "(SELECT ST_Union(geom) FROM city)"
        gap = _ogr_value(
            qgis_bin,
            probe,
            f"SELECT COALESCE(ST_Area(ST_Difference({city}, {union})), 0) / 1e6 AS km2 FROM city LIMIT 1",
            "km2",
        )
        spill = _ogr_value(
            qgis_bin,
            probe,
            f"SELECT COALESCE(ST_Area(ST_Difference({union}, {city})), 0) / 1e6 AS km2 FROM city LIMIT 1",
            "km2",
        )
        overlap = _ogr_value(
            qgis_bin, probe,
            f"SELECT ((SELECT SUM(ST_Area(geom)) FROM trade_areas) - ST_Area({union})) / 1e6 AS km2 FROM city LIMIT 1",
            "km2",
        )  # fmt: skip
        city_km2 = _ogr_value(qgis_bin, probe, "SELECT SUM(ST_Area(geom)) / 1e6 AS km2 FROM city", "km2")
    finally:
        probe.unlink(missing_ok=True)
    for what, km2 in (("uncovered city", gap), ("area outside the city", spill), ("overlap between areas", overlap)):
        if abs(km2) > 0.1:
            raise SystemExit(f"trade areas have {km2:,.2f} km2 of {what} (city is {city_km2:,.1f} km2)")
    invalid = _ogr_value(qgis_bin, gpkg, "SELECT COUNT(*) AS n FROM trade_areas WHERE NOT ST_IsValid(geom)", "n")
    if invalid:
        raise SystemExit(f"{int(invalid)} trade areas have invalid geometry")
    # The block of each store comes from the seed, not from the table under test.
    seed = pd.read_csv(GEO / "stores_seed.csv", dtype=str)[["store_id", "cvegeo_manzana"]]
    a = pd.read_csv(csv_path, dtype={"cvegeo_manzana": str})[["store_id", "x", "y"]].merge(seed, on="store_id")
    points = " UNION ALL ".join(f"SELECT '{r.cvegeo_manzana}' AS k, {r.x!r} AS x, {r.y!r} AS y" for r in a.itertuples())
    inside = _ogr_value(
        qgis_bin, marco / "09m.shp",
        f'SELECT COUNT(*) AS n FROM "09m" m JOIN ({points}) p ON m.CVEGEO = p.k '
        "WHERE ST_Contains(m.geometry, MakePoint(p.x, p.y))",
        "n",
    )  # fmt: skip
    if len(a) != len(seed) or int(inside) != len(a):
        raise SystemExit(f"only {int(inside)} of {len(seed)} stores lie inside the block of the seed")
    print(
        f"geometry ok: {city_km2:,.1f} km2 tiled (gap {gap:.3f}, spill {spill:.3f}, overlap {overlap:.3f}), "
        f"{len(a)} stores inside their blocks"
    )


def provenance(csv_path: Path, out: Path | None = None) -> None:
    """Record every file that fed the areas now on disk; make geo alone never changes the committed record."""
    inputs = {
        "census_ageb.csv": DERIVED / "census_ageb.csv",
        "census_ageb.csvt": DERIVED / "census_ageb.csvt",
        "competitors.csv": DERIVED / "competitors.csv",
        "competitors.csvt": DERIVED / "competitors.csvt",
        "stores_seed.csv": GEO / "stores_seed.csv",
        "trade_areas.model3": GEO / "trade_areas.model3",
    }
    for layer in sorted((DERIVED / "marco" / "conjunto_de_datos").glob("*")):
        if layer.stem in MARCO_PREFIXES:
            inputs[f"marco/{layer.name}"] = layer
    for name in SOURCES:
        inputs[name] = RAW / name
    record = {
        "trade_areas_csv_sha256": file_sha256(csv_path),
        "inputs_sha256": {k: file_sha256(v) for k, v in sorted(inputs.items())},
    }
    (out or GEO / "trade_areas.provenance.json").write_text(json.dumps(record, indent=2, sort_keys=True) + "\n")


def file_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while chunk := f.read(1 << 20):
            h.update(chunk)
    return h.hexdigest()


SITE_COLUMNS = [
    "cvegeo_ageb", "alcaldia", "x", "y", "nearest_store", "nearest_store_m", "pobtot", "p_15ymas", "graproes",
    "tvivhab", "vph_autom", "n_abarrotes", "n_minisuper",
]  # fmt: skip


def sites(nearest_csv: Path, out_csv: Path) -> None:
    """Join census and DENUE counts onto QGIS's candidate points (one per urban AGEB) and check the table is whole."""
    points = pd.read_csv(nearest_csv, dtype={"cvegeo_ageb": str}).rename(columns={"X": "x", "Y": "y"})
    census = pd.read_csv(DERIVED / "census_ageb.csv", dtype={"CVEGEO": str})
    census.columns = [c.lower() if c != "CVEGEO" else "cvegeo_ageb" for c in census.columns]
    census = census.rename(columns={"mun_name": "alcaldia"})
    competitors = pd.read_csv(GEO / "competitors_by_ageb.csv", dtype={"cvegeo_ageb": str}).rename(
        columns={"abarrotes_461110": "n_abarrotes", "minisuper_462112": "n_minisuper"}
    )
    table = (
        points.merge(
            census[["cvegeo_ageb", "alcaldia", "pobtot", "p_15ymas", "graproes", "tvivhab", "vph_autom"]], how="left"
        )
        .merge(competitors, how="left")
        .sort_values("cvegeo_ageb")
    )
    stores = pd.read_csv(GEO / "trade_areas.csv")
    if len(table) != 2431 or table["cvegeo_ageb"].duplicated().any():
        raise SystemExit(f"expected one candidate per each of the 2,431 AGEBs, got {len(table)}")
    if table[["pobtot", "n_abarrotes", "n_minisuper", "nearest_store_m"]].isna().any().any():
        raise SystemExit("a candidate lacks census, competitor or nearest-store values")
    if not set(table["nearest_store"]) <= set(stores["store_id"]):
        raise SystemExit("a candidate's nearest store is not one of the chain's stores")
    table[SITE_COLUMNS].round({"x": 1, "y": 1, "nearest_store_m": 1}).to_csv(out_csv, index=False)
    print(f"{len(table)} candidate sites, {int(table['pobtot'].sum()):,} people")


def main(argv: list[str]) -> None:
    cmd, args = (argv[1], argv[2:]) if len(argv) > 1 else ("", [])
    if cmd in ("download", "prepare", "stores") and not args:
        {"download": download, "prepare": prepare, "stores": stores}[cmd]()
    elif cmd == "check" and len(args) <= 1:
        check_areas(Path(args[0]) if args else None)
        print("trade areas ok")
    elif cmd == "validate" and len(args) == 2:
        validate_geometry(Path(args[0]), Path(args[1]))
    elif cmd == "sites" and len(args) == 2:
        sites(Path(args[0]), Path(args[1]))
    elif cmd == "provenance" and len(args) == 2:
        provenance(Path(args[0]), Path(args[1]))
    else:
        raise SystemExit(__doc__)


if __name__ == "__main__":
    main(sys.argv)
