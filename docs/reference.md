# demand-planner: technical reference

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
| `geo/demand-planner.qgz` | QGIS project: styled layers and the three print layouts of the maps below |
| `geo/web/` | Simplified GeoJSON of stores, trade areas and boroughs, with the results joined on |
| `docs/maps/` | The exported maps shown in this README |
| `results/new_stores.json`, `results/recovery.json`, `results/spatial.json` | First order of new stores, recovered effects, Moran's I and LISA |
| `src/demand_planner/live.py`, `src/demand_planner/pilot.py`, `results/live.json`, `results/live_orders.json` | The chain after the history ends as a pilot: one more day per night under two rules, the arms' pesos, the difference-in-differences estimate, the twin truth, the forecasters' grades and the champion |
| `src/demand_planner/tool/` | The suggested-order engine and the export that writes `web/data/` |
| `web/` | The manager web: sources, build, unit tests, Firestore rules, rules tests and browser journeys |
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

The BigQuery row needs the owner's Google sign-in, so `make bench` without `BIGQUERY_PROJECT` leaves it out. To keep the
committed row, run `evaluate` with `--carry results/leaderboard.json` before overwriting it: a BigQuery total from the
same cutoffs and cohort is kept and marked `rerun: false`. A carried row has no per-store costs, so it never enters the
paired comparison or decides the winner.

`python -m demand_planner.bench whatif --forecasts <dir>` replays the same stored forecasts, and perfect demand, with
three changed inputs (shelf space reallocated within each store, one more delivery day per supplier, shelf capacity
times 1.5) and writes `results/whatif.json`; the baseline of each must equal the leaderboard's total. The order engine's
defaults do not change.

`make bench-ci` runs a reduced two-cut comparison twice without keys or pretrained checkpoints and
checks that the JSON and table match across runs.

