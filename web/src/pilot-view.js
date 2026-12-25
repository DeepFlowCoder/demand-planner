import { loadLive } from "./data.js";
import { h, longDate } from "./dom.js";
import { modelName } from "./models.js";
import { intervalChart, seriesChart } from "./pilot-chart.js";

const pesos = (n) => n.toLocaleString("es-MX", { style: "currency", currency: "MXN", minimumFractionDigits: 2, maximumFractionDigits: 2 });
const COSTS = [["lost_mxn", "Faltantes (margen perdido)"], ["waste_mxn", "Merma"], ["holding_mxn", "Inventario parado"], ["total_mxn", "Total"]];

const pesos0 = (n) => n.toLocaleString("es-MX", { style: "currency", currency: "MXN", maximumFractionDigits: 0 });
const parts = (iso) => { const [y, m, d] = iso.split("-").map(Number); return { y, m, d, month: new Date(Date.UTC(y, m - 1, d)).toLocaleDateString("es-MX", { month: "long", timeZone: "UTC" }) }; };
const dayMonth = (iso) => { const p = parts(iso); return `${p.d} de ${p.month}`; };
// "del 1 al 22 de diciembre de 2026": the month and the year are said once when both ends share them.
function dateRange(from, to) {
  const a = parts(from), b = parts(to);
  if (a.y !== b.y) return `del ${a.d} de ${a.month} de ${a.y} al ${b.d} de ${b.month} de ${b.y}`;
  return a.m === b.m ? `del ${a.d} al ${b.d} de ${b.month} de ${b.y}` : `del ${a.d} de ${a.month} al ${b.d} de ${b.month} de ${b.y}`;
}
// A challenger's saving is in pesos of forecast error against the champion: negative means it errs more. The page
// never shows the sign; it says "más" (worse) or "menos" (better).
const side = (v) => (v < 0 ? "más" : "menos");
const errorGap = (saving) => `${pesos0(Math.abs(saving))} ${side(saving)}`;
function errorRange([lo, hi]) {
  if (lo < 0 && hi > 0) return `${pesos0(-lo)} más a ${pesos0(hi)} menos`;
  const [near, far] = [Math.abs(lo), Math.abs(hi)].sort((x, y) => x - y);
  return `${pesos0(near)} a ${pesos0(far)} ${side(lo < 0 ? lo : hi)}`;
}

// Pesos per store and day over the live days; the arms have a fixed number of stores.
export function perStoreDay(days, arm, key, stores) {
  return days.reduce((sum, d) => sum + d.arms[arm][key], 0) / (days.length * stores);
}

export function seriesRows(record) {
  const stores = record.pilot.arms.pilot.length;
  const live = record.days.map((d) => ({ date: d.date, pilot: d.arms.pilot.total_mxn / stores, control: d.arms.control.total_mxn / record.pilot.arms.control.length }));
  return [...record.pilot.before, ...live];
}

