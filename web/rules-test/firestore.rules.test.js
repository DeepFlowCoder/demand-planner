// Run through `npm run test:rules`: the Firestore emulator enforces the real rules file.
import { assertFails, assertSucceeds, initializeTestEnvironment } from "@firebase/rules-unit-testing";
import { collection, deleteDoc, doc, getDoc, getDocs, setDoc, setLogLevel } from "firebase/firestore";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test, { after, before } from "node:test";

setLogLevel("silent"); // denied writes are expected and each logs a stream error
let env;
before(async () => {
  env = await initializeTestEnvironment({
    projectId: "demo-demand-planner",
    firestore: { rules: readFileSync(new URL("../firestore.rules", import.meta.url), "utf8"), host: "127.0.0.1", port: 8080 },
  });
});
after(() => env.cleanup());

const order = (overrides = {}) => ({
  v: 1, store: "S001", date: "2026-11-16", mode: "repeticion",
  edits: [{ p: "P001", cases: 3, suggested: 2, reason: "Promoción" }], savedAt: "2026-12-06T18:00:00.000Z", ...overrides,
});
const path = (uid, id = "S001_2026-11-16") => `users/${uid}/orders/${id}`;

test("a visitor writes and reads their own order", async () => {
  const db = env.authenticatedContext("alice", { firebase: { sign_in_provider: "anonymous" } }).firestore();
  await assertSucceeds(setDoc(doc(db, path("alice")), order()));
  const snap = await assertSucceeds(getDoc(doc(db, path("alice"))));
  assert.equal(snap.data().edits[0].cases, 3);
  await assertSucceeds(getDocs(collection(db, "users/alice/orders")));
  await assertSucceeds(setDoc(doc(db, path("alice", "S033_apertura")), order({ store: "S033", date: "apertura", mode: "nueva" })));
});

test("another visitor can neither read nor write it, and a signed-out client can do nothing", async () => {
  await env.withSecurityRulesDisabled((ctx) => setDoc(doc(ctx.firestore(), path("alice")), order()));
  const bob = env.authenticatedContext("bob").firestore();
  await assertFails(getDoc(doc(bob, path("alice"))));
  await assertFails(getDocs(collection(bob, "users/alice/orders")));
  await assertFails(setDoc(doc(bob, path("alice")), order({ savedAt: "x" })));
  await assertFails(deleteDoc(doc(bob, path("alice"))));
  const anon = env.unauthenticatedContext().firestore();
  await assertFails(getDoc(doc(anon, path("alice"))));
  await assertFails(setDoc(doc(anon, path("bob")), order()));
});

test("writes outside the orders collection are denied even for the owner", async () => {
  const alice = env.authenticatedContext("alice").firestore();
  await assertFails(setDoc(doc(alice, "users/alice/profile/me"), { a: 1 }));
  await assertFails(setDoc(doc(alice, "orders/S001_2026-11-16"), order()));
});

test("malformed orders are denied", async () => {
  const db = env.authenticatedContext("alice").firestore();
  await assertFails(setDoc(doc(db, path("alice", "mi-pedido")), order()));
  await assertFails(setDoc(doc(db, path("alice")), order({ extra: true })));
  await assertFails(setDoc(doc(db, path("alice")), order({ mode: "otro" })));
  await assertFails(setDoc(doc(db, path("alice")), order({ store: "../x" })));
  await assertFails(setDoc(doc(db, path("alice")), order({ edits: Array.from({ length: 82 }, () => ({})) })));
  await assertFails(setDoc(doc(db, path("alice")), order({ savedAt: "x".repeat(33) })));
  await assertFails(setDoc(doc(db, path("alice", "S002_2026-11-16")), order())); // the id names another store than the document
  await assertFails(setDoc(doc(db, path("alice")), order({ date: "2026-11-17" }))); // and another day
});
