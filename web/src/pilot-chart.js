// The pilot's two charts as plain SVG. Rules: one accent for the pilot and grey for the control, direct labels
// instead of a legend, a domain that covers every value, and annotation text with a halo so no line crosses it.
const NS = "http://www.w3.org/2000/svg";

function el(tag, attrs = {}, ...children) {
  const node = document.createElementNS(NS, tag);
  for (const [key, value] of Object.entries(attrs)) node.setAttribute(key, value);
  for (const child of children.flat()) if (child != null) node.append(child.nodeType ? child : document.createTextNode(child));
  return node;
}

const pesos = (n) => n.toLocaleString("es-MX", { style: "currency", currency: "MXN", maximumFractionDigits: 0 });
const pesos2 = (n) => n.toLocaleString("es-MX", { style: "currency", currency: "MXN", minimumFractionDigits: 2, maximumFractionDigits: 2 });
const shortDate = (iso) => new Date(`${iso}T00:00:00Z`).toLocaleDateString("es-MX", { day: "numeric", month: "short", timeZone: "UTC" });

// Mean over the last `window` points, so the weekly rhythm that both arms share does not hide the gap between them.
export function trailingMean(values, window = 7) {
  return values.map((_, i) => {
    const slice = values.slice(Math.max(0, i - window + 1), i + 1);
    return slice.reduce((a, b) => a + b, 0) / slice.length;
  });
}

function niceTicks(lo, hi, count = 4) {
  const raw = (hi - lo) / count;
  const base = 10 ** Math.floor(Math.log10(raw));
  const step = [1, 2, 2.5, 5, 10].map((m) => m * base).find((s) => s >= raw);
  const start = Math.floor(lo / step) * step;
  const ticks = [];
  for (let t = start; t <= hi + step * 0.999; t += step) ticks.push(Math.round(t * 1e6) / 1e6);
  return ticks;
}

// Charts are drawn at the real pixel width of their container (viewBox = pixels), so type keeps its size on a phone
// instead of shrinking with the drawing. `draw(width)` runs once at a default width and again whenever the box resizes.
function responsive(className, draw) {
  const wrap = document.createElement("div");
  wrap.className = className;
  let last = 0;
  const render = (width) => {
    const w = Math.max(220, Math.round(width));
    if (w === last) return;
    last = w;
    wrap.replaceChildren(...[draw(w)].flat());
  };
  render(720);
  if (typeof ResizeObserver !== "undefined") new ResizeObserver(([entry]) => render(entry.contentRect.width)).observe(wrap);
  return wrap;
}

/** Cost per store per day of each arm, 7-day mean, with the first live day marked. rows: {date, pilot, control}. */
export function seriesChart(allRows, startDate) {
  // The first six means cover fewer than seven days, so they average a different mix of weekdays than the rest; they are computed but not drawn.
  const pilot = trailingMean(allRows.map((r) => r.pilot)).slice(6);
  const control = trailingMean(allRows.map((r) => r.control)).slice(6);
  const rows = allRows.slice(6);
  const all = [...pilot, ...control];
  const ticks = niceTicks(Math.min(...all), Math.max(...all));
  const yLo = ticks[0], yHi = ticks.at(-1);
  const split = rows.findIndex((r) => r.date >= startDate);
  const end = rows.length - 1;
  return responsive("pilot-chart-wrap", (width) => {
    const narrow = width < 560;
    const height = Math.round(Math.max(220, Math.min(340, width * 0.36)));
    const m = { top: 18, right: narrow ? 62 : 68, bottom: 30, left: narrow ? 40 : 48 };
    const iw = width - m.left - m.right, ih = height - m.top - m.bottom;
    const x = (i) => m.left + (i / end) * iw;
    const y = (v) => m.top + ih - ((v - yLo) / (yHi - yLo)) * ih;
    const path = (values) => values.map((v, i) => `${i ? "L" : "M"}${x(i).toFixed(1)},${y(v).toFixed(1)}`).join("");
    const svg = el("svg", { viewBox: `0 0 ${width} ${height}`, width, height, role: "img", class: "pilot-chart",
      "aria-label": `Costo diario por tienda de las tiendas piloto y de control, promedio de siete días, del ${shortDate(rows[0].date)} al ${shortDate(rows.at(-1).date)}` });
    for (const t of ticks) {
      svg.append(el("line", { x1: m.left, x2: width - m.right, y1: y(t), y2: y(t), class: "grid" }),
        el("text", { x: m.left - 8, y: y(t) + 4, "text-anchor": "end", class: "tick" }, pesos(t)));
    }
    // The last date is dropped when it would touch the label of the first live day; the subtitle names the range.
    const dateTicks = [0, Math.floor(split / 2), split, end].filter((i, k, list) => i >= 0 && list.indexOf(i) === k && !(i === end && split > 0 && x(end) - x(split) < 72));
    for (const i of dateTicks) {
      svg.append(el("text", { x: x(i), y: height - 8, "text-anchor": i === end ? "end" : i === 0 ? "start" : "middle", class: "tick" }, shortDate(rows[i].date)));
    }
    if (split > 0) {
      svg.append(el("line", { x1: x(split), x2: x(split), y1: m.top, y2: m.top + ih, class: "start" }),
        el("text", { x: x(split) - 6, y: m.top + 11, "text-anchor": "end", class: "note" }, "Empieza el piloto"));
    }
    svg.append(el("path", { d: path(control), class: "line control" }), el("path", { d: path(pilot), class: "line pilot" }));
    // Direct labels sit at the line ends and are pushed apart when the two lines finish close together.
    let yp = y(pilot[end]) + 4, yc = y(control[end]) + 4;
    if (Math.abs(yp - yc) < 16) { const mid = (yp + yc) / 2, below = pilot[end] < control[end] ? 1 : -1; yp = mid + 8 * below; yc = mid - 8 * below; }
    svg.append(el("text", { x: x(end) + 8, y: yp, class: "label pilot" }, "Piloto"),
      el("text", { x: x(end) + 8, y: yc, class: "label control" }, "Control"));
    const mark = el("g", { class: "mark", opacity: 0 }, el("line", { y1: m.top, y2: m.top + ih }), el("circle", { r: 4, class: "dot pilot" }), el("circle", { r: 4, class: "dot control" }));
    svg.append(mark);
    const hit = el("rect", { x: m.left, y: m.top, width: iw, height: ih, fill: "transparent" });
    svg.append(hit);
    const tip = document.createElement("div");
    tip.className = "pilot-tip";
    tip.hidden = true;
    hit.addEventListener("pointermove", (event) => {
      const box = svg.getBoundingClientRect();
      const px = ((event.clientX - box.left) / box.width) * width;
      const i = Math.max(0, Math.min(end, Math.round(((px - m.left) / iw) * end)));
      mark.setAttribute("opacity", 1);
      mark.firstChild.setAttribute("x1", x(i)); mark.firstChild.setAttribute("x2", x(i));
      const [dotP, dotC] = [mark.children[1], mark.children[2]];
      dotP.setAttribute("cx", x(i)); dotP.setAttribute("cy", y(pilot[i]));
      dotC.setAttribute("cx", x(i)); dotC.setAttribute("cy", y(control[i]));
      tip.hidden = false;
      tip.textContent = `${shortDate(rows[i].date)}: piloto ${pesos2(pilot[i])}, control ${pesos2(control[i])}`;
      const half = tip.offsetWidth / 2;
      tip.style.left = `${Math.max(half, Math.min(width - half, x(i)))}px`;
    });
    hit.addEventListener("pointerleave", () => { mark.setAttribute("opacity", 0); tip.hidden = true; });
    return [svg, tip];
  });
}