export async function renderPilot({ root, index, stale }) {
  let record;
  try {
    record = await loadLive();
  } catch {
    if (stale()) return;
    root.replaceChildren(h("div", { class: "panel notice", role: "alert" }, "Todavía no hay un piloto en vivo: falta el archivo con los resultados de la corrida nocturna."));
    return;
  }
  if (stale()) return;
  if (!record.days?.length) {
    root.replaceChildren(h("div", { class: "panel notice" }, "El piloto todavía no tiene días en vivo."));
    return;
  }
  const { pilot, days } = record;
  const n = pilot.arms.pilot.length;
  const first = days[0].date, last = days.at(-1).date;
  // A negative change in cost is a saving; the page speaks of pesos saved.
  const did = { value: -pilot.did.mxn_per_store_day, ci: [-pilot.did.ci95[1], -pilot.did.ci95[0]] };
  const twin = { value: pilot.twin_pilot_stores.mxn_per_store_day, ci: pilot.twin_pilot_stores.ci95 };
  const twinAll = { value: pilot.twin_all_stores.mxn_per_store_day, ci: pilot.twin_all_stores.ci95 };
  const excludes = (v) => v.ci[0] > 0 || v.ci[1] < 0;

  // The estimate is a change against the 13 weeks before the pilot, not the gap between the groups today.
  const headline = `En ${days.length} días en vivo, el costo por tienda y día de las tiendas piloto ${did.value >= 0 ? "bajó" : "subió"} ${pesos(Math.abs(did.value))} más que el de las de control, frente a las 13 semanas anteriores`;
  const figures = [
    { label: "Ahorro estimado", value: pesos(did.value), note: "por tienda y día, piloto contra control", hero: true },
    { label: "Intervalo de 95%", value: `${pesos(did.ci[0])} a ${pesos(did.ci[1])}`,
      note: excludes(did) ? "no incluye el cero: no es casualidad" : "incluye el cero: todavía puede ser casualidad" },
    { label: "Ahorro verdadero", value: pesos(twin.value), note: `las mismas ${n} tiendas con las dos reglas (gemelo)` },
  ];

  const cell = (label, content, cls) => h("td", { class: cls, "data-label": label }, content);
  const armRows = ["pilot", "control"].map((arm) => h("tr", {}, h("td", {}, arm === "pilot" ? "Piloto (pide lo sugerido)" : "Control (regla del gerente)"),
    COSTS.map(([key, label]) => cell(label, pesos(perStoreDay(days, arm, key, arm === "pilot" ? n : pilot.arms.control.length)), "num"))));
  const comparison = (record.comparison || []).map((c) => h("tr", {},
    h("td", {}, modelName(c.challenger)), cell("Error frente al campeón", errorGap(c.saving), "num"), cell("Intervalo de 95%", errorRange(c.ci95), "num"),
    cell("Tiendas donde acierta más", `${c.stores_better} de ${pilot.arms.pilot.length * 2}`, "num"), cell("Resultado", c.wins ? "Gana" : "No alcanza")));

  root.replaceChildren(
    h("section", { class: "panel pilot" },
      h("h2", { class: "pilot-headline" }, headline),
      h("p", { class: "pilot-sub" }, `Costo en pesos por tienda y día, promedio de siete días: 13 semanas antes del piloto y ${dateRange(first, last)}.`),
      h("div", { class: "pilot-figures" }, figures.map((f) => h("div", { class: f.hero ? "pilot-figure hero" : "pilot-figure" },
        h("span", { class: "pilot-figure-label" }, f.label), h("span", { class: "pilot-figure-value" }, f.value), h("span", { class: "pilot-figure-note" }, f.note)))),
      seriesChart(seriesRows(record), first),
      h("p", { class: "hint" }, "Fuente: simulación ficticia de la cadena. Costo = margen perdido por faltantes + merma + costo de tener el inventario parado.")),
    h("section", { class: "panel pilot" },
      h("h2", {}, "La estimación del piloto, junto a lo que la simulación sabe"),
      h("p", { class: "pilot-sub" }, "Pesos ahorrados por tienda y día, con intervalo de 95% que remuestrea tiendas. El gemelo corre las mismas tiendas con las dos reglas, así que muestra el ahorro verdadero."),
      intervalChart([
        { label: "Estimación del piloto", value: did.value, ci: did.ci, hero: true },
        { label: "Gemelo, tiendas piloto", value: twin.value, ci: twin.ci },
        { label: `Gemelo, las ${pilot.twin_all_stores.stores ?? n * 2} tiendas`, value: twinAll.value, ci: twinAll.ci },
      ]),
      h("details", {}, h("summary", {}, "Cómo se calcula"),
        h("p", {}, `La estimación compara el cambio de las tiendas piloto con el cambio de las tiendas de control: costo por tienda y día en estos ${days.length} días menos el promedio de las 13 semanas anteriores al ${longDate(first)}, piloto menos control.`),
        h("p", {}, "El gemelo es posible solo en la simulación: cada tienda corre dos veces, con la regla del gerente y con el pedido sugerido, y la diferencia entre las dos es el ahorro exacto."))),
    h("section", { class: "panel pilot" },
      h("h2", {}, "De dónde sale la diferencia"),
      h("p", { class: "pilot-sub" }, `Costo en pesos por tienda y día de cada grupo, ${dateRange(first, last)}.`),
      h("table", { "aria-label": "Costos por grupo" },
        h("thead", {}, h("tr", {}, h("th", {}, "Grupo"), COSTS.map(([, label]) => h("th", { class: "num" }, label)))),
        h("tbody", {}, armRows)),
      h("p", { class: "hint" }, `${n} tiendas por grupo, asignadas con semilla fija y estratificadas por alcaldía y tamaño.`)),
    h("section", { class: "panel pilot" },
      h("h2", {}, `Pronóstico campeón: ${modelName(record.champion)}`),
      h("p", { class: "pilot-sub" }, `Cada noche se califica el pronóstico de ayer de cada método sin llave. El campeón cambia solo si otro gana con intervalo pareado de 95% sobre las mismas tiendas. El pedido de ${longDate(index.live_date ?? last)} usa el campeón; las tiendas piloto piden con ${modelName(record.forecaster)}, que no cambia durante el piloto.`),
      comparison.length
        ? [h("table", { "aria-label": "Retadores del campeón" }, h("thead", {}, h("tr", {}, h("th", {}, "Retador"), h("th", { class: "num" }, "Error frente al campeón"), h("th", { class: "num" }, "Intervalo de 95%"), h("th", { class: "num" }, "Tiendas donde acierta más"), h("th", {}, "Resultado"))), h("tbody", {}, comparison)),
          h("p", { class: "hint" }, "Pesos de error del pronóstico, sumados sobre las mismas tiendas. «Más» quiere decir que el retador se equivoca más que el campeón, es decir, que es peor; «menos», que es mejor.")]
        : null,
      record.switches?.length ? h("p", { class: "hint" }, `Cambios de campeón: ${record.switches.map((s) => `${dayMonth(s.date)}, de ${modelName(s.from)} a ${modelName(s.to)}`).join("; ")}.`) : null));
}