LightGBM is a core dependency (the tool's forecaster for the chain), so `make test`, `make live` and the benchmark all
load it. On macOS its wheel needs an OpenMP runtime (`libomp`); the Linux CI runner already supplies its runtime.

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
  has the same median, with intervals calibrated from past week-over-week residuals. The stockout-aware naive model
  is the same forecast after replacing each stockout day's sales in its 28-day window with the median of that
  weekday's non-stockout days (the public `stockout` column); a weekday with none keeps its observed sales. AutoETS has weekly seasonality.
  Global LightGBM refits weekly on observed lags of 7, 14 and 21 days and known Mexican calendar and event flags.
  No quantile uses its own earlier predictions as model inputs. Three more contenders, `lightgbm-uncensored`,
  `lightgbm-km` and `lightgbm-poisson`, are the same model trained on, and reading its lags from, sales whose stockout
  days are raised to an estimate of the demand (`bench/censoring.py`: the median of the non-stockout days of nine
  centred weeks, a Kaplan-Meier estimate that keeps the stockouts as censored sales, and a censored Poisson). They
  are scored on their own run (`results/uncensored.json`, below), not in the table of the contenders that decide the
  winner.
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
  A winner needs a complete cohort and a paired 95% store-bootstrap interval of its cost difference that excludes zero against every other scored contender; overlapping marginal intervals do not block it.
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
| bigquery-arima-plus (not rerun) | 476,499.77 | 87,667.13 | 35,764.93 | 599,931.83 | 480,857.20 – 732,801.35 |
| chronos-2 | 473,121.77 | 82,248.75 | 37,427.85 | 592,798.37 | 473,986.92 – 727,737.64 |
| lightgbm | 494,614.22 | 87,303.35 | 38,897.16 | 620,814.73 | 501,070.02 – 755,848.19 |
| manager-last-week | 783,286.10 | 102,224.72 | 24,277.11 | 909,787.93 | 768,551.23 – 1,068,334.01 |
| seasonal-naive | 504,756.24 | 196,197.58 | 37,129.16 | 738,082.98 | 607,045.30 – 885,226.77 |
| stockout-aware-naive | 513,815.80 | 173,300.32 | 36,684.44 | 723,800.56 | 595,475.66 – 868,647.15 |
| timesfm-2.5 | 472,353.59 | 79,240.45 | 36,247.55 | 587,841.59 | 468,617.01 – 720,938.28 |
| perfect-demand | 436,644.20 | 25,319.57 | 23,761.38 | 485,725.15 | 376,241.41 – 611,592.51 |

Paired differences on the same store draws; a pair is separated when the interval excludes zero.

| Cheaper | Than | Saving (MXN) | 95% paired interval (MXN) | Stores cheaper | Separated |
| --- | --- | ---: | ---: | ---: | :---: |
| timesfm-2.5 | chronos-2 | 4,956.78 | 1,288.32 – 8,945.41 | 62 of 94 | yes |
| timesfm-2.5 | autoets | 5,352.43 | 1,779.65 – 8,977.79 | 66 of 94 | yes |
| timesfm-2.5 | lightgbm | 32,973.14 | 23,974.69 – 43,157.13 | 81 of 94 | yes |
| timesfm-2.5 | stockout-aware-naive | 135,958.97 | 108,951.41 – 165,598.52 | 90 of 94 | yes |
| timesfm-2.5 | seasonal-naive | 150,241.39 | 119,894.09 – 184,280.59 | 90 of 94 | yes |
| timesfm-2.5 | manager-last-week | 321,946.34 | 288,371.87 – 359,214.24 | 94 of 94 | yes |
| chronos-2 | autoets | 395.66 | -4,067.04 – 4,919.67 | 41 of 94 | no |
| chronos-2 | lightgbm | 28,016.37 | 19,060.94 – 37,837.68 | 79 of 94 | yes |
| chronos-2 | stockout-aware-naive | 131,002.20 | 105,207.96 – 160,578.19 | 90 of 94 | yes |
| chronos-2 | seasonal-naive | 145,284.61 | 116,366.77 – 178,649.39 | 91 of 94 | yes |
| chronos-2 | manager-last-week | 316,989.56 | 283,087.92 – 354,209.77 | 94 of 94 | yes |
| autoets | lightgbm | 27,620.71 | 18,462.27 – 38,027.31 | 76 of 94 | yes |
| autoets | stockout-aware-naive | 130,606.54 | 104,502.55 – 160,037.21 | 92 of 94 | yes |
| autoets | seasonal-naive | 144,888.96 | 115,640.44 – 178,505.02 | 92 of 94 | yes |
| autoets | manager-last-week | 316,593.91 | 283,019.74 – 353,844.34 | 94 of 94 | yes |
| lightgbm | stockout-aware-naive | 102,985.83 | 80,676.65 – 126,919.12 | 88 of 94 | yes |
| lightgbm | seasonal-naive | 117,268.25 | 91,943.10 – 144,575.78 | 86 of 94 | yes |
| lightgbm | manager-last-week | 288,973.20 | 258,625.92 – 322,143.84 | 94 of 94 | yes |
| stockout-aware-naive | seasonal-naive | 14,282.42 | 7,963.30 – 21,218.27 | 60 of 94 | yes |
| stockout-aware-naive | manager-last-week | 185,987.37 | 157,271.88 – 215,442.73 | 86 of 94 | yes |
| seasonal-naive | manager-last-week | 171,704.95 | 140,792.53 – 202,852.87 | 81 of 94 | yes |

Decision: timesfm-2.5. Its paired 95% interval of the cost difference excludes zero against every other contender.

- `bigquery-ai-forecast`: Not scored: BigQuery rejected the run (billingTierLimitExceeded): Query exceeded resource limits. This query used 28989 CPU seconds but would charge only 10M Analysis bytes. This exceeds the ratio supported by the on-demand pricing model. Please consider moving this workload to a capacity-based pricing model, which does not have this limit. 28989 CPU seconds were used, and this query must use less than 2500 CPU seconds.
- `bigquery-arima-plus`: Not rerun: total kept from the run of 2026-11-23; it needs a Google sign-in.

<!-- bench:end -->

### Sales with the stockout days raised to estimated demand (decision 008)

`make bench-uncensored` forecasts the same cohort and cutoffs with plain `lightgbm` and with the three
`lightgbm-*` contenders that train on, and read their lags from, sales whose stockout days are raised to an
estimate of the demand (`bench/censoring.py`), and writes `results/uncensored.json`. The pairs below use the same
2,000 store draws as the table above; a contender beats another when the interval of the difference excludes zero.

<!-- uncensored:start -->

Full comparison window: 1,000 series across 94 stores; 26 weekly cut(s) and 176 replay day(s).

| Contender | Lost margin (MXN) | Waste (MXN) | Holding (MXN) | Total (MXN) | 95% interval (MXN) |
| --- | ---: | ---: | ---: | ---: | ---: |
| lightgbm | 494,614.22 | 87,303.35 | 38,897.16 | 620,814.73 | 501,070.02 – 755,848.19 |
| lightgbm-km | 489,759.87 | 99,930.60 | 38,678.38 | 628,368.85 | 507,837.82 – 763,662.54 |
| lightgbm-poisson | 488,838.94 | 99,398.03 | 38,875.03 | 627,112.00 | 506,575.63 – 762,371.85 |
| lightgbm-uncensored | 493,103.58 | 91,362.69 | 38,646.09 | 623,112.36 | 503,214.74 – 757,594.67 |
| manager-last-week | 783,286.10 | 102,224.72 | 24,277.11 | 909,787.93 | 768,551.23 – 1,068,334.01 |
| seasonal-naive | 504,756.24 | 196,197.58 | 37,129.16 | 738,082.98 | 607,045.30 – 885,226.77 |
| perfect-demand | 436,644.20 | 25,319.57 | 23,761.38 | 485,725.15 | 376,241.41 – 611,592.51 |

Paired differences on the same store draws; a pair is separated when the interval excludes zero.

| Cheaper | Than | Saving (MXN) | 95% paired interval (MXN) | Stores cheaper | Separated |
| --- | --- | ---: | ---: | ---: | :---: |
| lightgbm | lightgbm-uncensored | 2,297.63 | -868.89 – 5,541.17 | 43 of 94 | no |
| lightgbm | lightgbm-poisson | 6,297.27 | 2,854.52 – 9,603.29 | 57 of 94 | yes |
| lightgbm | lightgbm-km | 7,554.12 | 4,457.75 – 11,079.36 | 48 of 94 | yes |
| lightgbm | seasonal-naive | 117,268.25 | 91,943.10 – 144,575.78 | 86 of 94 | yes |
| lightgbm | manager-last-week | 288,973.20 | 258,625.92 – 322,143.84 | 94 of 94 | yes |
| lightgbm-uncensored | lightgbm-poisson | 3,999.64 | 586.95 – 7,661.15 | 62 of 94 | yes |
| lightgbm-uncensored | lightgbm-km | 5,256.49 | 2,477.02 – 8,465.26 | 63 of 94 | yes |
| lightgbm-uncensored | seasonal-naive | 114,970.62 | 90,515.53 – 142,039.62 | 86 of 94 | yes |
| lightgbm-uncensored | manager-last-week | 286,675.57 | 257,261.77 – 319,393.42 | 94 of 94 | yes |
| lightgbm-poisson | lightgbm-km | 1,256.85 | -1,286.89 – 4,070.33 | 33 of 94 | no |
| lightgbm-poisson | seasonal-naive | 110,970.98 | 86,615.37 – 137,425.67 | 86 of 94 | yes |
| lightgbm-poisson | manager-last-week | 282,675.93 | 252,789.49 – 315,183.26 | 94 of 94 | yes |
| lightgbm-km | seasonal-naive | 109,714.13 | 85,851.72 – 135,638.55 | 84 of 94 | yes |
| lightgbm-km | manager-last-week | 281,419.08 | 251,721.03 – 313,977.69 | 94 of 94 | yes |
| seasonal-naive | manager-last-week | 171,704.95 | 140,792.53 – 202,852.87 | 81 of 94 | yes |

<!-- uncensored:end -->

## New stores, recovered effects and where the error clusters

`make new-stores`, `make recovery`, `make spatial` and `make web` write `results/new_stores.json`,
`results/recovery.json` and `results/spatial.json`, and join them onto the GeoJSON in `geo/web/`.
Everything is fictitious data on INEGI geography, so each result can be checked against the generator's truth.

**First order of a new store.** For the 33 stores that opened between 2025-01-01 and 2026-08-10, the first
28 days are forecast three ways: the mean of similar stores in the same borough (fallback: the chain, for 2 stores),
and LightGBM without and with the store's area variables (Censo 2020 and DENUE). Errors are pooled over stores;
intervals are 95%, bootstrapped over stores. Pesos are replayed through the ordering rule (lost margin, waste, holding).

| Method | WAPE | Lost sales MXN | Waste MXN | Total MXN |
| --- | --- | --- | --- | --- |
| similar stores | 0.80 | 36,341 | 301,658 | 358,065 |
| LightGBM, no area variables | 0.53 | 68,078 | 122,247 | 207,448 |
| LightGBM, area variables | 0.50 | 57,135 | 127,649 | 201,722 |

The area variables did not help measurably: every 95% interval of the difference between the two LightGBM
versions includes zero (error, lost sales, waste and total pesos). Both LightGBM versions clearly beat the
similar-stores mean on error, waste and total pesos; the similar-stores mean loses fewer sales only because it
over-orders (bias +0.56), which is what the waste column pays for.

**Recovered effects.** `results/recovery.json` compares what the model learned for each area variable with the
generator's true effect, reading every store from a fit that held its whole fold of stores out (10 store-grouped
folds), so a store's area values cannot act as its identifier. Competitors (mean correlation 0.75, 8 categories with a
true effect) and population (0.51, 8) are recovered. Schooling (0.10, 4 categories) is not, and cars per home
(-0.17, 3 categories) is not either. Refitting on shuffled areas gives 0.04 for competitors, -0.17 for population,
0.00 for schooling and 0.04 for cars: values of about this size, in either direction, are what noise looks like here.

