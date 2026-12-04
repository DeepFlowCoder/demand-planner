UV ?= uv

.PHONY: setup geo stores model areas data test test-geo lint ci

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
