import { loadConfig, loadIndex } from "./data.js";
import { h } from "./dom.js";
import { renderOrder } from "./order-view.js";
import { openBackend } from "./storage.js";

const main = document.getElementById("main");
const state = {
  view: "pedido",
  storeId: "S001",
  date: null,
  tab: null,
  region: { metric: "lost", borough: "", onlyNew: false },
};

const VIEWS = ["pedido", "nueva", "piloto", "region"];

// The address is #view[/store[/day]]: only the order views carry a store and a day.
function readAddress(index, state) {
  const [view, storeId, date] = decodeURIComponent(location.hash.slice(1)).split("/");
  state.view = VIEWS.includes(view) ? view : "pedido";
  const known = index.stores.some((s) => s.id === storeId);
  if (known) state.storeId = storeId;
  const days = [...index.dates, ...(index.live_date ? [index.live_date] : [])];
  if (days.includes(date)) state.date = date;
}

function writeAddress(state, { replace }) {
  const hasOrder = state.view === "pedido" || state.view === "nueva";
  const parts = [state.view];
  if (hasOrder) parts.push(state.storeId);
  if (state.view === "pedido") parts.push(state.date);
  const hash = `#${parts.join("/")}`;
  if (location.hash === hash) return;
  history[replace ? "replaceState" : "pushState"](null, "", hash);
}

const announce = (text) => {
  document.getElementById("clear-status").textContent = text;
};

async function start() {
  const [config, index] = await Promise.all([loadConfig(), loadIndex()]);
  const backend = openBackend(config);
  state.date = index.live_date ?? index.dates.at(-1);
  readAddress(index, state);
  document.getElementById("saved-where").textContent = backend.label;
  document.getElementById("privacy-note").textContent = backend.note;
  const clearButton = document.getElementById("clear-orders");

  // A render that finishes after a newer one started must not touch the page: each gets a number, and the
  // views compare it with state.renderId after every await.
  state.renderId = 0;
  state.render = async ({ replace = false } = {}) => {
    const id = ++state.renderId;
    const stale = () => id !== state.renderId;
    state.cleanup?.();
    state.cleanup = null;
    writeAddress(state, { replace });
    for (const button of document.querySelectorAll("nav button")) {
      button.toggleAttribute("aria-current", button.dataset.view === state.view);
      if (button.dataset.view === state.view) button.setAttribute("aria-current", "page");
    }
    try {
      if (state.view === "piloto") await (await import("./pilot-view.js")).renderPilot({ root: main, index, stale });
      else if (state.view === "region") await (await import("./region-view.js")).renderRegion({ root: main, state, index, backend, stale });
      else await renderOrder({ root: main, state, index, backend, stale, mode: state.view === "nueva" ? "apertura" : "repeticion" });
      // The order view may have moved to the first new store, so the address is written again once it settled.
      if (!stale()) writeAddress(state, { replace: true });
    } catch (error) {
      if (stale()) return;
      main.replaceChildren(h("div", { class: "panel notice", role: "alert" }, `No se pudo mostrar la vista: ${error.message}`));
      console.error(error);
    }
  };
  for (const button of document.querySelectorAll("nav button")) {
    button.addEventListener("click", () => { state.view = button.dataset.view; state.render(); });
  }
  clearButton.addEventListener("click", async () => {
    if (!window.confirm("¿Borrar todos tus pedidos guardados? Esto no se puede deshacer.")) return;
    clearButton.disabled = true;
    try {
      await backend.clear();
      await state.render();
      announce("Tus pedidos guardados se borraron.");
    } catch (error) {
      announce(`No se pudieron borrar los pedidos: ${error.message}`);
    } finally {
      clearButton.disabled = false;
    }
  });
  // Back, forward and an edited address re-read the address; the view's own writes never fire this.
  window.addEventListener("hashchange", () => { readAddress(index, state); state.render({ replace: true }); });
  await state.render({ replace: true });
}

start().catch((error) => {
  main.replaceChildren(h("div", { class: "panel notice", role: "alert" }, `No se pudo iniciar: ${error.message}`));
});
