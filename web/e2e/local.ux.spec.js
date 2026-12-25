import AxeBuilder from "@axe-core/playwright";
import { chromium, expect, test } from "@playwright/test";
import { readFileSync } from "node:fs";
import { DAY, STORE, VIEWS, openOrder } from "./helpers.js";

// Intent: DEP-20 part ux-defectos, the eleven defects measured on the published page.
const data = (path) => JSON.parse(readFileSync(new URL(`../dist/data/${path}`, import.meta.url)));
const storeProps = () => data("stores.geojson").features.map((f) => f.properties);
const region = async (page) => {
  await page.goto("/");
  await page.getByRole("button", { name: "Vista regional" }).click();
  await page.locator("#map[data-ready='true']").waitFor();
};

// 1. At 390 px the store picker ran 19 px past its panel and the page scrolled sideways (document 409 px wide).
for (const width of [360, 390, 430]) {
  test(`the store picker and the page fit a ${width} px phone in every view`, async ({ page }) => {
    await page.setViewportSize({ width, height: 844 });
    await page.goto("/");
    await page.locator("tbody tr[data-product]").first().waitFor();
    for (const name of VIEWS) {
      await page.getByRole("button", { name, exact: true }).click();
      await page.locator("main").waitFor();
      await page.waitForTimeout(400);
      const { document, outside } = await page.evaluate(() => ({
        document: document.documentElement.scrollWidth,
        outside: [...document.querySelectorAll("main .panel")].flatMap((panel) =>
          [...panel.querySelectorAll("select, input, button, label")]
            .filter((el) => el.getBoundingClientRect().width > 0 && el.getBoundingClientRect().right > panel.getBoundingClientRect().right + 0.5)
            .map((el) => el.id || el.tagName)),
      }));
      expect(document, `${name}: page width`).toBeLessThanOrEqual(width);
      expect(outside, `${name}: controls past their panel`).toEqual([]);
    }
  });
}

test("the regional view lists boroughs in Spanish alphabetical order", async ({ page }) => {
  await region(page);
  const names = await page.locator("table[aria-label='Alcaldías'] tbody tr td:first-child").allTextContents();
  expect(names.slice(0, 3)).toEqual(["Álvaro Obregón", "Azcapotzalco", "Benito Juárez"]);
  expect(names.at(-1)).toBe("Xochimilco");
  const options = await page.locator("#borough option").allTextContents();
  expect(options.slice(0, 3)).toEqual(["Todas las alcaldías", "Álvaro Obregón", "Azcapotzalco"]);
});

test("the map paints each borough by its average per store, so 22 stores do not make Iztapalapa darkest", async ({ page }) => {
  await region(page);
  const stores = storeProps();
  const mean = (name) => {
    const own = stores.filter((s) => s.alcaldia === name);
    return own.reduce((sum, s) => sum + s.lost_mxn, 0) / own.length;
  };
  const money = (n) => n.toLocaleString("es-MX", { style: "currency", currency: "MXN" });
  const boroughs = [...new Set(stores.map((s) => s.alcaldia))];
  const top = boroughs.reduce((a, b) => (mean(a) >= mean(b) ? a : b));
  expect(top).not.toBe("Iztapalapa"); // true in the data: this is the bug's premise
  const cell = page.locator("table[aria-label='Alcaldías'] tbody tr", { hasText: "Iztapalapa" }).locator("td").nth(2);
  await expect(cell).toHaveText(money(mean("Iztapalapa")));
  await expect(page.locator("table[aria-label='Alcaldías'] thead")).toContainText("por tienda");
  await expect(page.locator("#legend")).toContainText("por tienda");
  await expect(page.locator("#legend .legend[data-layer^='Alcaldías']")).toContainText(money(mean(top)));
});

test("the page keeps the borough title and the table apart from 'Tus cambios'", async ({ page }) => {
  await region(page);
  const changes = page.getByRole("region", { name: "Tus cambios" });
  await expect(changes).toBeVisible();
  await expect(changes.locator("table")).toHaveCount(0);
  await expect(page.getByRole("region", { name: "Por alcaldía" }).locator("table[aria-label='Alcaldías']")).toBeVisible();
});