**Spatial error.** `results/spatial.json` has Moran's I (PySAL `esda`, 9,999 permutations) of the held-out error per store area,
with its p value, local Moran (LISA) per area and per borough, and its overlap with the hidden spatial field.
Areas are neighbours when their polygons touch (5.6 neighbours on average). With area variables I = 0.28 (p = 0.0002),
without them 0.20 (p = 0.001); shuffled controls show nothing (p > 0.3). By borough the pattern is not significant
(p = 0.10 and 0.40). The error is negatively correlated with the hidden field (Spearman -0.52 with area variables):
the models under-forecast where the field is high, and 19 of the 20 stores in significant clusters have that sign.
The field is not the only cause: the models learn from sales capped by stockouts, so part of the under-forecast is
censored demand where stockouts are frequent. The error tracks lost margin (r = -0.65) more closely than the field
(r = -0.51).

**Maps.** `geo/demand-planner.qgz` holds the styled layers and three print layouts (`faltantes`, `merma`,
`lisa`). `make project` rebuilds it with QGIS 3.44 LTR's Python and `make maps` exports the layouts with
`qgis_process`, as the `qgis-maps` CI job does in the `qgis/qgis:3.44` image. On a Mac use the native QGIS-LTR
cask; do not use a VM. `make web-geometry` writes the simplified GeoJSON of stores, areas and boroughs
(32 to 68 KB each) used by the regional view.

