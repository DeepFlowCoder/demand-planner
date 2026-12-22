const cache = new Map();

async function getJson(url) {
  if (!cache.has(url)) {
    cache.set(
      url,
      fetch(url).then((r) => {
        if (!r.ok) throw new Error(`No se pudo leer ${url} (${r.status})`);
        return r.json();
      }),
    );
  }
  return cache.get(url);
}

export const loadIndex = () => getJson("data/index.json");
export const loadStore = (id) => getJson(`data/stores/${id}.json`);
export const loadLive = () => getJson("data/live.json");
export const loadGeo = (name) => getJson(`data/${name}.geojson`);
export const loadConfig = () => fetch("config.json").then((r) => r.json());
