import { defineConfig } from "@playwright/test";

// Two builds of the same site: `local` keeps orders in the browser (GitHub Pages), `firebase` talks to the
// local Auth and Firestore emulators (npm run test:e2e:firebase starts them). E2E_TARGET picks the site served.
export default defineConfig({
  testDir: "e2e",
  workers: 1,
  timeout: 60_000,
  reporter: [["list"]],
  use: { channel: "chrome", viewport: { width: 1280, height: 900 }, acceptDownloads: true },
  projects: [
    { name: "local", testMatch: /local\..*\.spec\.js/, use: { baseURL: "http://127.0.0.1:4173" } },
    { name: "firebase", testMatch: /firebase\..*\.spec\.js/, use: { baseURL: "http://127.0.0.1:4174" } },
  ],
  webServer:
    process.env.E2E_TARGET === "firebase"
      ? { command: "node scripts/serve.mjs", url: "http://127.0.0.1:4174/config.json", env: { PORT: "4174", DIST_DIR: "dist-emulator" } }
      : { command: "node scripts/serve.mjs", url: "http://127.0.0.1:4173/config.json", env: { PORT: "4173", DIST_DIR: "dist" } },
});
