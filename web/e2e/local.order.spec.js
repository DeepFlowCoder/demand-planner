import { expect, test } from "@playwright/test";
import { readFileSync, writeFileSync } from "node:fs";
import { DAY, STORE, deleteSavedOrders, fileText, firstLine, openOrder, visitEveryView, watchPolicy } from "./helpers.js";

const data = (path) => JSON.parse(readFileSync(new URL(`../dist/data/${path}`, import.meta.url)));

test("a manager repeats a day, edits a line with a reason, exports and sees what happened", async ({ page }) => {
  await openOrder(page);
  await expect(page.locator("#fictitious")).toBeVisible();

  // The suggestion of the first snack line, read from the precomputed file, is what the page must show.
  const index = data("index.json");
  const payload = data(`stores/${STORE}.json`).days[DAY];
  const position = index.products.findIndex((p) => p.supplier === "BOT");
  const product = index.products[position];
  const suggestedCases = payload.su[position] / product.case;
  const row = firstLine(page);
  await expect(row).toContainText(product.name);
  await expect(row.locator("input.cases")).toHaveValue(String(suggestedCases));
  const wasTotal = await page.locator("#total").textContent();

  // A change without a reason cannot be saved.
  const edited = suggestedCases + 2;
  await row.locator("input.cases").fill(String(edited));
  await expect(row).toContainText("Falta el motivo");
  await expect(page.locator("#save")).toBeDisabled();
  await expect(page.locator("#send")).toBeDisabled();

  await row.locator("select").selectOption("Promoción");
  await expect(row).not.toContainText("Falta el motivo");
  await expect(page.locator("#save")).toBeEnabled();
  const newTotal = await page.locator("#total").textContent();
  expect(newTotal).not.toBe(wasTotal);
  // Two more cases at unit cost raise the total by exactly 2 * case * cost.
  const parse = (t) => Number(t.replace(/[^0-9.]/g, ""));
  expect(parse(newTotal) - parse(wasTotal)).toBeCloseTo(2 * product.case * product.cost, 2);

  // The breakdown explains every number.
  await row.getByRole("button", { name: /^Por qué/ }).click();
  await expect(page.locator("tr.detail:not([hidden])")).toContainText("Más exhibición mínima 1");
  await expect(page.locator("tr.detail:not([hidden])")).toContainText(
    `nivel de servicio de este producto (${Math.round(product.level * 100)} de cada 100 días`,
  );
  await expect(page.locator("tr.detail:not([hidden])")).toContainText(`Tu pedido: ${edited * product.case} piezas`);

  // CSV carries the edited quantity and the reason.
  const [csv] = await Promise.all([page.waitForEvent("download"), page.locator("#csv").click()]);
  expect(csv.suggestedFilename()).toBe(`pedido_${STORE}_${DAY}.csv`);
  const csvText = (await fileText(csv, "utf8")).replace(/^\ufeff/, "");
  expect(csvText).toContain("DATOS FICTICIOS");
  expect(csvText).toContain(`${STORE},${DAY},BOT,${product.id},`);
  expect(csvText).toContain(`${edited},${edited * product.case},Promoción`);

  // PDF is a real document naming the store and the product.
  const [pdf] = await Promise.all([page.waitForEvent("download"), page.locator("#pdf").click()]);
  const pdfText = await fileText(pdf);
  expect(pdfText.startsWith("%PDF-")).toBe(true);
  expect(pdfText).toContain("DATOS FICTICIOS");
  expect(pdfText).toContain(product.name);
  // The edited quantity and the suggestion it replaced are both on the page.
  expect(pdfText).toContain(`${edited} cajas de ${product.case} = ${edited * product.case} piezas, sugerido ${payload.su[position]}`);
  if (process.env.SHOTS) writeFileSync(`${process.env.SHOTS}/pdf-text.txt`, pdfText);

  // Sending saves and reveals what happened.
  await page.locator("#send").click();
  await expect(page.locator("#outcome")).toBeVisible();
  await expect(page.locator("#outcome")).toContainText("Tus cambios: ");

  // The edit survives a reload.
  await openOrder(page);
  await expect(firstLine(page).locator("input.cases")).toHaveValue(String(edited));
  await expect(firstLine(page).locator("select")).toHaveValue("Promoción");
  await expect(page.locator("#status")).toContainText("Pedido guardado antes");
  await page.screenshot({ path: process.env.SHOTS ? `${process.env.SHOTS}/pedido-editado.png` : undefined });
});

test("negative or fractional cases and days outside the last 13 weeks are refused", async ({ page }) => {
  await openOrder(page);
  const row = firstLine(page);
  const index = data("index.json");
  const position = index.products.findIndex((p) => p.supplier === "BOT");
  const product = index.products[position];
  const suggestedAmount = (data(`stores/${STORE}.json`).days[DAY].su[position] * product.cost).toLocaleString("es-MX", { style: "currency", currency: "MXN" });
  await row.locator("input.cases").fill("-1");
  await expect(row).toContainText("entero de cajas");
  // An invalid quantity is counted as the suggestion everywhere, not as zero.
  await expect(row.locator("td.num").last()).toHaveText(suggestedAmount);
  await expect(page.locator("#save")).toBeDisabled();
  await row.locator("input.cases").fill("1.5");
  await expect(row).toContainText("entero de cajas");

  await page.locator("#day").fill("2026-01-05");
  await expect(page.getByRole("alert").filter({ hasText: "últimas 13 semanas" })).toBeVisible();
  await expect(page.locator("#day")).toHaveValue(DAY);
});

