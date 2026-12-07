"""Store seed and trade areas. Intent: ~100 fictitious stores on real blocks opening 2019-2026."""

from pathlib import Path

import pandas as pd
import pytest

from demand_planner import geo

# 1 in 22 real manzanas of the INEGI 2020 census (Contenido: CVEGEO, MUN, NOM_MUN, POBTOT). Source: INEGI.
SAMPLE = Path(__file__).parent / "fixtures" / "census_manzana_sample.csv"
MARCO_AGEBS_CDMX = 2431  # Marco Geoestadistico 2020: urban AGEB polygons of Ciudad de Mexico


def test_store_seed_has_100_fictitious_stores_opening_2019_to_2026():
    s = pd.read_csv(geo.GEO / "stores_seed.csv", dtype=str)
    assert len(s) == 100
    assert s["store_name"].str.startswith("Tienda Ficticia").all()
    per_year = s.groupby(s["opened"].str[:4]).size().to_dict()
    assert per_year == {str(y): n for y, n in geo.OPENINGS_PER_YEAR.items()}
    assert s["opened"].max() <= geo.LAST_OPENING


def test_pick_stores_draws_distinct_real_blocks_reproducibly():
    m = pd.read_csv(SAMPLE, dtype={"CVEGEO": str, "MUN": str})
    a, b = geo.pick_stores(m), geo.pick_stores(m)
    pd.testing.assert_frame_equal(a, b)
    assert a["cvegeo_manzana"].is_unique and set(a["cvegeo_manzana"]) <= set(m["CVEGEO"])
    assert len(a) == 100 and (a["opened"].str[:4].astype(int).between(2019, 2026)).all()
    assert not geo.pick_stores(m, seed=1)["cvegeo_manzana"].equals(a["cvegeo_manzana"])


def test_competitor_counts_cover_every_marco_ageb_and_report_the_rest_apart():
    d = pd.DataFrame(
        {
            "ageb": ["0900200010010", "0900200010010", "0900200010025", "999"],
            "type": ["abarrotes", "minisuper", "abarrotes", "minisuper"],
        }
    )
    keys = ["0900200010010", "0900200010025", "0900200010030"]
    counts, unassigned = geo.competitor_counts(d, keys)
    assert counts["cvegeo_ageb"].tolist() == keys
    assert counts[["abarrotes_461110", "minisuper_462112"]].values.tolist() == [[1, 1], [1, 0], [0, 0]]
    assert unassigned.set_index("type")["points"].to_dict() == {"abarrotes": 0, "minisuper": 1}


def test_tracked_competitor_table_has_one_row_per_marco_ageb():
    t = pd.read_csv(geo.GEO / "competitors_by_ageb.csv", dtype={"cvegeo_ageb": str})
    assert len(t) == MARCO_AGEBS_CDMX and t["cvegeo_ageb"].is_unique
    assert t.columns.tolist() == ["cvegeo_ageb", "abarrotes_461110", "minisuper_462112"]


def test_trade_areas_pass_the_check():
    assert len(geo.check_areas()) == 100


def test_check_rejects_areas_missing_a_store(tmp_path):
    a = pd.read_csv(geo.GEO / "trade_areas.csv").iloc[1:]
    a.to_csv(tmp_path / "areas.csv", index=False)
    try:
        geo.check_areas(tmp_path / "areas.csv")
    except SystemExit as e:
        assert "one-to-one" in str(e)
    else:
        raise AssertionError("an area table missing a store must be rejected")


def test_check_rejects_a_store_placed_on_another_block_than_the_seed(tmp_path):
    a = pd.read_csv(geo.GEO / "trade_areas.csv", dtype={"cvegeo_manzana": str})
    a.loc[0, "cvegeo_manzana"] = a.loc[1, "cvegeo_manzana"]
    a.to_csv(tmp_path / "areas.csv", index=False)
    with pytest.raises(SystemExit, match="different block"):
        geo.check_areas(tmp_path / "areas.csv")
