#!/bin/sh
# Regenerate geo/trade_areas.model3 from geo/build_model.py with QGIS's own Python.
set -eu
cd "$(dirname "$0")/.."
. geo/qgis_env.sh
QGIS_PYTHON geo/build_model.py geo/trade_areas.model3