![Lost sales](maps/faltantes.png)
![Waste](maps/merma.png)
![LISA of the forecast error](maps/lisa.png)

## Suggested-order tool for managers

`web/` is the Spanish web a store manager uses each morning, over the same fictitious data: **Pedido del día**,
**Tienda nueva**, **Piloto** and **Vista regional**. A banner saying the data is fictitious is always on screen.

```sh
make data tool-data   # engine files in web/data/ (about 45 MB; not in git): 100 stores x 91 days x 81 products
make tool-build       # npm ci, then bundle web/ into web/dist/
make tool-test tool-rules tool-e2e
node web/scripts/serve.mjs   # http://127.0.0.1:4173 (reads web/dist)
```

**Engine** (`demand_planner.tool.engine`, on `demand_planner.orders`, the policy the benchmark also replays). For each
store, supplier and product the suggested quantity is the quantile of the product's own service level (the cheapest of
the candidate levels on the 13 weeks before the replay window, scored on the window itself, in
results/service_levels.json; the category levels, pan 80%, lacteos, limpieza and cuidado personal 90%, the rest
95%, are the baseline it is compared with and the fallback when the file is missing) of the demand until the next delivery after the one this order
brings, plus a minimum display of one piece, less shelf stock and units on the way; rounded up to whole cases, then
capped by shelf capacity and by what sells before the product expires. Every number is kept in the line (protected
days, p10/p50/p90 of the forecast, service demand, target, need, uncapped cases, both caps, which cap bound), and the
page shows them in the line's "?" breakdown. A supplier that does not deliver tomorrow gets no order that day. The replay forecast
is the chain's LightGBM, trained on a year of the chain's history with the stockout days raised to estimated demand (refit weekly, decision 008; the latest live day uses the live run's champion) because it beats seasonal-naive by a paired
95% interval that excludes zero and, unlike AutoETS, finishes the 91 replay days in minutes on a CPU without keys; the
exported files only need daily quantiles, so another forecaster can replace it. The command line and MCP forecast one
store's own CSV with AutoETS (decision 006). The shelf figure and the units on the way come from the
generated data; in this chain an order always arrives the next morning, so units on the way are always zero.

**Pedido del día** opens on the latest live day (the order lines the live run's champion suggests tonight, with no outcome: the page keeps only the newest live day and never shows a live day's result). It is otherwise a replay: pick any of the 91 days that end a week before the data ends, so what happened is known.
Supplier tabs show each line's forecast and range, shelf, suggested cases and an editable order in cases; a change needs a
reason from a list, a negative or fractional number is refused, and an order above the shelf capacity is flagged. The
total is in pesos. CSV and PDF export what is on screen. "Enviar pedido" saves it and shows what happened over the days
it covers: shortage and leftover for the suggestion, the manager's order and the store's old rule, with a cost
estimate per order (lost margin for a shortage; for leftovers the share of their cost that expires in one more cover
period, h / shelf life, capped at 1). It is one window per order, not a replay of later days, and `web/src/outcome.js`
and `window_cost` share their cases in `tests/fixtures/outcome_cases.json`.

**Tienda nueva** shows the first order of each of the 33 stores that opened since 2025, placed the evening before its
first sale from the zone's census and competitors (the LightGBM area model of the section above), next to the
chain's template opening stock.

**Vista regional** is a MapLibre GL map without a tile service (no keys, works offline) of the 100 stores and 16
boroughs, coloured by shortage margin, waste or forecast error, filtered by borough or by stores opened since 2025,
and it counts how many of the visitor's own saved changes helped, hurt or made no difference on their window.

**Where orders live.** `web/dist/config.json` picks the backend at build time:

| Mode | Build | Orders stored |
| --- | --- | --- |
| Pages, no accounts | `make tool-build` | In the browser (`localStorage`); changes are exported as CSV or PDF |
| Firebase Spark | `FIREBASE_WEB_CONFIG='{...}' npm run build` in `web/` | Firestore under `users/{uid}/orders`, one anonymous session per visitor |

`web/firestore.rules` lets a visitor read and write only `users/{their uid}/orders/*` and validates each document;
`make tool-rules` and `make tool-e2e` run against the local emulators with the demo project `demo-demand-planner`,
which never reaches Google. Publishing needs a Firebase project with Anonymous sign-in enabled, `firebase deploy`
(Hosting and Firestore rules) and, for CI, a keyless Workload Identity Federation link limited to this repository and
`main`; none of that is in this repository yet.

## The chain lives

The history ends on 2026-11-30, but the chain does not stop. `make live` continues the simulation one day at a time
with the same stock, ordering and demand rules as the history (`Inventory.day` runs both), and since 2026-12-01 it
does so as a pilot with a control group (decision 007).

**Two worlds, one set of customers.** Demand depends only on the seed and the day, never on stock, so the chain runs
twice with the same customers: in one world every store orders by the manager's rule, in the other every store
orders what the engine suggests (LightGBM trained on sales with the stockout days raised to estimated demand, refit
weekly, decisions 006 and 008; the series that did not sell on each of the last 21 days keep the rule). `demand_planner.pilot.assign_arms` puts 50 stores in the pilot and 50 in the control with
a fixed seed, stratified by alcaldía and by size (above or below the median daily units of the 13 weeks before
2026-12-01), dealt so every stratum splits within one store. A pilot store is read from the engine's world and a
control store from the manager's, which is what a real pilot would observe.

`results/live.json` holds, per live day:

| Field | Meaning |
| --- | --- |
| `wape_sales`, `wape_demand`, `bias_demand`, `coverage_80` | The forecast of the day before from `lightgbm-poisson`, the chain's LightGBM, against units sold, against true demand (which the forecaster never sees), its signed error, and the share of series inside the 10th to 90th percentile; read on the observed world |
| `arms.pilot`, `arms.control` | Pesos of margin lost to stockouts, waste at cost and holding (25% a year on end-of-day stock), summed over the arm's stores |
| `twin.manager`, `twin.engine` | The same pesos for all 100 stores in each world |
| `champion` | The forecaster the page suggests with that evening |

and at the top: `pilot.did` (difference-in-differences: the change in cost per store per day from the 13 weeks
before to the live days, pilot minus control, with a 95% interval that resamples stores inside each arm, 2,000
draws, seed 20261222), `pilot.twin_pilot_stores` and `pilot.twin_all_stores` (what the engine truly saves, from the
two worlds, with the stores it helped), `pilot.before` (the daily cost per store of each arm before the pilot),
`pilot.arms` (which stores are in which arm), `comparison` and `switches` (the champion's challengers and any
change), and `grades` (every graded forecaster's loss per store per day).

**Grading and the champion.** Each night every keyless forecaster of the benchmark (seasonal-naive, the stockout-aware
one, manager-last-week, AutoETS, LightGBM, and LightGBM trained on uncensored sales) forecasts the next day for the series the chain has data for; the day
after, each forecast is scored in pesos (the quantile loss times the unit margin, summed per store). The champion
starts as the chain's uncensored LightGBM and changes only when a challenger's loss is lower with a paired 95% interval over the same
stores that excludes zero, and only after seven graded days. The champion makes tonight's suggestion on the page
(`results/live_orders.json`, one order per store); the pilot stores keep ordering with the uncensored LightGBM so the treatment does
not change during the experiment (decision 008 recomputed every live day since 2026-12-01 with it, so the arms were
treated the same each day). AutoETS takes minutes a day, so its grades of earlier nights are read back from
`results/live.json`; delete the `grades` key or pass `--fresh` to recompute them.

A day's randomness depends only on the seed and the day number, so replaying all live days gives the same result as
advancing one a night: the nightly workflow (`.github/workflows/live.yml`, 06:30 UTC) keeps no state but the two
files it commits, and `.github/workflows/pages.yml` rebuilds the page when it finishes. `make live
LIVE_ARGS="--through 2026-12-31"` picks the last day and `--orders orders.csv` (columns `store_id, product_id, date,
units`) replaces the manager's rule for tomorrow's delivery in the manager's world with the units a manager placed.
Stores that open after the history ends are not supported yet.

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
