# Sourced by the geo scripts: find QGIS 3.44 LTR and set the environment it needs headless.
# CI uses the qgis/qgis:3.44 image (qgis_process on PATH); macOS uses the QGIS-LTR cask.
export QT_QPA_PLATFORM=offscreen
APP=/Applications/QGIS-LTR.app/Contents
if [ -d "$APP" ]; then
  export PROJ_DATA="$APP/Resources/qgis/proj" GDAL_DATA="$APP/Resources/qgis/gdal"
  QGIS_BIN="$APP/MacOS"
  QGIS_PYTHON() {
    PYTHONHOME="$APP/Frameworks" PYTHONPATH="$APP/Resources/qgis/python:$APP/Resources/qgis/python/plugins:$APP/Frameworks/lib/python3.12/site-packages" \
      "$APP/MacOS/python3.12" "$@"
  }
else
  QGIS_BIN=$(dirname "$(command -v qgis_process)")
  QGIS_PYTHON() { python3 "$@"; }
fi
