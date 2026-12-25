import { toCsv } from "./csv.js";
import { loadStore } from "./data.js";
import { addDays, cajas, download, h, longDate, money, mondayFirst, num, weekdayName } from "./dom.js";
import {
  REASONS, buildLines, checkEdit, draftFrom, isEdited, issues, outcome, savedDocument, serviceLevel,
  shelfWarning, totals, unitsOf,
} from "./orders.js";
import { modelName } from "./models.js";
import { orderKey } from "./storage.js";

const pesos = (n) => n.toLocaleString("es-MX", { style: "currency", currency: "MXN", maximumFractionDigits: 0 });

const BINDING_TEXT = {
  ninguno: "Sin tope: se pide lo que falta, en cajas completas.",
  anaquel: "Limitado por el tope del anaquel.",
  caducidad: "Limitado por lo que se vende antes de que caduque.",
  sin_faltante: "No falta nada: el anaquel ya cubre el objetivo.",
  sin_entrega: "Hoy no se pide: el proveedor no entrega mañana.",
};

function detail(index, line, units) {
  const level = Math.round(serviceLevel(line) * 100);
  const category = Math.round(line.product.category_level * 100);
  const origin =
    level === category
      ? `el de su categoría, ${line.product.category.replace("_", " ")}`
      : `el que más ganancia dejó en el historial; el de su categoría, ${line.product.category.replace("_", " ")}, es ${category}`;
  const supply = line.onHand + line.inTransit;
  const steps = [
    line.orderable
      ? `Días que cubre el pedido: ${line.horizon} (hasta la siguiente entrega después de la que llega mañana).`
      : `Hoy no se pide: el proveedor no entrega mañana. Protege ${line.horizon} día(s) hasta su siguiente entrega programada.`,
    `Pronóstico de venta: mediana ${num(line.median)}, rango ${num(line.low)} a ${num(line.high)} piezas.`,
    `Con el nivel de servicio de este producto (${level} de cada 100 días sin faltante; ${origin}): ${num(line.serviceDemand)} piezas.`,
    `Más exhibición mínima ${index.display_min}: objetivo ${num(line.target)} piezas.`,
    `Menos anaquel ${line.onHand} y en camino ${line.inTransit} (${supply}): faltan ${num(line.need)} piezas.`,
    `En cajas de ${line.product.case}: ${line.uncapped} piezas (${cajas(line.uncapped / line.product.case)}).`,
    `Tope de anaquel: ${line.shelfLimit} piezas. Tope por caducidad: ${line.expiryLimit == null ? "no aplica" : `${line.expiryLimit} piezas`}.`,
    `Sugerido: ${line.suggested} piezas (${cajas(line.suggested / line.product.case)}). ${BINDING_TEXT[line.binding]}`,
  ];
  if (units !== line.suggested) steps.push(`Tu pedido: ${units} piezas (${cajas(units / line.product.case)}).`);
  return h("ol", {}, steps.map((s) => h("li", { text: s })));
}

// What the manager decides first, before any line: who delivers, what the order costs and what is missing.
function summaryPanel({ opening, lines, supplierCount, sumTotal }) {
  const delivering = new Set(lines.filter((l) => l.orderable).map((l) => l.product.supplier)).size;
  const figure = (label, value, note, cls = "") => h("div", { class: `fig ${cls}`.trim() }, h("span", {}, label), value, h("small", {}, note));
  const noStock = lines.filter((l) => l.onHand === 0).length;
  return h("section", { class: "panel summary", "aria-label": "Resumen del pedido" },
    figure(opening ? "Entregan en la apertura" : "Entregan mañana", h("b", {}, `${delivering} de ${supplierCount}`), "proveedores"),
    figure("Total", sumTotal, "del pedido"),
    // A new store has nothing on its shelves yet, so "out of stock" would only repeat the whole catalog.
    opening
      ? figure("Por pedir", h("b", {}, String(lines.filter((l) => l.orderable).length)), "productos")
      : figure("Sin existencia", h("b", { id: "out-count" }, String(noStock)), noStock === 1 ? "producto" : "productos", noStock ? "alert" : ""));
}

