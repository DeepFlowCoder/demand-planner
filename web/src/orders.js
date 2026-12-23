// Order lines of one store and day, the manager's edits, totals and the verdict on each edit.
import { windowCost } from "./outcome.js";

export const REASONS = [
  "Evento o fiesta cerca",
  "Promoción",
  "Conteo del anaquel distinto",
  "Producto sin movimiento",
  "Pedido urgente",
  "Otro",
];
export const EPSILON = 0.005; // MXN; below this two orders cost the same

export function buildLines(index, payload) {
  return index.products.map((product, i) => ({
    i,
    product,
    horizon: payload.h[i],
    orderable: payload.ok[i] === 1,
    low: payload.lo[i],
    median: payload.md[i],
    high: payload.hi[i],
    serviceDemand: payload.sd[i],
    onHand: payload.oh[i],
    inTransit: payload.it[i],
    target: payload.tg[i],
    need: payload.ne[i],
    uncapped: payload.un[i],
    shelfLimit: payload.sh[i],
    expiryLimit: payload.ex[i],
    suggested: payload.su[i],
    binding: index.binding[payload.bd[i]],
    demand: payload.D ? payload.D[i] : null, // the latest live day's demand is not known yet
    rule: payload.ru[i],
  }));
}

export const serviceLevel = (line) => line.product.level;

// A draft maps product id -> { cases, reason }. A line without an entry, or with cases that are not a whole
// number of zero or more, counts as the suggestion; checkEdit reports the second case so it cannot be saved.
export function unitsOf(line, draft) {
  const edit = draft[line.product.id];
  return edit && Number.isInteger(edit.cases) && edit.cases >= 0 ? edit.cases * line.product.case : line.suggested;
}

export function checkEdit(line, edit) {
  const problems = [];
  if (!Number.isInteger(edit.cases) || edit.cases < 0) problems.push("Escribe un número entero de cajas, cero o más.");
  else if (edit.cases * line.product.case !== line.suggested && !(edit.reason || "").trim()) {
    problems.push("Falta el motivo del cambio.");
  }
  return problems;
}

export function shelfWarning(line, units) {
  const total = units + line.onHand + line.inTransit;
  return total > line.product.capacity ? `Supera el tope del anaquel (${line.product.capacity} piezas).` : "";
}

export const isEdited = (line, draft) => draft[line.product.id] && unitsOf(line, draft) !== line.suggested;

export function issues(lines, draft) {
  return lines.flatMap((line) => {
    const edit = draft[line.product.id];
    return edit ? checkEdit(line, edit).map((message) => ({ line, message })) : [];
  });
}

export function amount(line, units) {
  return units * line.product.cost;
}

export function totals(lines, draft) {
  const bySupplier = {};
  let all = 0;
  for (const line of lines) {
    const value = amount(line, line.orderable ? unitsOf(line, draft) : 0);
    bySupplier[line.product.supplier] = (bySupplier[line.product.supplier] || 0) + value;
    all += value;
  }
  return { bySupplier, all };
}

function scored(line, units) {
  return windowCost({
    supply: line.onHand + line.inTransit,
    units,
    demand: line.demand,
    horizon: line.horizon,
    margin: line.product.price - line.product.cost,
    unitCost: line.product.cost,
    life: line.product.life,
  });
}

// What each order would have cost on the days it covered, for the lines that can be ordered that day.
export function outcome(lines, draft) {
  const rows = lines
    .filter((line) => line.orderable || line.rule > 0 || line.suggested > 0)
    .map((line) => {
      const units = unitsOf(line, draft);
      return {
        line,
        suggested: scored(line, line.suggested),
        mine: scored(line, units),
        rule: scored(line, line.rule),
        edited: units !== line.suggested,
      };
    });
  const sum = (key, field) => rows.reduce((acc, row) => acc + row[key][field], 0);
  const summary = {};
  for (const key of ["suggested", "mine", "rule"]) {
    summary[key] = { lost: sum(key, "lost"), leftover: sum(key, "leftover"), cost: sum(key, "cost") };
  }
  return { rows, summary, ...verdicts(rows) };
}

export function verdicts(rows) {
  const out = { helped: 0, hurt: 0, same: 0 };
  for (const row of rows) {
    if (!row.edited) continue;
    const gain = row.suggested.cost - row.mine.cost;
    if (gain > EPSILON) out.helped += 1;
    else if (gain < -EPSILON) out.hurt += 1;
    else out.same += 1;
  }
  return out;
}

export function savedDocument(store, date, mode, lines, draft) {
  const edits = lines
    .filter((line) => isEdited(line, draft))
    .map((line) => ({
      p: line.product.id,
      cases: draft[line.product.id].cases,
      suggested: line.suggested / line.product.case,
      reason: draft[line.product.id].reason || "",
    }));
  return { v: 1, store, date: date || "apertura", mode, edits, savedAt: new Date().toISOString() };
}

// Borough error over the stores that pass the filter: summed forecast over summed true demand, minus one.
export function pooledError({ forecast, truth }) {
  return forecast / truth - 1;
}

export function draftFrom(doc) {
  const draft = {};
  for (const edit of Array.isArray(doc?.edits) ? doc.edits : []) {
    if (edit && typeof edit.p === "string") draft[edit.p] = { cases: edit.cases, reason: typeof edit.reason === "string" ? edit.reason : "" };
  }
  return draft;
}
