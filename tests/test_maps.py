"""The README maps: print layouts of faltantes, merma, LISA and sitios exported with
qgis_process from geo/demand-planner.qgz. Needs QGIS 3.44 LTR; CI runs it in the qgis/qgis image."""

import json
import subprocess
from pathlib import Path

import pytest

pytestmark = pytest.mark.qgis
ROOT = Path(__file__).parents[1]


def gdal_stats(picture: Path) -> dict:
    script = f'. geo/qgis_env.sh; "$QGIS_BIN/gdalinfo" -stats -json "{picture}"'
    out = subprocess.run(["sh", "-c", script], cwd=ROOT, check=True, capture_output=True, text=True).stdout
    return json.loads(out)


def test_four_layouts_export_pictures_that_are_not_flat(tmp_path):
    subprocess.run(["sh", "geo/export_maps.sh", str(tmp_path)], cwd=ROOT, check=True, capture_output=True)
    for layout in ("faltantes", "merma", "lisa", "sitios"):
        info = gdal_stats(tmp_path / f"{layout}.png")
        assert info["size"][0] >= 1400, layout
        # A map that failed to draw leaves a near-uniform page: the standard deviation of a band exposes it.
        assert max(band["stdDev"] for band in info["bands"][:3]) > 25, layout
