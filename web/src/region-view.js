import * as maplibregl from "maplibre-gl";
import { loadGeo, loadStore } from "./data.js";
import { h, money } from "./dom.js";
import { buildLines, draftFrom, outcome, pooledError } from "./orders.js";

maplibregl.setWorkerUrl(new URL("maplibre-gl-worker.mjs", document.baseURI).href);

const METRICS = {
  lost: { label: "Faltantes", unit: "MXN de margen perdido", property: "lost_mxn", colors: ["#fde8d8", "#f4a259", "#b3441c"], format: money },
  waste: { label: "Merma", unit: "MXN de producto caducado", property: "waste_mxn", colors: ["#e3f0ee", "#58a99b", "#0b5a4d"], format: money },
  error: { label: "Error del pronóstico", unit: "pronóstico menos real, en proporción (negativo: se queda corto)", property: "error_area", colors: ["#2b6cb0", "#f1efe8", "#b3441c"], format: (v) => `${(v * 100).toFixed(0)} %`, diverging: true },
};

// Store names come from the data files, so the popup is built from text nodes, never parsed as HTML.
export function popupContent(p) {
  return h("div", {}, h("strong", {}, p.store_name), h("br"), p.alcaldia, h("br"), `Faltantes ${money(p.lost_mxn)}`, h("br"),
    `Merma ${money(p.waste_mxn)}`, h("br"), `Error ${(p.error_area * 100).toFixed(0)} %`);
}

// Set through the style object: a style="" attribute would need style-src 'unsafe-inline'.
function gradient(colors) {
  const swatch = h("i");
  swatch.style.background = `linear-gradient(90deg,${colors.join(",")})`;
  return swatch;
}

function breaks(values, diverging) {
  const sorted = [...values].sort((a, b) => a - b);
  if (diverging) {
    const limit = Math.max(Math.abs(sorted[0]), Math.abs(sorted.at(-1))) || 1;
    return [-limit, 0, limit];
  }
  const at = (q) => sorted[Math.min(sorted.length - 1, Math.floor(q * (sorted.length - 1)))];
  const lo = sorted[0];
  const hi = sorted.at(-1);
  return [lo, hi > lo ? (lo + hi) / 2 : lo + 1, hi > lo ? hi : lo + 2, at(0.5)].slice(0, 3);
}

function colorExpression(metric, values) {
  const b = breaks(values, metric.diverging);
  return ["interpolate", ["linear"], ["get", "v"], b[0], metric.colors[0], b[1], metric.colors[1], b[2], metric.colors[2]];
}

// Counts how many of the visitor's saved edits helped, over the stores that pass the filter.
export async function helpedCounts(index, backend, include) {
  const counts = { helped: 0, hurt: 0, same: 0, orders: 0 };
  for (const doc of await backend.all()) {
    if (!doc.edits?.length || !include(doc.store)) continue;
    const file = await loadStore(doc.store);
    const payload = doc.date === "apertura" ? file.opening : file.days[doc.date];
    if (!payload?.D) continue; // a live day has no demand yet, so no order of it can be scored
    const result = outcome(buildLines(index, payload), draftFrom(doc));
    counts.orders += 1;
    counts.helped += result.helped;
    counts.hurt += result.hurt;
    counts.same += result.same;
  }
  return counts;
}

