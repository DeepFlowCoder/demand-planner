"""Write geo/demand-planner.qgz with PyQGIS: styled layers and the print layouts of the README maps.

Run through QGIS's own Python (see geo/build_project.sh). Layers read geo/web/*.geojson by relative path, after
`python -m demand_planner.geostat web` has joined the results to them. `qgis_process` exports each layout
(see geo/export_maps.sh), so the committed pictures and the CI ones come from the same project.
"""

import re
import sys
import zipfile
from pathlib import Path

from qgis.core import (
    QgsApplication,
    QgsCategorizedSymbolRenderer,
    QgsClassificationQuantile,
    QgsCoordinateTransform,
    QgsFillSymbol,
    QgsGradientColorRamp,
    QgsGraduatedSymbolRenderer,
    QgsLayoutItemLabel,
    QgsLayoutItemLegend,
    QgsLayoutItemMap,
    QgsLayoutItemScaleBar,
    QgsLayoutPoint,
    QgsLayoutSize,
    QgsMarkerSymbol,
    QgsPrintLayout,
    QgsProject,
    QgsRendererCategory,
    QgsUnitTypes,
    QgsVectorLayer,
)
from qgis.PyQt.QtGui import QColor, QFont

CRS = "EPSG:6372"
WEB = Path("web")  # relative to the project file, which lives in geo/
OUTLINE = "#ffffff"
LISA = [
    ("HH", "#c0392b", "High-high: over, over neighbours"),
    ("LH", "#e9a99f", "Low-high: under among over"),
    ("LL", "#2a6f9f", "Low-low: under, under neighbours"),
    ("HL", "#9cc4de", "High-low: over among under"),
    ("ns", "#dcdcdc", "Not significant (p >= 0.05)"),
]
SITES_NOTE = (
    "One candidate per AGEB. A store there claims the AGEBs nearer to it than to their current store; each "
    "neighbour loses the share of its residents claimed. Only sites inside the range of area variables of the "
    "chain's mature stores are drawn. Fictitious sales on INEGI geography."
)
SOURCE_NOTE = (
    "Fictitious sales on INEGI geography (Marco Geoestadistico 2020, Censo 2020, DENUE). "
    "Trade areas are Voronoi cells of the stores, clipped to Mexico City."
)


def layer(project: QgsProject, name: str, file: str, directory: Path) -> QgsVectorLayer:
    vector = QgsVectorLayer(str(directory / WEB / file), name, "ogr")
    if not vector.isValid():
        raise SystemExit(f"{file} did not load; run make web first")
    project.addMapLayer(vector)
    return vector


def graduated(vector: QgsVectorLayer, field: str, light: str, dark: str, unit: str) -> None:
    symbol = QgsFillSymbol.createSimple({"outline_color": OUTLINE, "outline_width": "0.15"})
    renderer = QgsGraduatedSymbolRenderer(field)
    renderer.setSourceSymbol(symbol)
    renderer.setSourceColorRamp(QgsGradientColorRamp(QColor(light), QColor(dark)))
    method = QgsClassificationQuantile()
    method.setLabelFormat(f"%1 - %2 {unit}")
    method.setLabelPrecision(0)
    method.setLabelTrimTrailingZeroes(True)
    renderer.setClassificationMethod(method)
    renderer.updateClasses(vector, 5)
    renderer.updateColorRamp(QgsGradientColorRamp(QColor(light), QColor(dark)))
    vector.setRenderer(renderer)


def categorized(vector: QgsVectorLayer, field: str) -> None:
    categories = [
        QgsRendererCategory(
            key, QgsFillSymbol.createSimple({"color": color, "outline_color": OUTLINE, "outline_width": "0.15"}), label
        )
        for key, color, label in LISA
    ]
    vector.setRenderer(QgsCategorizedSymbolRenderer(field, categories))


def outline_style(vector: QgsVectorLayer) -> None:
    vector.renderer().setSymbol(
        QgsFillSymbol.createSimple({"style": "no", "outline_color": "#3a3a3a", "outline_width": "0.35"})
    )


