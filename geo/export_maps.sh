#!/bin/sh
# Export the four print layouts of geo/demand-planner.qgz to PNG with qgis_process, as the CI job does.
# Usage: geo/export_maps.sh [output folder, default docs/maps]
set -eu
cd "$(dirname "$0")/.."
. geo/qgis_env.sh
OUT=${1:-docs/maps}
mkdir -p "$OUT"
for layout in faltantes merma lisa sitios; do
  "$QGIS_BIN/qgis_process" run native:printlayouttoimage \
    --PROJECT_PATH=geo/demand-planner.qgz --LAYOUT=$layout --DPI=130 --OUTPUT="$OUT/$layout.png"
done
rm -f "$OUT"/*.pgw