export async function renderRegion({ root, state, index, backend, stale }) {
  const [storesGeo, boroughGeo] = await Promise.all([loadGeo("stores"), loadGeo("alcaldias")]);
  if (stale()) return;
  const filters = state.region;
  const boroughs = [...new Set(storesGeo.features.map((f) => f.properties.alcaldia))].sort();
  const storeById = new Map(index.stores.map((s) => [s.id, s]));
  const passes = (p) => (!filters.borough || p.alcaldia === filters.borough) && (!filters.onlyNew || p.opened >= "2025-01-01");

  const mapEl = h("div", { id: "map", role: "img", "aria-label": "Mapa de la Ciudad de México con las tiendas ficticias y las alcaldías" });
  const legend = h("div", { id: "legend" });
  const table = h("table", { "aria-label": "Alcaldías" });
  const helped = h("p", { id: "helped", role: "status" }, "Calculando…");
  const metricSelect = h("select", { id: "metric", "aria-label": "Qué se pinta", onChange: (e) => { filters.metric = e.target.value; update(); } },
    Object.entries(METRICS).map(([key, m]) => h("option", { value: key, selected: key === filters.metric }, m.label)));
  const boroughSelect = h("select", { id: "borough", "aria-label": "Alcaldía", onChange: (e) => { filters.borough = e.target.value; update(); } },
    h("option", { value: "" }, "Todas las alcaldías"), boroughs.map((b) => h("option", { value: b, selected: b === filters.borough }, b)));
  const newOnly = h("input", { type: "checkbox", id: "only-new", checked: filters.onlyNew, onChange: (e) => { filters.onlyNew = e.target.checked; update(); } });

  root.replaceChildren(
    h("div", { class: "panel" }, h("div", { class: "controls" },
      h("label", {}, "Qué se pinta", metricSelect),
      h("label", {}, "Alcaldía", boroughSelect),
      h("label", { class: "inline" }, newOnly, "Solo tiendas abiertas desde 2025")),
      h("p", { class: "hint", id: "metric-note" })),
    h("div", { class: "grid2" }, h("div", { class: "panel" }, mapEl, legend),
      h("div", { class: "panel" }, h("h2", {}, "Tus cambios"), helped, table)));

  const map = new maplibregl.Map({
    container: mapEl,
    style: { version: 8, sources: {}, layers: [{ id: "bg", type: "background", paint: { "background-color": "#eef1ee" } }] },
    bounds: [[-99.37, 19.04], [-98.94, 19.60]],
    fitBoundsOptions: { padding: 24 },
    attributionControl: false,
    interactive: true,
  });
  map.addControl(new maplibregl.NavigationControl({ showCompass: false }), "top-right");
  const empty = { type: "FeatureCollection", features: [] };
  const ready = new Promise((resolve) => map.on("load", resolve));

  const boroughValues = () => {
    const metric = METRICS[filters.metric];
    const byBorough = new Map();
    for (const f of storesGeo.features) {
      if (!passes(f.properties)) continue;
      const entry = byBorough.get(f.properties.alcaldia) || { stores: 0, lost: 0, waste: 0, forecast: 0, truth: 0 };
      entry.stores += 1;
      entry.lost += f.properties.lost_mxn;
      entry.waste += f.properties.waste_mxn;
      entry.forecast += f.properties.forecast_area;
      entry.truth += f.properties.true_units;
      byBorough.set(f.properties.alcaldia, entry);
    }
    return { metric, byBorough };
  };

  let latest = 0;
  async function update() {
    const mine = ++latest;
    await ready;
    if (stale() || mine !== latest) return;
    const { metric, byBorough } = boroughValues();
    const valueOfBorough = (name) => {
      const entry = byBorough.get(name);
      if (!entry) return null;
      return filters.metric === "lost" ? entry.lost : filters.metric === "waste" ? entry.waste : pooledError(entry);
    };
    const polygons = {
      type: "FeatureCollection",
      features: boroughGeo.features.map((f) => ({ ...f, properties: { ...f.properties, v: valueOfBorough(f.properties.alcaldia) } })).filter((f) => f.properties.v != null),
    };
    const points = {
      type: "FeatureCollection",
      features: storesGeo.features.filter((f) => passes(f.properties)).map((f) => ({ ...f, properties: { ...f.properties, v: f.properties[metric.property] } })),
    };
    const polyValues = polygons.features.map((f) => f.properties.v);
    const pointValues = points.features.map((f) => f.properties.v);
    for (const [id, data] of [["boroughs", polygons], ["stores", points]]) {
      if (map.getSource(id)) map.getSource(id).setData(data);
      else map.addSource(id, { type: "geojson", data });
    }
    if (!map.getLayer("borough-fill")) {
      map.addLayer({ id: "borough-fill", type: "fill", source: "boroughs", paint: { "fill-color": "#ccc", "fill-opacity": 0.75 } });
      map.addLayer({ id: "borough-line", type: "line", source: "boroughs", paint: { "line-color": "#6b7378", "line-width": 1 } });
      map.addLayer({ id: "store-dots", type: "circle", source: "stores", paint: { "circle-radius": 6, "circle-color": "#ccc", "circle-stroke-color": "#1d2428", "circle-stroke-width": 1.2 } });
      const popup = new maplibregl.Popup({ closeButton: false, closeOnClick: false });
      map.on("mousemove", "store-dots", (e) => {
        const p = e.features[0].properties;
        popup.setLngLat(e.lngLat).setDOMContent(popupContent(p)).addTo(map);
      });
      map.on("mouseleave", "store-dots", () => popup.remove());
    }
    if (polyValues.length) map.setPaintProperty("borough-fill", "fill-color", colorExpression(metric, polyValues));
    if (pointValues.length) map.setPaintProperty("store-dots", "circle-color", colorExpression(metric, pointValues));

    // Stores and boroughs are coloured on separate scales, so each layer gets its own legend.
    const scale = (label, values) => {
      const b = breaks(values.length ? values : [0], metric.diverging);
      return h("div", { class: "legend", "data-layer": label },
        h("strong", {}, `${label}:`), h("span", {}, metric.format(b[0])),
        gradient(metric.colors), h("span", {}, metric.format(b[2])));
    };
    legend.replaceChildren(scale("Tiendas (círculos)", pointValues), scale("Alcaldías (relleno)", polyValues),
      h("div", { class: "hint" }, metric.unit));
    root.querySelector("#metric-note").textContent =
      `${points.features.length} tiendas en ${polygons.features.length} alcaldías. Faltantes y merma son los de la regla actual de cada tienda en las últimas 26 semanas; el error es el del modelo con variables de la zona.`;

    table.replaceChildren(
      h("thead", {}, h("tr", {}, h("th", {}, "Alcaldía"), h("th", { class: "num" }, "Tiendas"), h("th", { class: "num" }, metric.label))),
      h("tbody", {}, [...byBorough.keys()].sort().map((name) => h("tr", {}, h("td", {}, name), h("td", { class: "num" }, byBorough.get(name).stores),
        h("td", { class: "num" }, metric.format(valueOfBorough(name)))))));
    mapEl.dataset.ready = "true";
    mapEl.dataset.stores = String(points.features.length);
    // setData draws a few frames later; idle says the canvas shows these points.
    mapEl.dataset.drawn = "";
    map.once("idle", () => {
      if (mine === latest) mapEl.dataset.drawn = String(points.features.length);
    });

    const counts = await helpedCounts(index, backend, (id) => storeById.has(id) && passes(storeById.get(id)));
    if (stale() || mine !== latest) return;
    const changed = counts.helped + counts.hurt + counts.same;
    helped.textContent = changed === 0
      ? "Todavía no has guardado cambios: 0 de 0 ayudaron."
      : `De ${changed} cambio(s) en ${counts.orders} pedido(s), ${counts.helped} ayudaron, ${counts.hurt} empeoraron y ${counts.same} quedaron igual.`;
    helped.dataset.helped = String(counts.helped);
    helped.dataset.changed = String(changed);
  }
  state.cleanup = () => map.remove();
  await update();
}
