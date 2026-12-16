#!/bin/sh
# Regenerate geo/demand-planner.qgz with QGIS's own Python. Needs geo/web/*.geojson with results joined (make web).
set -eu
cd "$(dirname "$0")/.."
. geo/qgis_env.sh
QGIS_PYTHON geo/build_project.py geo geo/demand-planner.qgz
