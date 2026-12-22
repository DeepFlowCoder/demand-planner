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

async function start() {
  const [config, index] = await Promise.all([loadConfig(), loadIndex()]);
  const backend = openBackend(config);
  state.date = index.live_date ?? index.dates.at(-1);
  document.getElementById("saved-where").textContent = backend.label;

  // A render that finishes after a newer one started must not touch the page: each gets a number, and the
  // views compare it with state.renderId after every await.
  state.renderId = 0;
  state.render = async () => {
    const id = ++state.renderId;
    const stale = () => id !== state.renderId;
    state.cleanup?.();
    state.cleanup = null;
    for (const button of document.querySelectorAll("nav button")) {
      button.toggleAttribute("aria-current", button.dataset.view === state.view);
      if (button.dataset.view === state.view) button.setAttribute("aria-current", "page");
    }
    try {
      if (state.view === "piloto") await (await import("./pilot-view.js")).renderPilot({ root: main, index, stale });
      else if (state.view === "region") await (await import("./region-view.js")).renderRegion({ root: main, state, index, backend, stale });
      else await renderOrder({ root: main, state, index, backend, stale, mode: state.view === "nueva" ? "apertura" : "repeticion" });
    } catch (error) {
      if (stale()) return;
      main.replaceChildren(h("div", { class: "panel notice", role: "alert" }, `No se pudo mostrar la vista: ${error.message}`));
      console.error(error);
    }
  };
  for (const button of document.querySelectorAll("nav button")) {
    button.addEventListener("click", () => { state.view = button.dataset.view; state.render(); });
  }
  await state.render();
}

start().catch((error) => {
  main.replaceChildren(h("div", { class: "panel notice", role: "alert" }, `No se pudo iniciar: ${error.message}`));
});