/** Intervals of pesos saved per store per day, one row each, with zero marked. rows: {label, value, ci:[lo,hi], hero}. */
export function intervalChart(rows) {
  const lo = Math.min(0, ...rows.map((r) => r.ci[0])), hi = Math.max(0, ...rows.map((r) => r.ci[1]));
  const ticks = niceTicks(lo, hi, 4);
  const xLo = ticks[0], xHi = ticks.at(-1);
  return responsive("pilot-chart-wrap", (width) => {
    // Below 560 px the row labels would squeeze the plot, so each label goes on its own line above its interval.
    const narrow = width < 560;
    const rowHeight = narrow ? 58 : 52;
    const m = narrow ? { top: 6, right: 20, bottom: 30, left: 16 } : { top: 14, right: 28, bottom: 30, left: 196 };
    const height = m.top + rows.length * rowHeight + m.bottom;
    const iw = width - m.left - m.right;
    const x = (v) => m.left + ((v - xLo) / (xHi - xLo)) * iw;
    const svg = el("svg", { viewBox: `0 0 ${width} ${height}`, width, height, role: "img", class: "pilot-chart",
      "aria-label": rows.map((r) => `${r.label}: ${pesos2(r.value)} por tienda y día, intervalo ${pesos2(r.ci[0])} a ${pesos2(r.ci[1])}`).join(". ") });
    for (const t of ticks) {
      svg.append(el("line", { x1: x(t), x2: x(t), y1: m.top, y2: height - m.bottom, class: t === 0 ? "zero" : "grid" }),
        el("text", { x: x(t), y: height - 10, "text-anchor": "middle", class: "tick" }, pesos(t)));
    }
    rows.forEach((r, i) => {
      const arm = r.hero ? "pilot" : "control";
      const top = m.top + i * rowHeight;
      const cy = narrow ? top + 40 : top + rowHeight / 2 + 6;
      if (narrow) {
        svg.append(el("text", { x: m.left + 8, y: top + 22, class: `label ${arm}` }, r.label),
          el("text", { x: width - m.right, y: top + 22, "text-anchor": "end", class: "note strong" }, pesos2(r.value)));
      } else {
        svg.append(el("text", { x: m.left - 14, y: cy + 4, "text-anchor": "end", class: `label ${arm}` }, r.label),
          el("text", { x: x(r.value), y: cy - 12, "text-anchor": "middle", class: "note" }, pesos2(r.value)));
      }
      svg.append(el("line", { x1: x(r.ci[0]), x2: x(r.ci[1]), y1: cy, y2: cy, class: `interval ${arm}` }),
        el("circle", { cx: x(r.value), cy, r: narrow ? 5 : 6, class: `dot ${arm}` }));
    });
    return svg;
  });
}