test("a supplier that does not deliver tomorrow is not ordered", async ({ page }) => {
  await openOrder(page);
  await page.getByRole("tab", { name: /Bebidas/ }).click();
  await expect(page.locator(".notice").first()).toContainText("Hoy no se pide a Bebidas Ficticias");
  await expect(page.locator("input.cases").first()).toBeDisabled();
  await page.locator("tbody tr[data-product]").first().getByRole("button", { name: /^Por qué/ }).click();
  await expect(page.locator("tr.detail:not([hidden])")).toContainText("hasta su siguiente entrega programada");
  await expect(page.locator("tr.detail:not([hidden])")).not.toContainText("después de la que llega mañana");
});

test("new-store mode shows the first order before opening; a mature store never does", async ({ page }) => {
  await openOrder(page);
  await expect(page.getByText("Primer pedido de")).toHaveCount(0);
  await page.getByRole("button", { name: "Tienda nueva" }).click();
  await expect(page.getByText(/Primer pedido de .*, hecho la tarde del/)).toBeVisible();
  await expect(page.locator("#day")).toHaveCount(0);
  await expect(page.locator("#fictitious")).toBeVisible();
  const options = await page.locator("#store option").count();
  expect(options).toBe(33);
  await page.locator("tbody tr[data-product]").first().locator("input.cases").fill("9");
  await expect(page.locator("tbody tr[data-product]").first()).toContainText("Falta el motivo");
});

test("the regional map draws stores, filters, and counts the visitor's own helpful changes", async ({ page }) => {
  // Save one edit whose effect is computed by hand from the data: the first snack line, two cases more.
  await openOrder(page);
  const index = data("index.json");
  const payload = data(`stores/${STORE}.json`).days[DAY];
  const position = index.products.findIndex((p) => p.supplier === "BOT");
  const product = index.products[position];
  const base = payload.su[position];
  const row = firstLine(page);
  await row.locator("input.cases").fill(String(base / product.case + 2));
  await row.locator("select").selectOption("Evento o fiesta cerca");
  await page.locator("#save").click();
  await expect(page.locator("#status")).toContainText("Pedido guardado");

  // Worked by hand for this seeded line (P020: 24 pieces suggested, 72 ordered): the suggestion
  // leaves 5.10 MXN of lost margin and leftovers, the edit 14.52 MXN, so the change hurt.
  const expected = "0 ayudaron, 1 empeoraron";

  await page.getByRole("button", { name: "Vista regional" }).click();
  const map = page.locator("#map");
  await expect(map).toHaveAttribute("data-ready", "true");
  await expect(map).toHaveAttribute("data-stores", "100");
  await expect(page.locator("#fictitious")).toBeVisible();
  await expect(page.locator("#helped")).toContainText(`De 1 cambio(s) en 1 pedido(s), ${expected}`);
  await expect(map.locator("canvas")).toBeVisible();
  await expect(map).toHaveAttribute("data-drawn", "100");
  await page.screenshot({ path: process.env.SHOTS ? `${process.env.SHOTS}/region-faltantes.png` : undefined, fullPage: true });

  await page.locator("#metric").selectOption("waste");
  await expect(page.locator("table[aria-label='Alcaldías'] thead")).toContainText("Merma");
  await page.locator("#metric").selectOption("error");
  await expect(page.locator("table[aria-label='Alcaldías'] thead")).toContainText("Error del pronóstico");

  await page.locator("#borough").selectOption("Iztapalapa");
  await expect(map).toHaveAttribute("data-stores", "22");
  await expect(page.locator("table[aria-label='Alcaldías'] tbody tr")).toHaveCount(1);
  const errorCell = page.locator("table[aria-label='Alcaldías'] tbody td").nth(2);
  await expect(errorCell).toHaveText("-15 %"); // 22 stores pooled: forecast over true demand minus one, worked out from the data
  await page.locator("#only-new").check();
  await expect(map).toHaveAttribute("data-stores", "6");
  await expect(errorCell).toHaveText("-11 %"); // the same borough re-pooled over its 6 stores opened since 2025
  await page.locator("#only-new").uncheck();
  await page.locator("#borough").selectOption("Azcapotzalco");
  await expect(page.locator("#helped")).toContainText("Todavía no has guardado cambios: 0 de 0 ayudaron");
  await page.locator("#borough").selectOption("");
  await page.locator("#only-new").check();
  await expect(map).toHaveAttribute("data-drawn", "33");
  await page.screenshot({ path: process.env.SHOTS ? `${process.env.SHOTS}/region-error.png` : undefined, fullPage: true });
});

