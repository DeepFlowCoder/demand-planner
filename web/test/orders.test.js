import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import { cell, toCsv } from "../src/csv.js";
import { policy } from "../scripts/csp.mjs";
import { buildLines, checkEdit, draftFrom, outcome, pooledError, savedDocument, shelfWarning, totals, unitsOf, verdicts } from "../src/orders.js";
import { windowCost } from "../src/outcome.js";

const cases = JSON.parse(readFileSync(new URL("../../tests/fixtures/outcome_cases.json", import.meta.url)));

test("window cost matches the cases the Python engine's tests also read", () => {
  for (const c of cases) {
    const got = windowCost({ supply: c.supply, units: c.units, demand: c.demand, horizon: c.horizon, margin: c.margin, unitCost: c.unit_cost, life: c.life });
    for (const [key, value] of Object.entries(c.expect)) assert.ok(Math.abs(got[key] - value) < 1e-9, `${c.why}: ${key} ${got[key]} != ${value}`);
  }
});

const index = {
  binding: ["ninguno", "anaquel", "caducidad", "sin_faltante", "sin_entrega"],
  products: [
    { id: "P1", name: "Cola, 600 ml", category: "refrescos", supplier: "REF", case: 6, life: 4, cost: 10, price: 15, capacity: 30 },
    { id: "P2", name: "Agua 1 L", category: "agua", supplier: "REF", case: 12, life: 400, cost: 5, price: 8, capacity: 120 },
  ],
};
// P1: shelf 6, suggested 12 (two cases), covers 2 days, 20 sold in them; P2 cannot be ordered that day.
const payload = (demand) => ({
  h: [2, 2], ok: [1, 0], lo: [3, 1], md: [7, 3], hi: [13, 6], sd: [17, 6], oh: [6, 20], it: [0, 0], tg: [18, 7],
  ne: [12, 0], un: [12, 0], sh: [24, 100], ex: [null, null], su: [12, 0], bd: [0, 4], D: [demand, 9], ru: [24, 0],
});
const lines = (demand = 20) => buildLines(index, payload(demand));

test("a line without an edit takes the suggestion and the total prices it at unit cost", () => {
  const l = lines();
  assert.equal(unitsOf(l[0], {}), 12);
  assert.deepEqual(totals(l, {}), { bySupplier: { REF: 120 }, all: 120 });
});

test("an edit in cases changes units and total; a line that cannot be ordered adds nothing", () => {
  const l = lines();
  const draft = { P1: { cases: 3, reason: "Promoción" }, P2: { cases: 5, reason: "x" } };
  assert.equal(unitsOf(l[0], draft), 18);
  assert.equal(totals(l, draft).all, 180);
});

test("cases that are not a whole number never reach the total", () => {
  const l = lines();
  for (const cases of [-1, 2.5, Number.NaN]) {
    assert.equal(unitsOf(l[0], { P1: { cases, reason: "x" } }), 12);
    assert.equal(totals(l, { P1: { cases, reason: "x" } }).all, 120);
  }
});

test("rejects negative and fractional cases and demands a reason for any change", () => {
  const [line] = lines();
  assert.match(checkEdit(line, { cases: -1, reason: "x" })[0], /entero/);
  assert.match(checkEdit(line, { cases: 2.5, reason: "x" })[0], /entero/);
  assert.match(checkEdit(line, { cases: Number.NaN, reason: "x" })[0], /entero/);
  assert.match(checkEdit(line, { cases: 3, reason: "" })[0], /motivo/);
  assert.deepEqual(checkEdit(line, { cases: 3, reason: "Promoción" }), []);
  assert.deepEqual(checkEdit(line, { cases: 2, reason: "" }), []);
});

test("warns when shelf plus order exceeds the shelf capacity", () => {
  const [line] = lines();
  assert.equal(shelfWarning(line, 24), "");
  assert.match(shelfWarning(line, 25), /anaquel/);
});

test("an edit helps when it costs less on the days the order covered", () => {
  // Demand 25 against 18 available loses 7 pieces (35 MXN); 24 available loses 1 (5 MXN): helped.
  const short = outcome(lines(25), { P1: { cases: 3, reason: "Evento" } });
  assert.deepEqual([short.helped, short.hurt, short.same], [1, 0, 0]);
  // Demand 20: the third case leaves 4 over, half assumed to expire: 4 * 10 * 0.5 = 20 MXN against 10 MXN lost.
  const over = outcome(lines(20), { P1: { cases: 3, reason: "Evento" } });
  assert.deepEqual([over.helped, over.hurt, over.same], [0, 1, 0]);
  assert.equal(over.summary.suggested.cost, 10);
  assert.equal(over.summary.mine.cost, 20);
  // The old rule ordered 24: 30 available, 20 sold, 10 over: 10 * 10 * 0.5 = 50 MXN.
  assert.equal(over.summary.rule.cost, 50);
});

