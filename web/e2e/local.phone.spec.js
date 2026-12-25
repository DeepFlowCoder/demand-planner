import { expect, test } from "@playwright/test";
import { readFileSync } from "node:fs";
import { DAY, STORE, firstLine, openOrder } from "./helpers.js";

// Intent: DEP-20 part pedido-telefono. A manager on a 390 px phone places a whole order without scrolling
// sideways and with the total and "Enviar pedido" always in view.
const data = (path) => JSON.parse(readFileSync(new URL(`../dist/data/${path}`, import.meta.url)));
const PHONE = { width: 390, height: 844 };

const noSideScroll = (page) => page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth);
const sendInView = (page) =>
  page.locator("#send").evaluate((el) => {
    const box = el.getBoundingClientRect();
    return box.top >= 0 && box.bottom <= window.innerHeight && box.width > 0;
  });

test("a manager places a complete order on a 390 px phone", async ({ page }) => {
  await page.setViewportSize(PHONE);
  await openOrder(page);

  // The summary comes first and says who delivers tomorrow, the total and what is out of stock.
  const summary = page.getByRole("region", { name: "Resumen del pedido" });
  await expect(summary).toContainText("Entregan mañana");
  await expect(summary).toContainText("Sin existencia");
  expect(await noSideScroll(page)).toBe(true);

  // Enviar pedido is in view at the top, in the middle and at the end of the page.
  for (const fraction of [0, 0.5, 1]) {
    await page.evaluate((f) => window.scrollTo(0, (document.documentElement.scrollHeight - window.innerHeight) * f), fraction);
    expect(await sendInView(page)).toBe(true);
  }
  await page.evaluate(() => window.scrollTo(0, 0));

  // A line is compact and every control the manager touches is at least 44 px.
  const row = firstLine(page);
  expect((await row.boundingBox()).height).toBeLessThan(200);
  const small = await page.evaluate(() =>
    [...document.querySelectorAll("button, select, input")]
      .filter((el) => el.getBoundingClientRect().width > 0 && !el.disabled)
      .filter((el) => el.getBoundingClientRect().height < 43.5 && getComputedStyle(el).visibility !== "hidden")
      .map((el) => el.getAttribute("aria-label") || el.id || el.textContent.trim()));
  expect(small).toEqual([]);

  // Two taps on + add two cases; the total rises by exactly two cases at cost and the reason becomes required.
  const index = data("index.json");
  const position = index.products.findIndex((p) => p.supplier === "BOT");
  const product = index.products[position];
  const suggested = data(`stores/${STORE}.json`).days[DAY].su[position] / product.case;
  const parse = (t) => Number(t.replace(/[^0-9.]/g, ""));
  const was = parse(await page.locator("#total").textContent());
  await row.getByRole("button", { name: /^Una caja más/ }).click();
  await row.getByRole("button", { name: /^Una caja más/ }).click();
  await expect(row.locator("input.cases")).toHaveValue(String(suggested + 2));
  expect(parse(await page.locator("#total").textContent()) - was).toBeCloseTo(2 * product.case * product.cost, 2);
  await expect(page.locator("#send")).toBeDisabled();
  await row.locator("select").selectOption("Promoción");
  await expect(page.locator("#send")).toBeEnabled();
  expect(parse(await page.locator("#sum-total").textContent())).toBe(Math.round(parse(await page.locator("#total").textContent())));

  // Por qué opens the breakdown; Enviar shows what happened without leaving the bar's reach.
  await row.getByRole("button", { name: /^Por qué/ }).click();
  await expect(page.locator("tr.detail:not([hidden])")).toContainText("Tu pedido:");
  await page.locator("#send").click();
  await expect(page.locator("#outcome")).toBeVisible();
  await expect(page.locator("#status")).toContainText("Pedido guardado");
  expect(await sendInView(page)).toBe(true);
  expect(await noSideScroll(page)).toBe(true);
});

test("Tienda nueva fits a 390 px phone with the summary and the fixed bar", async ({ page }) => {
  await page.setViewportSize(PHONE);
  await page.goto("/");
  await page.getByRole("button", { name: "Tienda nueva" }).click();
  await page.locator("tbody tr[data-product]").first().waitFor();
  await expect(page.getByRole("region", { name: "Resumen del pedido" })).toContainText("Entregan en la apertura");
  expect(await noSideScroll(page)).toBe(true);
  await page.evaluate(() => window.scrollTo(0, document.documentElement.scrollHeight / 2));
  expect(await sendInView(page)).toBe(true);
});

test("the pilot names each forecaster in words, with its technical name in parentheses", async ({ page }) => {
  await page.goto("/");
  await page.getByRole("button", { name: "Piloto" }).click();
  await page.locator("svg.pilot-chart").first().waitFor();
  const record = JSON.parse(readFileSync(new URL("../dist/data/live.json", import.meta.url)));
  const text = await page.locator("main").innerText();
  expect(text).toContain(`(${record.champion})`);
  for (const c of record.comparison) expect(text).toContain(`(${c.challenger})`);
  expect(text).not.toMatch(/(^|[^(\w-])(autoets|lightgbm|seasonal-naive|stockout-aware-naive|manager-last-week)([^)\w-]|$)/m);
});
