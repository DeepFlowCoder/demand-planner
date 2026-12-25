import { expect, test } from "@playwright/test";
import { DAY, STORE, deleteSavedOrders, firstLine, openOrder, visitEveryView, watchPolicy } from "./helpers.js";

const FIRESTORE = "http://127.0.0.1:8080/v1/projects/demo-demand-planner/databases/(default)/documents";

// The emulator accepts the owner token and skips the rules, which is how the test reads what the page stored.
async function storedOrders() {
  const response = await fetch(`${FIRESTORE}:runQuery`, {
    method: "POST",
    headers: { Authorization: "Bearer owner", "content-type": "application/json" },
    body: JSON.stringify({ structuredQuery: { from: [{ collectionId: "orders", allDescendants: true }] } }),
  });
  return (await response.json()).filter((r) => r.document).map((r) => r.document);
}

test("each visitor gets an anonymous session and their edited order is stored under their own uid", async ({ browser, baseURL }) => {
  const first = await (await browser.newContext({ baseURL, acceptDownloads: true })).newPage();
  await openOrder(first);
  await expect(first.locator("#saved-where")).toHaveText("Guardado en tu sesión anónima");
  const row = firstLine(first);
  const current = Number(await row.locator("input.cases").inputValue());
  await row.locator("input.cases").fill(String(current + 3));
  await row.locator("select").selectOption("Pedido urgente");
  await first.locator("#send").click();
  await expect(first.locator("#outcome")).toBeVisible();

  const docs = await storedOrders();
  expect(docs).toHaveLength(1);
  const doc = docs[0];
  expect(doc.name).toMatch(new RegExp(`/users/[^/]+/orders/${STORE}_${DAY}$`));
  const fields = doc.fields;
  expect(fields.store.stringValue).toBe(STORE);
  expect(fields.mode.stringValue).toBe("repeticion");
  const edit = fields.edits.arrayValue.values[0].mapValue.fields;
  expect(Number(edit.cases.integerValue)).toBe(current + 3);
  expect(edit.reason.stringValue).toBe("Pedido urgente");

  // Reloading the same session reads it back from Firestore, not from this browser's storage.
  await openOrder(first);
  await expect(firstLine(first).locator("input.cases")).toHaveValue(String(current + 3));
  expect(await first.evaluate(() => localStorage.getItem("demand-planner:orders:v1"))).toBeNull();

  // A second visitor is a different anonymous user and sees none of it.
  const second = await (await browser.newContext({ baseURL })).newPage();
  await openOrder(second);
  await expect(firstLine(second).locator("input.cases")).toHaveValue(String(current));
  await second.getByRole("button", { name: "Vista regional" }).click();
  await expect(second.locator("#helped")).toContainText("Todavía no has guardado cambios: 0 de 0 ayudaron");
  await first.getByRole("button", { name: "Vista regional" }).click();
  await expect(first.locator("#helped")).toContainText("De 1 cambio(s)");
  expect(new Set((await storedOrders()).map((d) => d.name.split("/")[6])).size).toBe(1);
});

test("deleting the saved orders removes the user's documents from Firestore and the emulator policy raises no violations", async ({ browser, baseURL }) => {
  const page = await (await browser.newContext({ baseURL })).newPage();
  const problems = watchPolicy(page);
  await openOrder(page);
  await expect(page.locator("#privacy-note")).toContainText("Firestore");
  const policy = await page.locator("meta[http-equiv='Content-Security-Policy']").getAttribute("content");
  expect(policy).toContain("connect-src 'self' http://127.0.0.1:9099 http://127.0.0.1:8080");
  const before = (await storedOrders()).length;
  const row = firstLine(page);
  const current = Number(await row.locator("input.cases").inputValue());
  await row.locator("input.cases").fill(String(current + 1));
  await row.locator("select").selectOption("Pedido urgente");
  await page.locator("#save").click();
  await expect(page.locator("#status")).toContainText("Pedido guardado");
  expect(await storedOrders()).toHaveLength(before + 1);

  await deleteSavedOrders(page);
  expect(await storedOrders()).toHaveLength(before);
  await expect(firstLine(page).locator("input.cases")).toHaveValue(String(current));
  await visitEveryView(page);
  expect(problems).toEqual([]);
});
