UV ?= uv

.PHONY: setup geo stores model areas data bench bench-ci test test-geo lint ci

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
	$(BENCH) render --readme README.md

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

# Offline: no INEGI download needed.
test:
	$(UV) run pytest

# Needs make geo first.
test-geo:
	$(UV) run pytest -m geo

lint:
	$(UV) run ruff check .
	$(UV) run ruff format --check .

ci: lint test
