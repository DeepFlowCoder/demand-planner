#!/bin/sh
# Run the versioned model with qgis_process into candidate files, validate them, and only then replace the
# published GeoPackage, CSV and provenance. Regenerate the model itself with `make model`.
set -eu
cd "$(dirname "$0")/.."
. geo/qgis_env.sh
export QGIS_BIN
W=geo/work
M=$W/marco/conjunto_de_datos
# One publication at a time: mkdir is atomic, so a second run stops instead of sharing candidates.
L=$W/areas.lock
[ -d "$W" ] || { echo "$W is missing; run make geo first" >&2; exit 1; }
mkdir "$L" 2>/dev/null || { echo "another make areas is running (remove $L if it is stale)" >&2; exit 1; }
C=
trap 'rm -rf "$C" "$L"' EXIT
# The layer takes its name from the file, so each run keeps the published name inside its own folder.
C=$(mktemp -d "$W/candidate.XXXXXX")
"$QGIS_BIN/qgis_process" run geo/trade_areas.model3 -- \
  manzanas=$M/09m.shp agebs=$M/09a.shp cdmx=$M/09ent.shp \
  stores=geo/stores_seed.csv census=$W/census_ageb.csv competitors=$W/competitors.csv \
  trade_areas=$C/trade_areas.gpkg
"$QGIS_BIN/ogr2ogr" -f CSV $C/trade_areas.csv $C/trade_areas.gpkg \
  -dialect sqlite -sql "SELECT * FROM trade_areas ORDER BY store_id"
uv run python -m demand_planner.geo validate $C/trade_areas.gpkg $C/trade_areas.csv
uv run python -m demand_planner.geo provenance $C/trade_areas.csv $C/trade_areas.provenance.json
mv $C/trade_areas.gpkg $W/trade_areas.gpkg
mv $C/trade_areas.csv geo/trade_areas.csv
mv $C/trade_areas.provenance.json geo/trade_areas.provenance.json
