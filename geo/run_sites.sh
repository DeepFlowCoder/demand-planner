#!/bin/sh
# Candidate sites for store 101: one point on the surface of each of the 2,431 urban AGEBs, with the distance to
# the nearest existing store, measured by QGIS in the Marco's metric CRS. The census and competitor counts are
# joined in Python, and the table replaces geo/sites_candidates.csv only if it validates.
set -eu
cd "$(dirname "$0")/.."
. geo/qgis_env.sh
W=geo/work
M=$W/marco/conjunto_de_datos
[ -d "$W" ] || { echo "$W is missing; run make geo first" >&2; exit 1; }
C=$(mktemp -d "$W/sites.XXXXXX")
trap 'rm -rf "$C"' EXIT
"$QGIS_BIN/qgis_process" run native:pointonsurface -- INPUT=$M/09a.shp OUTPUT=$C/points.gpkg
"$QGIS_BIN/ogr2ogr" -f GPKG $C/stores.gpkg geo/trade_areas.csv -oo X_POSSIBLE_NAMES=x -oo Y_POSSIBLE_NAMES=y \
  -a_srs EPSG:6372 -select store_id -nln stores
"$QGIS_BIN/qgis_process" run native:joinbynearest -- INPUT=$C/points.gpkg INPUT_2=$C/stores.gpkg \
  FIELDS_TO_COPY=store_id NEIGHBORS=1 OUTPUT=$C/nearest.gpkg
"$QGIS_BIN/ogr2ogr" -f CSV $C/nearest.csv $C/nearest.gpkg -lco GEOMETRY=AS_XY -dialect sqlite \
  -sql "SELECT CVEGEO AS cvegeo_ageb, store_id AS nearest_store, distance AS nearest_store_m, geom FROM nearest ORDER BY CVEGEO"
uv run python -m demand_planner.geo sites $C/nearest.csv $C/sites_candidates.csv
mv $C/sites_candidates.csv geo/sites_candidates.csv
