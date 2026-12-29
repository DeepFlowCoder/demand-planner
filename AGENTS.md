# Project agent memory

demand-planner: this file is the always-loaded memory for agents working in this repo.
It is kept short on purpose - every line here is paid on every session.

## Learnings

- `make` may not be installed. If it isn't, run the target's recipe from `Makefile` directly, e.g. `uv run python -m demand_planner.data.generate` (data), `uv run pytest` (test), `uv run python -m demand_planner.casestudy --check` (readme-check).
- Generating data (`make data`) rewrites the tracked `data/truth/zone_effects.csv`. Unless the change is meant to alter it, run `git checkout data/truth/zone_effects.csv` before you commit.
- Pre-push checks (lint, tests, `casestudy --check`) count only at the exact commit you push: run them after the final commit, and rerun them after any later commit, even a comment-only one.
- `README.md` and `README.es.md` are generated from `results/` by `make readme`, and CI fails `make readme-check` when they are stale. After you change `src/demand_planner/casestudy.py` or `results/*.json`, regenerate both and check them before you commit.
- Web e2e: follow `make tool-e2e` / the `test:e2e:*` scripts in `web/package.json`. `--project` takes only `local` or `firebase`, never a spec name or path; to run one spec, pass its file after `--`, e.g. `npm run test:e2e:local -- --workers=1 e2e/local.ux.spec.js`. Stop any server left on port 4173 before you rerun.

## Maintaining this file

Keep this file for knowledge useful to almost every future agent session in this project.
Do not repeat what the codebase already shows; point to the authoritative file or command instead.
Prefer rewriting or pruning existing entries over appending new ones.
When updating this file, preserve this bar for all agents and keep entries concise.