def stores_style(vector: QgsVectorLayer) -> None:
    vector.renderer().setSymbol(
        QgsMarkerSymbol.createSimple(
            {"name": "circle", "size": "1.6", "color": "#1b1b1b", "outline_color": "#ffffff", "outline_width": "0.25"}
        )
    )


def sites_style(candidates: QgsVectorLayer, recommended: QgsVectorLayer, others: QgsVectorLayer) -> None:
    """Candidates by net daily units; the shortlist drawn over them, store 101's site larger."""
    renderer = QgsGraduatedSymbolRenderer("net_units")
    renderer.setSourceSymbol(QgsMarkerSymbol.createSimple({"name": "circle", "size": "1.1", "outline_style": "no"}))
    ramp = QgsGradientColorRamp(QColor("#e8f2dc"), QColor("#1b6b3a"))
    renderer.setSourceColorRamp(ramp)
    method = QgsClassificationQuantile()
    method.setLabelFormat("%1 to %2 units a day")
    method.setLabelPrecision(0)
    method.setLabelTrimTrailingZeroes(True)
    renderer.setClassificationMethod(method)
    renderer.updateClasses(candidates, 5)
    renderer.updateColorRamp(ramp)
    candidates.setRenderer(renderer)
    recommended.setSubsetString('"rank" = 1')
    others.setSubsetString('"rank" > 1')
    recommended.renderer().setSymbol(
        QgsMarkerSymbol.createSimple(
            {"name": "star", "size": "5.5", "color": "#c0392b", "outline_color": "#ffffff", "outline_width": "0.3"}
        )
    )
    others.renderer().setSymbol(
        QgsMarkerSymbol.createSimple(
            {"name": "diamond", "size": "3.2", "color": "#e9a03b", "outline_color": "#ffffff", "outline_width": "0.3"}
        )
    )


def add_layout(
    project: QgsProject,
    name: str,
    title: str,
    subtitle: str,
    shown: list,
    legend_layer,
    extent,
    note: str = SOURCE_NOTE,
) -> None:
    layout = QgsPrintLayout(project)
    layout.initializeDefaults()
    layout.setName(name)

    def label(text: str, x: float, y: float, w: float, h: float, size: int, bold: bool = False) -> None:
        item = QgsLayoutItemLabel(layout)
        item.setText(text)
        font = QFont("Helvetica", size)
        font.setBold(bold)
        item.setFont(font)
        item.setFontColor(QColor("#1b1b1b"))
        item.attemptMove(QgsLayoutPoint(x, y, QgsUnitTypes.LayoutMillimeters))
        item.attemptResize(QgsLayoutSize(w, h, QgsUnitTypes.LayoutMillimeters))
        item.setMarginX(0)
        item.setMarginY(0)
        item.setBackgroundEnabled(False)
        layout.addLayoutItem(item)

    label(title, 12, 8, 273, 9, 18, bold=True)
    label(subtitle, 12, 18, 273, 6, 10)
    map_item = QgsLayoutItemMap(layout)
    map_item.attemptMove(QgsLayoutPoint(12, 27, QgsUnitTypes.LayoutMillimeters))
    map_item.attemptResize(QgsLayoutSize(175, 170, QgsUnitTypes.LayoutMillimeters))
    map_item.setFrameEnabled(True)
    map_item.setFrameStrokeColor(QColor("#bdbdbd"))
    map_item.setCrs(project.crs())
    map_item.setLayers(shown)
    map_item.setKeepLayerSet(True)
    map_item.zoomToExtent(extent)  # setExtent would resize the item to the extent's aspect ratio
    layout.addLayoutItem(map_item)

    legend = QgsLayoutItemLegend(layout)
    legend.setLinkedMap(map_item)
    legend.setAutoUpdateModel(False)
    root = legend.model().rootGroup()
    root.clear()
    for shown_layer in legend_layer if isinstance(legend_layer, list) else [legend_layer]:
        root.addLayer(shown_layer)
    legend.setTitle("")
    legend.setBackgroundEnabled(False)
    legend.attemptMove(QgsLayoutPoint(194, 28, QgsUnitTypes.LayoutMillimeters))
    layout.addLayoutItem(legend)

    bar = QgsLayoutItemScaleBar(layout)
    bar.setLinkedMap(map_item)
    bar.setUnits(QgsUnitTypes.DistanceKilometers)
    bar.setNumberOfSegments(2)
    bar.setNumberOfSegmentsLeft(0)
    bar.setUnitsPerSegment(5)
    bar.setUnitLabel("km")
    bar.attemptMove(QgsLayoutPoint(194, 178, QgsUnitTypes.LayoutMillimeters))
    layout.addLayoutItem(bar)

    label(note, 194, 150, 90, 24, 7)
    label("demand-planner. Every store, sale and order is fictitious.", 12, 199, 273, 5, 8)
    project.layoutManager().addLayout(layout)


