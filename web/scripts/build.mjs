// Bundles the site into dist/. DATA_DIR (default web/data) holds the files make tool-data writes.
import { build } from "esbuild";
import { cpSync, existsSync, mkdirSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import { securityTags } from "./csp.mjs";

const root = join(dirname(fileURLToPath(import.meta.url)), "..");
const dist = process.env.DIST_DIR || join(root, "dist");
const data = process.env.DATA_DIR || join(root, "data");

rmSync(dist, { recursive: true, force: true });
mkdirSync(dist, { recursive: true });
await build({
  entryPoints: [join(root, "src/main.js")],
  outdir: dist,
  entryNames: "app",
  chunkNames: "chunks/[name]-[hash]",
  bundle: true,
  format: "esm",
  splitting: true, // Firebase, jsPDF and MapLibre load only when a view needs them
  minify: true,
  target: "es2022",
  define: { "process.env.NODE_ENV": '"production"' },
});
cpSync(join(root, "src/style.css"), join(dist, "style.css"));
for (const file of ["maplibre-gl.css", "maplibre-gl-worker.mjs", "maplibre-gl-shared.mjs"]) {
  cpSync(join(root, "node_modules/maplibre-gl/dist", file), join(dist, file)); // the map's worker cannot live in a bundle
}
if (existsSync(data)) cpSync(data, join(dist, "data"), { recursive: true });
else console.warn(`no data at ${data}: run make tool-data first`);

// Public web config. Firebase mode needs FIREBASE_WEB_CONFIG (the project's public web config as JSON);
// FIREBASE_EMULATOR=1 points it at the local emulators with a demo project that never reaches Google.
const config = { mode: "local" };
if (process.env.FIREBASE_EMULATOR) {
  config.mode = "firebase";
  config.firebase = { apiKey: "demo-key", projectId: "demo-demand-planner", appId: "demo" };
  config.emulator = { auth: "http://127.0.0.1:9099", firestoreHost: "127.0.0.1", firestorePort: 8080 };
} else if (process.env.FIREBASE_WEB_CONFIG) {
  config.mode = "firebase";
  config.firebase = JSON.parse(process.env.FIREBASE_WEB_CONFIG);
}
writeFileSync(join(dist, "config.json"), JSON.stringify(config));
const page = readFileSync(join(root, "src/index.html"), "utf8");
if (!page.includes("<!--security-->")) throw new Error("src/index.html lost its <!--security--> marker");
writeFileSync(join(dist, "index.html"), page.replace("<!--security-->", securityTags(config)));
console.log(`built ${dist} (${config.mode} mode)`);