test("an unedited order has no verdicts", () => {
  assert.deepEqual(verdicts(outcome(lines(), {}).rows), { helped: 0, hurt: 0, same: 0 });
});

test("a saved order keeps only the edited lines and loads back as the same draft", () => {
  const l = lines();
  const draft = { P1: { cases: 3, reason: "Promoción" } };
  const doc = savedDocument("S001", "2026-11-16", "repeticion", l, draft);
  assert.deepEqual(doc.edits, [{ p: "P1", cases: 3, suggested: 2, reason: "Promoción" }]);
  assert.deepEqual(draftFrom(doc), draft);
  assert.equal(savedDocument("S001", null, "nueva", l, {}).date, "apertura");
});

test("CSV starts with the fictitious-data note, quotes commas and lists only orderable lines", () => {
  const csv = toCsv("S001", "2026-11-16", lines(), { P1: { cases: 3, reason: 'Fiesta, "grande"' } });
  const rows = csv.replace("﻿", "").trimEnd().split("\r\n");
  assert.match(rows[0], /DATOS FICTICIOS/);
  assert.equal(rows.length, 3);
  assert.equal(rows[2], 'S001,2026-11-16,REF,P1,"Cola, 600 ml",6,12,3,18,"Fiesta, ""grande""",10.00,180.00');
});

test("pooled error is summed forecast over summed true demand minus one, not the mean of store errors", () => {
  const a = { forecast: 80, truth: 100 };
  const b = { forecast: 330, truth: 300 };
  assert.ok(Math.abs(pooledError({ forecast: a.forecast + b.forecast, truth: a.truth + b.truth }) - 0.025) < 1e-12);
  assert.ok(Math.abs(pooledError(a) + 0.2) < 1e-12);
  assert.ok(Math.abs(pooledError(b) - 0.1) < 1e-12);
});

test("a saved order with null or malformed edits yields only the usable ones", () => {
  const doc = { edits: [null, { p: 7 }, { p: "P001", cases: 3, reason: "Promoción" }, { p: "P002", cases: 1, reason: 7 }, { p: "P003", cases: 2, reason: {} }] };
  assert.deepEqual(draftFrom(doc), { P001: { cases: 3, reason: "Promoción" }, P002: { cases: 1, reason: "" }, P003: { cases: 2, reason: "" } });
  assert.deepEqual(draftFrom({ edits: "x" }), {});
});

test("a cell that starts like a formula is exported as text (DEP-20: a product named =HYPERLINK(\"x\"))", () => {
  assert.equal(cell('=HYPERLINK("x")'), `"'=HYPERLINK(""x"")"`);
  for (const text of ["+1", "-2", "@SUM(A1)", "\t=1"]) assert.equal(cell(text), `'${text}`);
  assert.equal(cell("\r=1"), `"'\r=1"`);
  assert.equal(cell("Cola 600 ml"), "Cola 600 ml");
  assert.equal(cell(-5), "-5"); // a number is not text
});

test("the content security policy opens only the origins each mode needs", () => {
  const local = policy({ mode: "local" });
  assert.match(local, /default-src 'self'/);
  assert.match(local, /worker-src 'self'/);
  assert.match(local, /connect-src 'self'(;|$)/);
  assert.match(local, /img-src 'self' data: blob:/);
  assert.doesNotMatch(local, /googleapis|127\.0\.0\.1|unsafe/);
  const live = policy({ mode: "firebase", firebase: {} });
  assert.match(live, /connect-src 'self' https:\/\/identitytoolkit\.googleapis\.com https:\/\/securetoken\.googleapis\.com https:\/\/firestore\.googleapis\.com/);
  assert.doesNotMatch(live, /127\.0\.0\.1/);
  const emulated = policy({ mode: "firebase", emulator: { auth: "http://127.0.0.1:9099", firestoreHost: "127.0.0.1", firestorePort: 8080 } });
  assert.match(emulated, /connect-src 'self' http:\/\/127\.0\.0\.1:9099 http:\/\/127\.0\.0\.1:8080/);
  assert.doesNotMatch(emulated, /googleapis/);
});