def scrub(output: Path, directory: Path) -> None:
    """Make the project portable: QGIS records who saved it and, inside the layouts' layer lists, the absolute
    path of each layer's file."""
    with zipfile.ZipFile(output) as z:
        members = {n: z.read(n) for n in z.namelist()}
    for name, data in members.items():
        if name.endswith(".qgs"):
            text = data.decode().replace(f"{directory / WEB}/", f"./{WEB}/")
            members[name] = re.sub(r' save(?:User|UserFull)="[^"]*"', "", text).encode()
    with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as z:
        for name, data in members.items():
            z.writestr(name, data)


def main(directory: Path, output: Path) -> None:
    app = QgsApplication([], False)
    app.initQgis()
    project = QgsProject.instance()
    project.clear()
    project.setCrs(project.crs().fromEpsgId(6372))
    # QGIS fills the author with the saver's full name, and copies it into every exported picture.
    metadata = project.metadata()
    metadata.setAuthor("demand-planner")
    project.setMetadata(metadata)
    boroughs = layer(project, "Boroughs", "alcaldias.geojson", directory)
    lost = layer(project, "Lost sales by store area", "areas.geojson", directory)
    waste = layer(project, "Waste by store area", "areas.geojson", directory)
    lisa = layer(project, "LISA of forecast error", "areas.geojson", directory)
    stores = layer(project, "Stores", "stores.geojson", directory)
    candidates = layer(project, "Candidate sites, net daily units", "sites.geojson", directory)
    recommended = layer(project, "Store 101: recommended site", "sites.geojson", directory)
    others = layer(project, "Next nine sites", "sites.geojson", directory)
    outline_style(boroughs)
    stores_style(stores)
    graduated(lost, "lost_mxn", "#fde5d9", "#a50f15", "MXN")
    graduated(waste, "waste_mxn", "#e3eefa", "#08519c", "MXN")
    categorized(lisa, "lisa_area")
    sites_style(candidates, recommended, others)
    # The layers are WGS84 and the project is metric, so the shared map extent is the boroughs' box transformed.
    to_project = QgsCoordinateTransform(boroughs.crs(), project.crs(), project)
    extent = to_project.transformBoundingBox(boroughs.extent())
    extent.scale(1.04)
    window = "last 26 weeks, current ordering rule"
    add_layout(
        project, "faltantes", "Lost sales (faltantes) by store area",
        f"Margin lost on unmet demand per store, MXN, {window}", [stores, boroughs, lost], lost, extent,
    )  # fmt: skip
    add_layout(
        project, "merma", "Waste (merma) by store area",
        f"Cost of expired stock per store, MXN, {window}", [stores, boroughs, waste], waste, extent,
    )  # fmt: skip
    add_layout(
        project, "lisa", "Where the area model misses (LISA)",
        "Local Moran's I of the held-out forecast error per store, LightGBM with area variables, p < 0.05",
        [stores, boroughs, lisa], lisa, extent,
    )  # fmt: skip
    add_layout(
        project, "sitios", "Where to open store 101",
        "Daily units a new store would sell, net of what it takes from the stores around it",
        [stores, boroughs, candidates, others, recommended], [candidates, recommended, others], extent, SITES_NOTE,
    )  # fmt: skip
    if not project.write(str(output)):
        raise SystemExit(f"could not write {output}")
    scrub(output, directory)
    print("wrote", output)
    app.exitQgis()


if __name__ == "__main__":
    main(Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve())
