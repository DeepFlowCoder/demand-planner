# demand-planner

**Fictitious sales over real Mexico City geography (INEGI).** Every store, sale and order in this repository is
made up; the map, census and competitor counts come from INEGI public data.

This is the data and model benchmark layer of a suggested-order tool for convenience-store managers: a fictitious chain of about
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

## Forecast and order benchmark

Run `make data`, then `make bench`. The benchmark makes the forecasts first, from `data/generated/`
alone. Evaluation then reads realized demand from `data/truth/demand.parquet`. The output is
`results/leaderboard.json`, the table below, a per-store daily replay in `results/replay_by_store.parquet`,
and a local MLflow SQLite experiment in `results/mlflow/`. Nothing calls a remote tracking server.

`make bench-ci` runs a reduced two-cut comparison twice without keys or pretrained checkpoints and
checks that the JSON and table match across runs. On macOS the LightGBM wheel needs an OpenMP runtime
(`libomp`); the Linux CI runner already supplies its runtime.

To include zero-shot models, supply local [Chronos-2](https://huggingface.co/amazon/chronos-2) and
[TimesFM 2.5](https://huggingface.co/google/timesfm-2.5-200m-pytorch) checkpoints. Download `config.json`
and `model.safetensors` for each beforehand; the benchmark itself never downloads weights.

```sh
make bench BENCH_GROUPS='--group bench --group foundation' \
  BENCH_ARGS='--chronos /path/to/chronos --timesfm /path/to/timesfm' \
  BIGQUERY_PROJECT=your-sandbox-project
```

A full run takes hours on a laptop. The forecast stage records each finished model in `progress.json` in its output
folder. Running `python -m demand_planner.bench forecast` again with `--resume`, the same `--output` and the same
options keeps the finished models and redoes the rest. `make bench` deletes its work folder when it stops, so resuming
applies when the stages run directly.

- Each cutoff uses only observed sales through that evening, including censored sales, not true rates or future store openings.
  All contenders predict for the same fixed, seeded cohort of 1,000 series, stratified by borough, product category and
  store age. Only global LightGBM trains on all eligible store–product pairs.
- The manager repeats the exact same weekdays from last week, without an uncertainty adjustment. The seasonal naive model
  has the same median, with intervals calibrated from past week-over-week residuals. AutoETS has weekly seasonality.
  Global LightGBM refits weekly on observed lags of 7, 14 and 21 days and known Mexican calendar and event flags.
  No quantile uses its own earlier predictions as model inputs.
  TimesFM's p95 extrapolates its p80–p90 slope, since p95 is not a native output.
- Weekly metrics compare against true demand: MASE and mean scaled pinball loss use each series' mean absolute lag-seven
  difference in observed history; zero scales are reported via the scaled target count and excluded from scaled metrics.
  Bias is predicted minus realized units, and coverage is the fraction within p10–p90. The 95% intervals resample complete
  stores, keeping their products together and, for replay cost, their full histories together.
- Daily replay keeps separate FEFO inventory for each contender but uses the same observed sales history as forecast input.
  Orders arrive only on the scheduled delivery mornings. Suggested units use rank-aligned daily quantiles through the
  selling day before the next delivery after arrival, plus one display unit, less shelf and inbound units. Whole cases
  must fit shelf capacity. The expiry cap for bread and dairy uses expected median sales before expiry; when shelf life
  extends past the available forecast the cap extends the median daily average. This is not a calibrated joint quantile.
- Total MXN is lost unit margin, discarded units at cost, and daily holding cost at 25% of unit cost per year. The
  perfect-demand reference uses realized demand as every quantile and follows the same order policy. It measures the
  effect of removing forecast error, not a guaranteed lower bound. The report names any contender that costs less.
  A winner needs a complete cohort and an interval strictly below every other scored contender's.
- BigQuery ARIMA_PLUS and AI.FORECAST run only when `BIGQUERY_PROJECT` names a Google Cloud project without billing,
  such as a BigQuery sandbox, reachable with Application Default Credentials. Before forecasting, `make bench` reads the
  project's billing status with `gcloud` and refreshes the credentials, and stops if billing is on or unreadable or the
  credentials fail. After forecasting, the step reads billing again and uploads only the cohort's observed daily sales
  through the last cutoff, never realized demand, to a temporary dataset that it deletes before returning. ARIMA_PLUS
  fits each series at each daily origin on the same 84-day window as AutoETS; windows shorter than a year leave it
  without holiday effects. AI.FORECAST runs TimesFM 2.5 on the same windows. Both take p10 and p90 from the 80% interval,
  p80 from the 60% interval, p95 from the 90% interval and the median from the forecast value. Billing turned on
  meanwhile, an expired sign-in, a lost connection, a rejection by the service or an incomplete answer becomes that
  contender's status instead of a score, and the local forecasts are kept. `make bench-ci` never runs this step.
  In the full-cohort run below, BigQuery refused AI.FORECAST under the on-demand limit on CPU time per byte billed:
  billed at 10M analysis bytes, the query had to use less than 2,500 CPU seconds, and the 176,000 windows used 28,989.
  The service's message says capacity-based pricing has no such limit.

<!-- bench:start -->

Full comparison window: 1,000 series across 94 stores; 26 weekly cut(s) and 176 replay day(s).

| Contender | Lost margin (MXN) | Waste (MXN) | Holding (MXN) | Total (MXN) | 95% interval (MXN) |
| --- | ---: | ---: | ---: | ---: | ---: |
| autoets | 470,560.85 | 86,060.36 | 36,572.81 | 593,194.02 | 473,121.04 – 727,926.29 |
| bigquery-arima-plus | 476,499.77 | 87,667.13 | 35,764.93 | 599,931.83 | 480,857.20 – 732,801.35 |
| chronos-2 | 473,121.77 | 82,248.75 | 37,427.85 | 592,798.37 | 473,986.92 – 727,737.64 |
| lightgbm | 494,614.22 | 87,303.35 | 38,897.16 | 620,814.73 | 501,070.02 – 755,848.19 |
| manager-last-week | 783,286.10 | 102,224.72 | 24,277.11 | 909,787.93 | 768,551.23 – 1,068,334.01 |
| seasonal-naive | 504,756.24 | 196,197.58 | 37,129.16 | 738,082.98 | 607,045.30 – 885,226.77 |
| timesfm-2.5 | 472,353.59 | 79,240.45 | 36,247.55 | 587,841.59 | 468,617.01 – 720,938.28 |
| perfect-demand | 436,644.20 | 25,319.57 | 23,761.38 | 485,725.15 | 376,241.41 – 611,592.51 |

Decision: no winner. 95% cost intervals overlap.

- `bigquery-ai-forecast`: Not scored: BigQuery rejected the run (billingTierLimitExceeded): Query exceeded resource limits. This query used 28989 CPU seconds but would charge only 10M Analysis bytes. This exceeds the ratio supported by the on-demand pricing model. Please consider moving this workload to a capacity-based pricing model, which does not have this limit. 28989 CPU seconds were used, and this query must use less than 2500 CPU seconds.

<!-- bench:end -->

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