test("the map background follows the theme", async ({ browser }) => {
  const luminance = async (scheme) => {
    const context = await browser.newContext({ colorScheme: scheme, baseURL: "http://127.0.0.1:4173" });
    const page = await context.newPage();
    await region(page);
    await page.locator("#map[data-drawn='100']").waitFor();
    // The north-west corner of the box has no borough, so its pixel is the map's own background.
    const box = await page.locator("#map").boundingBox();
    const png = await page.screenshot({ clip: { x: box.x + 6, y: box.y + 6, width: 4, height: 4 } });
    const value = await page.evaluate(async (base64) => {
      const image = new Image(); // img-src allows data:, connect-src would refuse a fetch of it
      image.src = `data:image/png;base64,${base64}`;
      await image.decode();
      const ctx = document.createElement("canvas").getContext("2d");
      ctx.drawImage(image, 0, 0);
      const [r, g, b] = ctx.getImageData(1, 1, 1, 1).data;
      return (0.2126 * r + 0.7152 * g + 0.0722 * b) / 255;
    }, png.toString("base64"));
    await context.close();
    return value;
  };
  expect(await luminance("light")).toBeGreaterThan(0.8);
  expect(await luminance("dark")).toBeLessThan(0.3);
});

test("a store's popup opens with a tap and with the keyboard picker", async ({ browser }) => {
  const context = await browser.newContext({ hasTouch: true, viewport: { width: 390, height: 844 }, baseURL: "http://127.0.0.1:4173" });
  const page = await context.newPage();
  await region(page);
  await page.locator("#map[data-drawn='100']").waitFor();
  const first = storeProps()[0];
  const popup = page.locator(".maplibregl-popup");
  await expect(popup).toHaveCount(0);

  // Keyboard: the picker lists the stores, and choosing one opens its popup.
  await page.locator("#store-pick").focus();
  await page.locator("#store-pick").selectOption({ label: `${first.store_name} · ${first.alcaldia}` });
  await expect(popup).toContainText(first.store_name);
  await page.keyboard.press("Escape");
  await expect(popup).toHaveCount(0);

  // Touch: a tap over a store dot, with the map scrolled into the phone's screen.
  await page.locator("#map").scrollIntoViewIfNeeded();
  const point = await page.evaluate((id) => {
    const map = document.querySelector("#map").map;
    const feature = map.querySourceFeatures("stores").find((f) => f.properties.store_id === id);
    map.jumpTo({ center: feature.geometry.coordinates, zoom: 12 });
    return new Promise((resolve) => map.once("idle", () => {
      const at = map.project(feature.geometry.coordinates);
      const box = document.querySelector("#map").getBoundingClientRect();
      resolve({ x: box.x + at.x, y: box.y + at.y });
    }));
  }, first.store_id);
  await page.touchscreen.tap(point.x, point.y);
  await expect(popup).toContainText(first.store_name);
  await context.close();
});

test("without WebGL2 the regional view still shows the table, the legend and 'Tus cambios' with a Spanish notice instead of the map", async ({ baseURL }) => {
    const browser = await chromium.launch({ channel: "chrome", args: ["--disable-webgl", "--disable-3d-apis", "--disable-gpu"] });
    const page = await (await browser.newContext({ baseURL })).newPage();
    const errors = [];
    page.on("pageerror", (error) => errors.push(error.message));
    await page.goto("/");
    expect(await page.evaluate(() => Boolean(document.createElement("canvas").getContext("webgl2")))).toBe(false);
    await page.getByRole("button", { name: "Vista regional" }).click();
    await expect(page.locator("#map-fallback")).toContainText("WebGL");
    await expect(page.locator("main")).not.toContainText(/webgl2? (is|not)|failed to initialize/i);
    await expect(page.getByRole("region", { name: "Tus cambios" })).toContainText("Todavía no has guardado cambios");
    await expect(page.locator("table[aria-label='Alcaldías'] tbody tr")).toHaveCount(16);
    await expect(page.locator("#legend")).toContainText("por tienda");
    await page.locator("#metric").selectOption("waste");
    await expect(page.locator("table[aria-label='Alcaldías'] thead")).toContainText("Merma");
    await page.locator("#borough").selectOption("Iztapalapa");
    await expect(page.locator("table[aria-label='Alcaldías'] tbody tr")).toHaveCount(1);
    await expect(page.locator("[role=alert]")).toHaveCount(0);
    expect(errors).toEqual([]);
    await browser.close();
});

