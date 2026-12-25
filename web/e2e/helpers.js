import { readFileSync } from "node:fs";

export const DAY = "2026-11-16"; // a Monday: the snack supplier (BOT) delivers Tuesday, so it can be ordered
export const STORE = "S001";

export async function openOrder(page) {
  await page.goto("/");
  await page.locator("#store").selectOption(STORE);
  await page.locator("#day").fill(DAY);
  await page.getByRole("tab", { name: /Botanas/ }).click();
  await page.locator("tbody tr[data-product]").first().waitFor();
}

export function firstLine(page) {
  return page.locator("tbody tr[data-product]").first();
}

export async function fileText(download, encoding = "latin1") {
  return readFileSync(await download.path(), encoding);
}

export const money = (n) => n.toLocaleString("es-MX", { style: "currency", currency: "MXN" });

// Intent (DEP-20 endurecer-pagina): the page declares what it may load; the console must stay free of its violations.
export function watchPolicy(page) {
  const problems = [];
  page.on("console", (message) => {
    if (message.type() === "error" || /content security policy/i.test(message.text())) problems.push(message.text());
  });
  page.on("pageerror", (error) => problems.push(error.message));
  return problems;
}

export const VIEWS = ["Pedido del día", "Tienda nueva", "Piloto", "Vista regional"];

export async function visitEveryView(page) {
  for (const name of VIEWS) {
    await page.getByRole("button", { name, exact: true }).click();
    await page.locator("main").waitFor();
    await page.waitForTimeout(500);
  }
  await page.locator("#map[data-drawn='100']").waitFor();
}

// The sentence below the footer button is the visible proof that the delete ran.
export async function deleteSavedOrders(page) {
  page.once("dialog", (dialog) => dialog.accept());
  await page.getByRole("button", { name: "Borrar mis pedidos guardados" }).click();
  await page.locator("#clear-status").filter({ hasText: "se borraron" }).waitFor();
}
