import { amount, unitsOf } from "./orders.js";

const COLUMNS = [
  "tienda", "fecha", "proveedor", "producto_id", "producto", "piezas_por_caja",
  "sugerido_piezas", "pedido_cajas", "pedido_piezas", "motivo", "costo_unitario_mxn", "importe_mxn",
];

// A spreadsheet runs a text cell that starts with one of these as a formula; the apostrophe makes it plain text.
export const FORMULA_START = /^[=+\-@\t\r]/;

export const cell = (value) => {
  let text = String(value ?? "");
  if (typeof value === "string" && FORMULA_START.test(text)) text = `'${text}`;
  return /[",\n\r]/.test(text) ? `"${text.replaceAll('"', '""')}"` : text;
};

// Lines the supplier would receive or that the suggestion asked for; datos ficticios come first in the file.
export function orderRows(storeId, date, lines, draft) {
  return lines
    .filter((line) => line.orderable && (unitsOf(line, draft) > 0 || line.suggested > 0))
    .map((line) => {
      const units = unitsOf(line, draft);
      return [
        storeId, date, line.product.supplier, line.product.id, line.product.name, line.product.case,
        line.suggested, units / line.product.case, units, draft[line.product.id]?.reason || "",
        line.product.cost.toFixed(2), amount(line, units).toFixed(2),
      ];
    });
}

export function toCsv(storeId, date, lines, draft) {
  const rows = [["# DATOS FICTICIOS: tiendas, ventas y pedidos inventados"], COLUMNS, ...orderRows(storeId, date, lines, draft)];
  return "﻿" + rows.map((row) => row.map(cell).join(",")).join("\r\n") + "\r\n";
}