// Bug: the seven-column order table ran past its panel on a 430 px phone and an 820 px tablet.
for (const width of [430, 820]) {
  test(`the order lines stay inside their panel at ${width} px`, async ({ page }) => {
    await page.setViewportSize({ width, height: 900 });
    await openOrder(page);
    // The reason selector shows only once a line is changed (DEP-20 pedido-telefono), so the line is changed first.
    await firstLine(page).getByRole("button", { name: /^Una caja más/ }).click();
    const outside = await page.evaluate(() => {
      const panel = document.querySelector("tbody tr[data-product]").closest(".panel").getBoundingClientRect();
      return [...document.querySelectorAll("tbody tr[data-product] :is(td, input, select)")]
        .filter((el) => el.getBoundingClientRect().width > 0 && el.getBoundingClientRect().right > panel.right + 0.5).length;
    });
    expect(outside).toBe(0);
    await expect(firstLine(page).getByLabel(/^Motivo para/)).toBeVisible();
    await expect(firstLine(page).getByLabel(/^Cajas de/)).toBeVisible();
  });
}

test("Pedido del día opens on the latest live day without an outcome, and Piloto shows the pilot against the twin truth", async ({ page }) => {
  // Intent (DEP-14): the order page shows the latest live day; a Piloto tab reads the nightly record, in Spanish.
  const index = data("index.json");
  const record = data("live.json");
  await page.goto("/");
  await expect(page.locator("#day")).toHaveValue(index.live_date);
  await page.locator("tbody tr[data-product]").first().waitFor();
  await page.locator("#send").click();
  await expect(page.locator("#status")).toContainText("no muestra el resultado de un día en vivo");
  await expect(page.locator("#outcome")).toBeHidden();

  await page.getByRole("button", { name: "Piloto" }).click();
  const saving = Math.abs(record.pilot.did.mxn_per_store_day).toLocaleString("es-MX", { style: "currency", currency: "MXN" });
  await expect(page.locator(".pilot-headline").first()).toContainText(`${record.days.length} días en vivo`);
  await expect(page.locator("main")).toContainText(saving);
  await expect(page.locator("main")).toContainText("Ahorro verdadero");
  await expect(page.locator("svg.pilot-chart").first()).toBeVisible();
});

test("the built page declares a content security policy and the four views raise no violations", async ({ page }) => {
  const problems = watchPolicy(page);
  await page.goto("/");
  const policy = await page.locator("meta[http-equiv='Content-Security-Policy']").getAttribute("content");
  expect(policy).toContain("default-src 'self'");
  expect(policy).toContain("connect-src 'self';");
  await expect(page.locator("meta[name=referrer]")).toHaveAttribute("content", "no-referrer");
  await page.locator("tbody tr[data-product]").first().waitFor();
  await visitEveryView(page);
  expect(problems).toEqual([]);
});

test("a manager saves an order, declines to delete it, then deletes it and the page forgets it", async ({ page }) => {
  await openOrder(page);
  await expect(page.locator("#privacy-note")).toContainText("nada sale de tu equipo");
  const row = firstLine(page);
  const current = Number(await row.locator("input.cases").inputValue());
  await row.locator("input.cases").fill(String(current + 2));
  await row.locator("select").selectOption("Promoción");
  await page.locator("#save").click();
  await expect(page.locator("#status")).toContainText("Pedido guardado");
  expect(await page.evaluate(() => localStorage.getItem("demand-planner:orders:v1"))).toContain(`${STORE}_${DAY}`);

  page.once("dialog", (dialog) => dialog.dismiss());
  await page.getByRole("button", { name: "Borrar mis pedidos guardados" }).click();
  expect(await page.evaluate(() => localStorage.getItem("demand-planner:orders:v1"))).not.toBeNull();

  await deleteSavedOrders(page);
  expect(await page.evaluate(() => localStorage.getItem("demand-planner:orders:v1"))).toBeNull();
  await expect(firstLine(page).locator("input.cases")).toHaveValue(String(current));
  await openOrder(page);
  await expect(firstLine(page).locator("input.cases")).toHaveValue(String(current));
});

test("a product named like a formula reaches the CSV as text", async ({ page }) => {
  // Intent (DEP-20): =HYPERLINK("x") must not run in a spreadsheet; the first line's name is swapped in the served data.
  await page.route("**/data/index.json", async (route) => {
    const index = JSON.parse(await (await route.fetch()).text());
    for (const product of index.products) if (product.supplier === "BOT") { product.name = '=HYPERLINK("x")'; break; }
    await route.fulfill({ json: index });
  });
  await openOrder(page);
  const row = firstLine(page);
  await row.locator("input.cases").fill("7");
  await row.locator("select").selectOption("Promoción");
  const [csv] = await Promise.all([page.waitForEvent("download"), page.locator("#csv").click()]);
  const text = await fileText(csv, "utf8");
  expect(text).toContain(`"'=HYPERLINK(""x"")"`);
  expect(text).not.toMatch(/,=HYPERLINK/);
});
