UV ?= uv

.PHONY: setup geo stores model areas data bench bench-uncensored bench-ci test test-geo test-geostat test-qgis lint ci
.PHONY: web-geometry new-stores recovery spatial sites sites-points sites-web web project maps
.PHONY: service tool-data tool-build tool-test tool-rules tool-e2e live readme readme-check links

setup:
	$(UV) sync

# Download INEGI files (plain GET, no account) and derive the small tracked tables.
geo:
	$(UV) run python -m demand_planner.geo download
	$(UV) run python -m demand_planner.geo prepare

# Pick the fictitious stores' blocks (seeded); `make areas` then places them with QGIS.
stores:
	$(UV) run python -m demand_planner.geo stores

# Only needed after editing geo/build_model.py.
model:
	sh geo/build_model.sh

# Runs the versioned model; the output replaces geo/trade_areas.csv only if it validates.
areas:
	sh geo/run_model.sh

data:
	$(UV) run python -m demand_planner.data.generate

BENCH_GROUPS ?= --group bench
BENCH_ARGS ?=
# A Google Cloud project without billing; when set, make bench adds the two BigQuery contenders.
BIGQUERY_PROJECT ?=
BENCH = $(UV) run --locked $(BENCH_GROUPS) $(if $(BIGQUERY_PROJECT),--group sandbox) python -m demand_planner.bench

bench:
	@set -eu; mkdir -p results; work=$$(mktemp -d results/work.XXXXXX); trap 'rm -rf "$$work"' EXIT; \
	$(if $(BIGQUERY_PROJECT),$(BENCH) bigquery --check --project "$(BIGQUERY_PROJECT)";) \
	$(BENCH) forecast --output "$$work/forecasts" $(BENCH_ARGS); \
	$(if $(BIGQUERY_PROJECT),$(BENCH) bigquery --forecasts "$$work/forecasts" --project "$(BIGQUERY_PROJECT)";) \
	$(BENCH) evaluate --forecasts "$$work/forecasts" --mlflow-db results/mlflow/bench.db; \
	$(BENCH) render --readme docs/reference.md

# Decision 008: the LightGBM of the chain trained on sales with the stockout days raised to estimated demand, against
# the plain one, scored on the same cohort and replay as make bench. Writes results/uncensored.json.
bench-uncensored:
	@set -eu; work=$$(mktemp -d results/work.XXXXXX); trap 'rm -rf "$$work"' EXIT; \
	$(BENCH) forecast --output "$$work/forecasts" --models manager-last-week seasonal-naive lightgbm \
	  lightgbm-uncensored lightgbm-km lightgbm-poisson; \
	$(BENCH) evaluate --forecasts "$$work/forecasts" --output "$$work/results"; \
	cp "$$work/results/leaderboard.json" results/uncensored.json; \
	$(BENCH) render --leaderboard results/uncensored.json --readme docs/reference.md --section uncensored

# Keyless, reduced comparison that exercises every CPU contender and both stages twice.
bench-ci:
	@set -eu; work=$$(mktemp -d); trap 'rm -rf "$$work"' EXIT; \
	$(UV) run --locked python tests/fixtures/bench_chain.py "$$work/data"; \
	for run in a b; do \
	  $(BENCH) forecast --public "$$work/data/generated" --output "$$work/forecast-$$run" --cohort-only --size 64 --weeks 2; \
	  $(BENCH) evaluate --public "$$work/data/generated" --truth "$$work/data/truth" \
	    --forecasts "$$work/forecast-$$run" --output "$$work/results-$$run" --mlflow-db "$$work/mlflow/bench.db"; \
	  $(BENCH) render --leaderboard "$$work/results-$$run/leaderboard.json" > "$$work/table-$$run.md"; \
	done; \
	cmp "$$work/results-a/leaderboard.json" "$$work/results-b/leaderboard.json"; \
	cmp "$$work/table-a.md" "$$work/table-b.md"; \
	cat "$$work/table-a.md"

# Geostatistics. Needs make data. On macOS LightGBM needs an OpenMP runtime (see the README).
GEOSTAT = $(UV) run --locked --group spatial python -m demand_planner.geostat

# Simplified GeoJSON geometry for QGIS and the regional view; needs make geo and make areas.
web-geometry:
	sh geo/export_web.sh

new-stores:
	$(GEOSTAT) new-stores

recovery:
	$(GEOSTAT) recovery

# Needs make web-geometry: the neighbours of each area are read from its GeoJSON.
spatial:
	$(GEOSTAT) spatial

# QGIS 3.44 LTR: one candidate point per AGEB with its distance to the nearest store; needs make geo and make areas.
sites-points:
	sh geo/run_sites.sh

# Where to open store 101: results/sites.json and geo/sites_scores.csv. Needs make data.
sites:
	$(GEOSTAT) sites

# GeoJSON of the eligible candidate sites for the QGIS project; needs make sites.
sites-web:
	sh geo/export_sites.sh

# Joins results/spatial.json and results/new_stores.json onto the GeoJSON properties.
web:
	$(GEOSTAT) web

# QGIS 3.44 LTR: rebuild the project, then export the README maps with qgis_process.
project:
	sh geo/build_project.sh

maps:
	sh geo/export_maps.sh docs/maps

# Per-product service level with the most profit, replayed on every store; needs make data.
service:
	$(UV) run --locked --group spatial python -m demand_planner.tool.service

# The suggested-order tool (web/). tool-data needs make data and the spatial group (LightGBM for the new stores' first orders).
tool-data:
	$(UV) run --locked --group spatial python -m demand_planner.tool.export --output web/data

tool-build:
	cd web && npm ci && npm run build

tool-test:
	cd web && npm test

# Firestore rules against the local emulator (needs Java 21+); no Google project or account.
tool-rules:
	cd web && npm run test:rules

# Real Chrome against the built site: browser-only mode, then Firebase mode on the Auth and Firestore emulators.
tool-e2e: tool-build
	cd web && npm run test:e2e:local && npm run test:e2e:firebase

# Advance the pilot chain one day per day since the history ended; writes results/live.json and results/live_orders.json.
live:
	$(UV) run python -m demand_planner.live $(LIVE_ARGS)

# Offline: no INEGI download needed.
test:
	$(UV) run pytest

# Needs make geo first.
test-geo:
	$(UV) run pytest -m geo

test-geostat:
	$(UV) run --locked --group spatial pytest tests/test_geostat.py tests/test_web.py tests/test_sites.py

# Needs QGIS 3.44 LTR (CI: the qgis/qgis image).
test-qgis:
	$(UV) run --locked --group spatial pytest -m qgis

lint:
	$(UV) run ruff check .
	$(UV) run ruff format --check .

ci: lint data test

# Fills the numbers of README.md (English) and README.es.md (Spanish) from results/; CI fails when either is stale.
readme:
	$(UV) run python -m demand_planner.casestudy

readme-check:
	$(UV) run python -m demand_planner.casestudy --check

links:
	$(UV) run python -m demand_planner.links --external
