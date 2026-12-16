#!/bin/sh
# GeoJSON (WGS84) of the eligible candidate sites with their scores, for the QGIS project. Needs make sites.
# Rank 1 to 10 is the shortlist; every other candidate has rank 0.
set -eu
cd "$(dirname "$0")/.."
. geo/qgis_env.sh
rm -f geo/web/sites.geojson
"$QGIS_BIN/ogr2ogr" -f GeoJSON -t_srs EPSG:4326 -lco COORDINATE_PRECISION=5 -lco RFC7946=YES \
  -s_srs EPSG:6372 geo/web/sites.geojson geo/sites_scores.csv \
  -oo X_POSSIBLE_NAMES=x -oo Y_POSSIBLE_NAMES=y -oo AUTODETECT_TYPE=YES -where "eligible = 1" \
  -select cvegeo_ageb,alcaldia,gain_units,cannibalized_units,net_units,net_mxn_year,rank