test("supplier tabs follow the tabs pattern: panel, arrow keys, Home and End", async ({ page }) => {
  await openOrder(page);
  const tabs = page.getByRole("tab");
  const total = await tabs.count();
  expect(total).toBeGreaterThan(2);
  const panel = page.getByRole("tabpanel");
  await expect(panel).toHaveCount(1);
  await expect(panel).toHaveAccessibleName(/Botanas/);
  await expect(tabs.nth(0)).toHaveAttribute("tabindex", /-1|0/);
  const selected = page.getByRole("tab", { selected: true });
  await selected.focus();
  const start = await tabs.evaluateAll((all) => all.findIndex((t) => t.getAttribute("aria-selected") === "true"));
  await page.keyboard.press("ArrowRight");
  const next = (start + 1) % total;
  await expect(tabs.nth(next)).toBeFocused();
  await expect(tabs.nth(next)).toHaveAttribute("aria-selected", "true");
  await expect(panel).toHaveAccessibleName(await tabs.nth(next).innerText());
  await page.keyboard.press("End");
  await expect(tabs.nth(total - 1)).toHaveAttribute("aria-selected", "true");
  await page.keyboard.press("Home");
  await expect(tabs.nth(0)).toHaveAttribute("aria-selected", "true");
  await page.keyboard.press("ArrowLeft");
  await expect(tabs.nth(total - 1)).toBeFocused();
  // Only the selected tab sits in the Tab order.
  expect(await tabs.evaluateAll((all) => all.filter((t) => t.tabIndex === 0).length)).toBe(1);
});

test("the supplier names carry their accents", async ({ page }) => {
  await page.goto("/");
  await page.locator("tbody tr[data-product]").first().waitFor();
  const names = await page.getByRole("tab").allTextContents();
  expect(names.join(" ")).toContain("Lácteos Ficticios");
  expect(data("index.json").suppliers.map((s) => s.name)).toContain("Almacén Central Ficticio");
});

test("the address keeps the view, the store and the day, to reload and share", async ({ page }) => {
  await page.goto(`/#pedido/S002/${DAY}`);
  await expect(page.locator("#store")).toHaveValue("S002");
  await expect(page.locator("#day")).toHaveValue(DAY);
  await page.locator("#store").selectOption("S003");
  await expect(page).toHaveURL(new RegExp(`#pedido/S003/${DAY}$`));
  await page.locator("#day").fill("2026-11-17");
  await expect(page).toHaveURL(/#pedido\/S003\/2026-11-17$/);
  await page.reload();
  await expect(page.locator("#store")).toHaveValue("S003");
  await expect(page.locator("#day")).toHaveValue("2026-11-17");
  await page.getByRole("button", { name: "Piloto" }).click();
  await expect(page).toHaveURL(/#piloto$/);
  await page.goBack();
  await expect(page.locator("#store")).toHaveValue("S003");
  await page.getByRole("button", { name: "Vista regional" }).click();
  await expect(page).toHaveURL(/#region$/);
  const stranger = await page.context().newPage();
  await stranger.goto("/#pedido/S999/not-a-day");
  await expect(stranger.locator("#store")).toHaveValue(STORE);
  await expect(stranger.locator("#day")).toHaveValue(data("index.json").live_date);
  await expect(stranger).toHaveURL(new RegExp(`#pedido/${STORE}/${data("index.json").live_date}$`));
});

test("axe finds nothing in the four views, light and dark", async ({ page }) => {
  for (const scheme of ["light", "dark"]) {
    await page.emulateMedia({ colorScheme: scheme });
    await page.goto("/");
    await page.locator("tbody tr[data-product]").first().waitFor();
    for (const name of VIEWS) {
      await page.getByRole("button", { name, exact: true }).click();
      await page.locator("main").waitFor();
      if (name === "Vista regional") await page.locator("#map[data-drawn='100']").waitFor();
      else await page.waitForTimeout(500);
      const { violations } = await new AxeBuilder({ page }).analyze();
      expect(violations.map((v) => `${scheme} ${name}: ${v.id} ${v.nodes.map((n) => n.target.join(" ")).join("; ")}`)).toEqual([]);
    }
  }
});
