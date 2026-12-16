export function h(tag, props = {}, ...children) {
  const el = document.createElement(tag);
  for (const [key, value] of Object.entries(props || {})) {
    if (value === false || value == null) continue;
    if (key.startsWith("on")) el.addEventListener(key.slice(2).toLowerCase(), value);
    else if (key === "class") el.className = value;
    else if (key === "text") el.textContent = value;
    else el.setAttribute(key, value === true ? "" : value);
  }
  for (const child of children.flat()) {
    if (child != null && child !== false) el.append(child.nodeType ? child : document.createTextNode(String(child)));
  }
  return el;
}

export const money = (n) => n.toLocaleString("es-MX", { style: "currency", currency: "MXN", maximumFractionDigits: 2 });
export const num = (n) => n.toLocaleString("es-MX", { maximumFractionDigits: 1 });
const WEEKDAYS = ["lun", "mar", "mié", "jue", "vie", "sáb", "dom"];
export const weekdayName = (dow) => WEEKDAYS[dow];

const parse = (iso) => {
  const [y, m, d] = iso.split("-").map(Number);
  return new Date(Date.UTC(y, m - 1, d));
};
export const mondayFirst = (iso) => (parse(iso).getUTCDay() + 6) % 7;
export const addDays = (iso, n) => new Date(parse(iso).getTime() + n * 864e5).toISOString().slice(0, 10);
export const longDate = (iso) =>
  parse(iso).toLocaleDateString("es-MX", { weekday: "long", day: "numeric", month: "long", year: "numeric", timeZone: "UTC" });

export function download(name, type, content) {
  const url = URL.createObjectURL(new Blob([content], { type }));
  const a = h("a", { href: url, download: name });
  document.body.append(a);
  a.click();
  a.remove();
  URL.revokeObjectURL(url);
}

export const cajas = (n) => `${n} ${n === 1 ? "caja" : "cajas"}`;
