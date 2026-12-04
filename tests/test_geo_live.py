"""Checks against the downloaded INEGI files (make geo first, then make test-geo)."""

import csv
import io
import zipfile

import pandas as pd
import pytest

from demand_planner import geo

pytestmark = pytest.mark.geo


@pytest.fixture(scope="module")
def keys():
    return geo.read_dbf_column(geo.DERIVED / "marco" / "conjunto_de_datos" / "09a.dbf", "CVEGEO")


def test_marco_has_2431_urban_agebs(keys):
    assert len(keys) == 2431 and len(set(keys)) == 2431


def _raw_denue_counts_by_class():
    """Count the two SCIAN classes straight from the DENUE zip, without the code under test."""
    counts = {"461110": 0, "462112": 0}
    with zipfile.ZipFile(geo.RAW / "denue_09_csv.zip") as z, z.open(geo.DENUE_MEMBER) as f:
        for row in csv.DictReader(io.TextIOWrapper(f, encoding="latin-1")):
            if row["CODIGO_ACT"] in counts:
                counts[row["CODIGO_ACT"]] += 1
    return counts


def test_both_denue_classes_are_read_and_counted_or_reported_unassigned(keys):
    raw = _raw_denue_counts_by_class()
    assert min(raw.values()) > 0
    d = geo.read_denue_competitors()
    assert d.groupby("type").size().to_dict() == {"abarrotes": raw["461110"], "minisuper": raw["462112"]}
    counts, unassigned = geo.competitor_counts(d, keys)
    assert counts["cvegeo_ageb"].tolist() == sorted(keys)
    for code, name in geo.COMPETITOR_CODES.items():
        assigned = counts[f"{name}_{code}"].sum()
        assert assigned + unassigned.set_index("type").loc[name, "points"] == raw[code]


def _published_competitors_reconcile(directory):
    raw = _raw_denue_counts_by_class()
    by_ageb = pd.read_csv(directory / "competitors_by_ageb.csv", dtype={"cvegeo_ageb": str})
    unassigned = pd.read_csv(directory / "competitors_unassigned.csv").set_index("type")["points"]
    assert by_ageb["abarrotes_461110"].sum() + unassigned["abarrotes"] == raw["461110"]
    assert by_ageb["minisuper_462112"].sum() + unassigned["minisuper"] == raw["462112"]


def test_published_competitor_files_reconcile_with_denue_by_class():
    _published_competitors_reconcile(geo.GEO)


def test_an_altered_published_count_does_not_reconcile(tmp_path):
    by_ageb = pd.read_csv(geo.GEO / "competitors_by_ageb.csv", dtype={"cvegeo_ageb": str})
    by_ageb.loc[0, "minisuper_462112"] += 1
    by_ageb.to_csv(tmp_path / "competitors_by_ageb.csv", index=False)
    (tmp_path / "competitors_unassigned.csv").write_bytes((geo.GEO / "competitors_unassigned.csv").read_bytes())
    with pytest.raises(AssertionError):
        _published_competitors_reconcile(tmp_path)


def test_store_seed_comes_from_the_census_blocks():
    m = pd.read_csv(geo.DERIVED / "census_manzana.csv", dtype={"CVEGEO": str, "MUN": str})
    tracked = pd.read_csv(geo.GEO / "stores_seed.csv", dtype=str)
    pd.testing.assert_frame_equal(geo.pick_stores(m), tracked)
    assert set(tracked["cvegeo_manzana"]) <= set(
        geo.read_dbf_column(geo.DERIVED / "marco" / "conjunto_de_datos" / "09m.dbf", "CVEGEO")
    )
