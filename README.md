# demand-planner

**Fictitious sales over real Mexico City geography (INEGI).** Every store, sale and order in this repository is
made up; the map, census and competitor counts come from INEGI public data.

This is the data layer of a suggested-order tool for convenience-store managers: a fictitious chain of about
100 stores placed on real city blocks, an 81-product catalog, five suppliers with delivery days, daily demand
since 2024 and a simple ordering rule that creates stockouts and waste. Because the data is synthetic, the true
demand and the true effects are known and kept apart in `data/truth/`, so forecasting models can be scored
against the right answer.

## Quick start

Requires Python 3.12 and [uv](https://docs.astral.sh/uv/).

```sh
make setup   # uv sync
make geo     # download INEGI files (plain GET, no account) and derive the small tracked tables
make stores  # seeded choice of the 100 store blocks (geo/stores_seed.csv)
make areas   # QGIS 3.44 LTR: run geo/trade_areas.model3; the output is validated, then replaces geo/trade_areas.csv
make data    # fixed-seed generation -> data/generated/, data/truth/, data/MANIFEST.json
make test      # offline
make test-geo  # needs make geo: checks against the downloaded INEGI files
```

`make areas` runs the versioned model (edit `geo/build_model.py` and run `make model` to regenerate it). It needs `qgis_process` (QGIS 3.44 LTR). CI runs it in the `qgis/qgis:3.44` image with
`QT_QPA_PLATFORM=offscreen`; on macOS install the LTR cask and the script finds it.
`make data` only needs the tracked `geo/trade_areas.csv`, not QGIS.

## What is where

| Path | Content |
| --- | --- |
| `geo/stores_seed.csv` | 100 fictitious stores: real block (CVEGEO), borough, opening date 2019-2026 |
| `geo/trade_areas.model3` | QGIS model: stores on the blocks, Voronoi areas clipped to the city, census and competitors per area |
| `geo/trade_areas.csv` | Model output, one row per store (population, housing, schooling, cars, competitors). Areas cover the whole city (1,486 km2) and every store point lies inside its own block; the output is checked before it replaces the file |
| `geo/trade_areas.provenance.json` | Hashes of the inputs that produced `trade_areas.csv`; `make geo` never changes it |
| `geo/competitors_by_ageb.csv` | DENUE counts per Marco 2020 AGEB (all 2,431, zeros included): corner stores (SCIAN 461110) and minisupers (462112) |
| `geo/competitors_unassigned.csv` | DENUE points whose AGEB key is not in the Marco 2020 AGEB layer; an unmatched key does not show the point lies outside the urban area. They are left out of the per-AGEB table only: the model still counts every DENUE point by its coordinates inside each trade area, so the per-area competitor columns in `trade_areas.csv` include them |
| `geo/SOURCES.json` | Where each INEGI file comes from |
| `data/MANIFEST.json` | Seed, row counts and content hashes of every generated table |
| `data/truth/` | True demand (`demand.parquet`, not in git) and true effects (`zone_effects.csv`, `calendar_effects.csv`, `product_rates.csv`) |

## The simulation

- **Products**: refrescos, agua, botanas, pan, lacteos, abarrotes, limpieza and cuidado personal, each with case
  size, shelf life, cost, price and shelf capacity (set per category and pack size, never from a product's hidden demand rate).
- **Suppliers**: bread and dairy deliver daily; soft drinks and snacks three days a week; the chain warehouse
  twice a week. Orders go in the day before.
- **Demand** (daily, per store and product, from 2024-01-01): base rate × weekday × paydays (15th, 16th, 1st and
  month end) × Buen Fin × Christmas × Mexico's 2026 World Cup matches × a non-linear trade-area effect
  (saturating population, competitor pressure, schooling, car ownership) × a hidden smooth spatial field ×
  new-store ramp-up × gamma-Poisson noise.
- **Inventory**: an order-up-to rule on a smoothed estimate of the manager's own sales, rounded to cases and
  capped by shelf capacity. Sales are censored by stockouts, perishables expire first-in-first-out and are
  wasted.
- **Weekly cuts**: weekly cutoffs over the last six months, each with horizons of 1 to 7 days
  (`demand_planner.data.cuts`). A cut view holds history up to its cutoff, the stores already open with their
  point-in-time columns, and public event flags (never the generator's multipliers). Trade-area attributes
  are not in cuts: the Voronoi areas use the final store network and the DENUE edition has no reference date.
  Tests fail if a cut sees later data or a column outside the allowed list.

## INEGI data and terms of use

Geography and census come from INEGI (Instituto Nacional de Estadística y Geografía), downloaded without an
account:

- Marco Geoestadístico 2020, Ciudad de México (product 889463807469, CRS EPSG:6372).
- Censo de Población y Vivienda 2020, resultados por AGEB y manzana urbana, Ciudad de México.
- Directorio Estadístico Nacional de Unidades Económicas (DENUE), Ciudad de México.

Source: INEGI. The data are transformed here (joined, aggregated, clipped into trade areas) and no INEGI
endorsement is implied. INEGI publishes its data under its terms of free use
(<https://www.inegi.org.mx/inegi/terminos.html>); read them before reusing the files. Only DENUE
counts of corner stores and minisupers per AGEB (and the two unmatched totals) and per-area aggregates are committed to git, never establishment-level records. The
raw files stay in `data/raw/` (ignored). Census values that INEGI withholds are blank, and AGEB boundaries are
the 2020 edition.

## License

MIT, see `LICENSE`. The licence covers this code and the synthetic data; INEGI data keep INEGI's terms.
