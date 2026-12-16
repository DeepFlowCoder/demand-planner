#!/bin/sh
# Simplified GeoJSON (WGS84) of the stores, trade areas and boroughs for the QGIS project and the regional view.
# Geometry only: `python -m demand_planner.geostat web` then joins the results. Needs make geo and make areas.
set -eu
cd "$(dirname "$0")/.."
. geo/qgis_env.sh
W=geo/work
M=$W/marco/conjunto_de_datos
[ -f "$W/trade_areas.gpkg" ] || { echo "$W/trade_areas.gpkg is missing; run make areas first" >&2; exit 1; }
T=$(mktemp -d "$W/web.XXXXXX")
trap 'rm -rf "$T"' EXIT
# Douglas-Peucker at 40 m in the Marco's own metric CRS, then reproject: the tolerance is in metres this way.
# Each polygon is simplified alone, so neighbours can open sub-100 m gaps; contiguity is read with a tolerance.
"$QGIS_BIN/ogr2ogr" -f GPKG $T/areas.gpkg $W/trade_areas.gpkg -dialect sqlite \
  -sql "SELECT store_id, geom FROM trade_areas ORDER BY store_id" -nln areas -simplify 40
"$QGIS_BIN/ogr2ogr" -f GPKG $T/boroughs.gpkg $M/09mun.shp -dialect sqlite \
  -sql "SELECT CVEGEO AS cvegeo, geometry FROM \"09mun\" ORDER BY CVEGEO" -nln boroughs -simplify 40
rm -f geo/web/areas.geojson geo/web/alcaldias.geojson geo/web/stores.geojson
OPT="-f GeoJSON -t_srs EPSG:4326 -lco COORDINATE_PRECISION=5 -lco RFC7946=YES"
"$QGIS_BIN/ogr2ogr" $OPT geo/web/areas.geojson $T/areas.gpkg areas
"$QGIS_BIN/ogr2ogr" $OPT geo/web/alcaldias.geojson $T/boroughs.gpkg boroughs
"$QGIS_BIN/ogr2ogr" $OPT -s_srs EPSG:6372 geo/web/stores.geojson geo/trade_areas.csv \
  -oo X_POSSIBLE_NAMES=x -oo Y_POSSIBLE_NAMES=y -select store_id
