import { jsPDF } from "jspdf";
import { orderRows } from "./csv.js";
import { totals } from "./orders.js";

const money = (n) => n.toLocaleString("es-MX", { style: "currency", currency: "MXN" });

export function orderPdf({ store, date, mode, suppliers, lines, draft }) {
  const doc = new jsPDF({ unit: "pt", format: "letter" });
  const left = 40;
  let y = 48;
  const banner = () => {
    doc.setFont("helvetica", "bold").setFontSize(9).setTextColor(180, 60, 20);
    doc.text("DATOS FICTICIOS: tiendas, ventas y pedidos inventados", left, 28);
    doc.setTextColor(0);
  };
  const line = (text, size = 10, bold = false) => {
    if (y > 740) {
      doc.addPage();
      y = 48;
      banner();
    }
    doc.setFont("helvetica", bold ? "bold" : "normal").setFontSize(size);
    doc.text(text, left, y);
    y += size + 5;
  };
  banner();
  line(`Pedido sugerido - ${store.name} (${store.alcaldia})`, 15, true);
  line(mode === "apertura" ? `Primer pedido, antes de abrir el ${date}` : `Pedido del ${date}`, 11);
  y += 6;
  const sums = totals(lines, draft);
  for (const supplier of suppliers) {
    const rows = orderRows(store.id, date, lines.filter((l) => l.product.supplier === supplier.id), draft);
    if (!rows.length) continue;
    line(`${supplier.name}  -  ${money(sums.bySupplier[supplier.id] || 0)}`, 12, true);
    for (const r of rows) {
      const note = r[9] ? `  (${r[9]})` : "";
      line(`${r[4]}: ${r[7]} cajas de ${r[5]} = ${r[8]} piezas, sugerido ${r[6]}${note}  ${money(Number(r[11]))}`, 9);
    }
    y += 6;
  }
  line(`Total del pedido: ${money(sums.all)}`, 13, true);
  return doc;
}
