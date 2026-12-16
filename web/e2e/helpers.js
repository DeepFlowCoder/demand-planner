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