export async function renderOrder({ root, state, index, backend, mode, stale }) {
  const opening = mode === "apertura";
  const stores = opening ? index.stores.filter((s) => s.opening) : index.stores;
  if (!stores.some((s) => s.id === state.storeId)) state.storeId = stores[0].id;
  // The selection this render is for; state may change again while the files load.
  const storeId = state.storeId;
  const selectedDate = state.date;
  const storeFile = await loadStore(storeId);
  if (stale()) return;
  const store = index.stores.find((s) => s.id === storeId);
  const payload = opening ? storeFile.opening : storeFile.days[selectedDate];
  const date = opening ? payload.date : selectedDate;
  const dayKey = opening ? null : selectedDate;
  const key = orderKey(store.id, dayKey);
  const saved = await backend.get(key);
  if (stale()) return;
  const draft = draftFrom(saved);

  const redraw = () => (state.render ? state.render() : null);
  const storeSelect = h("select", { id: "store", "aria-label": "Tienda", onChange: (e) => { state.storeId = e.target.value; redraw(); } },
    stores.map((s) => h("option", { value: s.id, selected: s.id === storeId }, `${s.id} · ${s.alcaldia} · ${s.name}`)));
  const first = index.dates[0];
  const live = index.live_date ?? null;
  // The replay days, then the latest live day: the days between them have no order lines to show.
  const available = live ? [...index.dates, live] : [...index.dates];
  const last = available.at(-1);
  const isLive = !opening && selectedDate === live;
  const dateInput = h("input", { id: "day", type: "date", min: first, max: last, value: selectedDate, "aria-label": "Día" });
  const dayMessage = h("p", { class: "error", role: "alert" });
  dateInput.addEventListener("change", () => {
    if (!available.includes(dateInput.value)) {
      dayMessage.textContent = `Elige un día entre ${first} y ${index.dates.at(-1)}${live ? `, o el último día en vivo (${live})` : ""}: son las últimas 13 semanas que se pueden repetir.`;
      dateInput.value = selectedDate;
      return;
    }
    dayMessage.textContent = "";
    state.date = dateInput.value;
    redraw();
  });
  const step = (n) => h("button", { class: "secondary", type: "button", "aria-label": n < 0 ? "Día anterior" : "Día siguiente",
    onClick: () => { const next = available[available.indexOf(selectedDate) + n]; if (next) { state.date = next; redraw(); } } }, n < 0 ? "←" : "→");

  const controls = h("div", { class: "panel" },
    h("div", { class: "controls" },
      h("label", {}, "Tienda", storeSelect),
      opening ? null : h("label", {}, "Día del pedido", dateInput),
      opening ? null : h("div", {}, step(-1), " ", step(1))),
    dayMessage,
    h("p", { class: "hint" }, opening
      ? `Primer pedido de ${store.name}, hecho la tarde del ${longDate(date)}, antes de abrir el ${longDate(payload.opens)}. La tienda aún no tiene ventas: el pronóstico sale de las características de su zona (censo y competidores de INEGI).`
      : isLive
        ? `Último día en vivo (${longDate(date)}): el pronóstico es: ${modelName(index.live_forecaster)}, con el anaquel que dejó ese día. La página no muestra el resultado de un día en vivo: el pedido se guarda y se puede exportar.`
        : `Modo repetición: elige un día de las últimas 13 semanas (${first} a ${index.dates.at(-1)}). Después de enviar el pedido se muestra lo que pasó.`));

  if (!payload) {
    root.replaceChildren(controls, h("div", { class: "panel notice" },
      `${store.name} no tiene pedido el ${date}: todavía no tenía 28 días de ventas o el día está fuera de lo que se puede repetir. Elige otro día o la vista Tienda nueva.`));
    return;
  }

  const lines = buildLines(index, payload);
  const dayOfWeek = mondayFirst(date);
  const supplierTabs = index.suppliers.filter((s) => lines.some((l) => l.product.supplier === s.id));
  if (!supplierTabs.some((s) => s.id === state.tab)) state.tab = supplierTabs[0].id;

  const body = h("div", { class: "panel", id: "supplier-panel", role: "tabpanel", "aria-labelledby": `tab-${state.tab}` });
  const outcomeBox = h("div", { class: "panel", id: "outcome", hidden: true });
  const totalEl = h("span", { class: "total", id: "total" });
  const sumTotal = h("b", { id: "sum-total" });
  const summary = summaryPanel({ opening, lines, supplierCount: index.suppliers.length, sumTotal });
  const statusEl = h("span", { role: "status", id: "status", class: "hint" });
  const issueEl = h("span", { id: "issues", class: "error" });
  const tabButtons = h("div", { class: "tabs", role: "tablist", "aria-label": "Proveedores" });
  const rowRefs = new Map();

  const refreshTotals = () => {
    const sums = totals(lines, draft);
    totalEl.textContent = `Total del pedido: ${money(sums.all)}`;
    sumTotal.textContent = pesos(sums.all);
    for (const supplier of supplierTabs) {
      const button = tabButtons.querySelector(`[data-supplier="${supplier.id}"]`);
      button.replaceChildren(h("span", { class: "tn" }, supplier.name), h("span", { class: "sep" }, " · "), h("span", { class: "ta" }, money(sums.bySupplier[supplier.id] || 0)));
    }
    saveButton.disabled = issues(lines, draft).length > 0;
    sendButton.disabled = saveButton.disabled;
    issueEl.textContent = issues(lines, draft).length ? `Falta corregir ${issues(lines, draft).length} línea(s).` : "";
  };

  const updateRow = (line) => {
    const refs = rowRefs.get(line.product.id);
    const edit = draft[line.product.id];
    const units = unitsOf(line, draft);
    const problems = edit ? checkEdit(line, edit) : [];
    const casesBad = edit && (!Number.isInteger(edit.cases) || edit.cases < 0);
    refs.cases.setAttribute("aria-invalid", casesBad ? "true" : "false");
    refs.reason.setAttribute("aria-invalid", problems.some((p) => p.startsWith("Falta")) ? "true" : "false");
    refs.reason.disabled = !isEdited(line, draft) && !(edit && problems.length);
    refs.message.replaceChildren(
      ...problems.map((p) => h("div", { class: "error", text: p })),
      !casesBad && shelfWarning(line, units) ? h("div", { class: "warn", text: shelfWarning(line, units) }) : "",
    );
    refs.amount.textContent = money(line.orderable ? units * line.product.cost : 0);
    refs.row.classList.toggle("edited", Boolean(isEdited(line, draft)));
    refs.detail.replaceChildren(h("td", { colspan: "8" }, detail(index, line, units)));
    refreshTotals();
  };

  const makeRow = (line) => {
    const id = line.product.id;
    const edit = draft[id];
    const cases = h("input", { class: "cases", type: "number", min: "0", step: "1", inputmode: "numeric",
      "aria-label": `Cajas de ${line.product.name}`, value: edit ? edit.cases : line.suggested / line.product.case, disabled: !line.orderable });
    // The buttons write into the same input, so typing and tapping share one validation path.
    const nudge = (n) => () => {
      const current = Number(cases.value);
      cases.value = String(Math.max(0, (Number.isInteger(current) ? current : Math.round(current) || 0) + n));
      cases.dispatchEvent(new Event("input"));
    };
    const stepper = h("div", { class: "stepper" },
      h("button", { type: "button", class: "step", "aria-label": `Una caja menos de ${line.product.name}`, disabled: !line.orderable, onClick: nudge(-1) }, "−"),
      cases,
      h("button", { type: "button", class: "step", "aria-label": `Una caja más de ${line.product.name}`, disabled: !line.orderable, onClick: nudge(1) }, "+"));
    const reason = h("select", { "aria-label": `Motivo para ${line.product.name}`, disabled: true },
      h("option", { value: "" }, "Motivo…"), REASONS.map((r) => h("option", { value: r, selected: edit?.reason === r }, r)));
    const message = h("div");
    const amountEl = h("td", { class: "num", "data-label": "Importe" });
    const detailRow = h("tr", { class: "detail", hidden: true });
    const toggle = h("button", { class: "secondary", type: "button", "aria-expanded": "false", "aria-label": `Por qué ${line.product.name}`,
      onClick: () => { detailRow.hidden = !detailRow.hidden; toggle.setAttribute("aria-expanded", String(!detailRow.hidden)); } }, "Por qué");
    const row = h("tr", { "data-product": id },
      h("td", { class: "prod", "data-label": "Producto" }, line.product.name, !opening && line.onHand === 0 ? h("div", { class: "out" }, "Sin existencia") : null, h("div", { class: "range" }, `${line.product.case} piezas por caja`)),
      h("td", { class: "num fc", "data-label": "Pronóstico" }, `${num(line.median)}`, h("div", { class: "range" }, `rango ${num(line.low)}–${num(line.high)}`)),
      h("td", { class: "num stock", "data-label": "Anaquel" }, line.onHand + (line.inTransit ? ` (+${line.inTransit} en camino)` : "")),
      h("td", { class: "num sugg", "data-label": "Sugerido" }, cajas(line.suggested / line.product.case), h("div", { class: "range" }, `${line.suggested} piezas`)),
      h("td", { class: "cases-cell", "data-label": "Tu pedido (cajas)" }, stepper, message),
      h("td", { "data-label": "Motivo" }, reason),
      amountEl, h("td", { class: "why-cell" }, toggle));
    rowRefs.set(id, { row, cases, reason, message, amount: amountEl, detail: detailRow });
    const touch = () => {
      const value = cases.value === "" ? NaN : Number(cases.value);
      const entry = { cases: value, reason: reason.value };
      if (Number.isFinite(value) && value * line.product.case === line.suggested) {
        reason.value = "";
        delete draft[id];
      } else {
        draft[id] = entry;
        reason.disabled = false;
      }
      outcomeBox.hidden = true;
      updateRow(line);
    };
    cases.addEventListener("input", touch);
    reason.addEventListener("change", touch);
    return [row, detailRow];
  };

  const renderTab = () => {
    const supplier = index.suppliers.find((s) => s.id === state.tab);
    const supplierLines = lines.filter((l) => l.product.supplier === supplier.id);
    const orderable = supplierLines[0].orderable;
    const info = opening
      ? `Llega el día de la apertura (${weekdayName(mondayFirst(payload.opens))}) y cubre ${supplierLines[0].horizon} día(s) hasta la siguiente entrega.`
      : orderable
        ? `El pedido llega mañana (${weekdayName((dayOfWeek + 1) % 7)}) y cubre ${supplierLines[0].horizon} día(s) hasta la siguiente entrega.`
        : `Hoy no se pide a ${supplier.name}: no entrega mañana. Entrega ${supplier.days.map(weekdayName).join(", ")}.`;
    const table = h("table", { class: "order", "aria-label": `Líneas de ${supplier.name}` },
      h("thead", {}, h("tr", {}, h("th", {}, "Producto"), h("th", { class: "num" }, "Pronóstico"), h("th", { class: "num" }, "Anaquel"),
        h("th", { class: "num" }, "Sugerido"), h("th", {}, "Tu pedido (cajas)"), h("th", {}, "Motivo"), h("th", { class: "num" }, "Importe"), h("th", {}, h("span", { class: "sr-only" }, "Por qué")))),
      h("tbody", {}, supplierLines.flatMap(makeRow)));
    body.replaceChildren(h("p", { class: orderable ? "hint" : "notice", text: info }), table);
    supplierLines.forEach(updateRow);
  };

  // Tabs pattern: only the selected tab is in the Tab order; arrows, Home and End move between tabs.
  const selectTab = (id, { focus = false } = {}) => {
    state.tab = id;
    for (const b of tabButtons.children) {
      const on = b.dataset.supplier === id;
      b.setAttribute("aria-selected", String(on));
      b.tabIndex = on ? 0 : -1;
      if (on) {
        body.setAttribute("aria-labelledby", b.id);
        if (focus) b.focus();
      }
    }
    renderTab();
  };
  const moveTab = (event) => {
    const ids = supplierTabs.map((s) => s.id);
    const at = ids.indexOf(state.tab);
    const target = { ArrowRight: (at + 1) % ids.length, ArrowLeft: (at - 1 + ids.length) % ids.length, Home: 0, End: ids.length - 1 }[event.key];
    if (target === undefined) return;
    event.preventDefault();
    selectTab(ids[target], { focus: true });
  };
  for (const supplier of supplierTabs) {
    tabButtons.append(h("button", { role: "tab", type: "button", id: `tab-${supplier.id}`, "data-supplier": supplier.id,
      "aria-selected": String(supplier.id === state.tab), "aria-controls": "supplier-panel", tabindex: supplier.id === state.tab ? "0" : "-1",
      onClick: () => selectTab(supplier.id), onKeydown: moveTab }, h("span", { class: "tn" }, supplier.name)));
  }

  const persist = async () => {
    try {
      await backend.put(key, savedDocument(store.id, dayKey, opening ? "nueva" : "repeticion", lines, draft));
      statusEl.textContent = `Pedido guardado. ${backend.label}.`;
      return true;
    } catch (error) {
      statusEl.textContent = `No se pudo guardar el pedido: ${error.message}`;
      return false;
    }
  };
  const showOutcome = () => {
    const result = outcome(lines, draft);
    const { summary } = result;
    const rows = [["Sugerido", summary.suggested], ["Tu pedido", summary.mine], ["Regla anterior de la tienda", summary.rule]];
    const diff = summary.suggested.cost - summary.mine.cost;
    outcomeBox.replaceChildren(
      h("h2", {}, "Lo que pasó"),
      h("p", { class: "hint" }, `Con las ventas reales de los días que cubre cada pedido (${opening ? "la apertura" : longDate(addDays(date, 1))} en adelante). Es una estimación por pedido: faltante cuesta el margen perdido; el sobrante cuesta la parte que caduca.`),
      h("table", { "aria-label": "Resultado" },
        h("thead", {}, h("tr", {}, h("th", {}, "Pedido"), h("th", { class: "num" }, "Faltante (piezas)"), h("th", { class: "num" }, "Sobrante (piezas)"), h("th", { class: "num" }, "Costo estimado"))),
        h("tbody", {}, rows.map(([name, s]) => h("tr", {}, h("td", {}, name), h("td", { class: "num" }, num(s.lost)), h("td", { class: "num" }, num(s.leftover)), h("td", { class: "num" }, money(s.cost)))))),
      h("p", { id: "verdict" }, result.helped + result.hurt + result.same === 0
        ? "No cambiaste ninguna línea: tu pedido es el sugerido."
        : `Tus cambios: ${result.helped} ayudaron, ${result.hurt} empeoraron y ${result.same} quedaron igual. ` +
          (diff > 0.005 ? `Tu pedido costó ${money(diff)} menos que el sugerido.` : diff < -0.005 ? `Tu pedido costó ${money(-diff)} más que el sugerido.` : "Costó lo mismo que el sugerido.")));
    outcomeBox.hidden = false;
  };
  const saveButton = h("button", { class: "secondary", type: "button", id: "save", onClick: persist }, "Guardar pedido");
  const sendButton = h("button", { class: "primary", type: "button", id: "send", onClick: async () => { if (await persist()) { if (isLive) statusEl.textContent += " Esta página no muestra el resultado de un día en vivo."; else showOutcome(); } } },
    isLive ? "Enviar pedido" : "Enviar pedido y ver qué pasó");
  const csvButton = h("button", { class: "secondary", type: "button", id: "csv", onClick: () =>
    download(`pedido_${store.id}_${dayKey || "apertura"}.csv`, "text/csv;charset=utf-8", toCsv(store.id, date, lines, draft)) }, "Exportar CSV");
  const pdfButton = h("button", { class: "secondary", type: "button", id: "pdf", onClick: async () => {
    const { orderPdf } = await import("./pdf.js");
    orderPdf({ store, date, mode, suppliers: supplierTabs, lines, draft }).save(`pedido_${store.id}_${dayKey || "apertura"}.pdf`);
  } }, "Exportar PDF");

  // The bar is the last child of main so it can stay at the foot of the screen on a phone for the whole order.
  root.replaceChildren(summary, controls, h("div", { class: "panel" }, tabButtons, body,
    h("div", { class: "more" }, csvButton, pdfButton, saveButton)), outcomeBox,
    h("div", { class: "bar" }, h("div", { class: "bar-text" }, totalEl, statusEl, issueEl), sendButton));
  renderTab();
  if (saved && !opening) statusEl.textContent = `Pedido guardado antes. ${backend.label}.`;
}
