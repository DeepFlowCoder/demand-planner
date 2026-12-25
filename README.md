# demand-planner

> Spanish version: [README.es.md](README.es.md)

**Fictitious sales over real INEGI geography.** The stores, sales and orders in this repository are invented; the
maps, census and competitors are public INEGI data. It is the case of a fictitious chain of convenience stores in
Mexico City and of the tool that suggests its orders.

<!-- case:datos -->
- 100 fictitious stores on real blocks in 16 boroughs of Mexico City; 33 opened since 2025.
- 81 products in 8 categories and 5 suppliers with different delivery days.
- Daily sales per store and product through 2026-11-30: 6,706,233 rows.
<!-- /case:datos -->

## The store manager's problem

Every morning the manager of a store decides how much to order from each supplier, for what will sell tomorrow and the
days after. Today they order what they ordered last week. If they order too little, the product runs out and the sale
is lost; if they order too much, what does not sell expires. Suppliers deliver on different days, bread and dairy last
only a few days, and the shelf has a fixed size. The manager has no time to do the math for 81 products, and does not
trust a black box that does not explain its quantity.

## Discovery questions

Before building anything, these are the questions asked of a real chain, and what was done here with each:

1. What costs more today, the shortage or the waste? Both are measured in pesos (see below).
2. When does each supplier deliver, and how far ahead is the order placed? Each supplier has its days; an order covers
   up to the delivery that follows tomorrow's.
3. What is done today, and under what rule? The manager repeats last week; that rule is the point of comparison.
4. How will we know it works? Against the peso cost of that rule, in a day-by-day replay.
5. What data exists? Date, product, sales and stock; that is enough for the tool (see "Use it with your store").
6. What does a new store with no history order? See "New stores".
7. Who decides the order? The manager: the tool suggests, explains and lets them edit.

## Why there are shortages and waste

A forecast is never exact, and the two errors do not cost the same: a shortage loses the margin of the sale; waste loses
the cost of the product. So the tool does not order "the expected amount". It orders the quantity that covers a service
level per product, chosen for what earns the most in the 13 weeks before the replay
(`results/service_levels.json`; the levels by category, bread 80%, dairy, cleaning and personal care 90%, the rest 95%,
are the baseline it is compared against and the fallback without that file), with a cap for what fits on the shelf and
for what sells before it expires. Each line keeps its numbers and the reason, in words.

The design decisions, including the decision to use fictitious data, are in [`docs/decisions/`](docs/decisions/README.md)
(in Spanish).

## Where the tool lives and QGIS

- **Command line and MCP** (local): see the next section.
- **[Manager page](https://deepflowcoder.github.io/demand-planner/)** (`web/`): Pedido del día (it opens on the last live
  day), Tienda nueva, Piloto and Vista regional. The screen names stay in Spanish. It works without accounts, saving
  orders in the browser, or with Firebase (Spark plan, no charge). It is not yet published in a Firebase project; see
  [the decision](docs/decisions/004-donde-vive.md) and [the technical reference](docs/reference.md).
- **QGIS 3.44 LTR**: the model [`geo/trade_areas.model3`](geo/trade_areas.model3) computes each store's trade area from
  its census and competitors, and the project [`geo/demand-planner.qgz`](geo/demand-planner.qgz) draws the maps below.
  CI runs both in the official QGIS image.

## Use it with your store

It requires Python 3.12 and [uv](https://docs.astral.sh/uv/). The files are processed on your computer; the command
makes no network connections.

```sh
uv run demand-planner order examples/ventas.csv examples/inventario.csv
uv run demand-planner explain examples/ventas.csv examples/inventario.csv "Cola 600 ml"
```

| File | Columns |
| --- | --- |
| `ventas.csv` | `fecha` (YYYY-MM-DD), `producto`, `ventas`: one row per day and product; at least 28 days |
| `inventario.csv` | `producto`, `existencia`; optional: `en_camino`, `caja`, `vida_util_dias`, `capacidad`, `nivel_servicio` (0.8, 0.9, 0.95 or 0.99), `dias_entrega` (`lun mie vie` or `0 2 4`) |

The files in [`examples/`](examples) are a fictitious store (`python -m demand_planner.example` regenerates them). An
error names the file, the row and the column. `--salida pedido.csv` saves the full order with the reason for each line;
`--fecha` asks for the close of an earlier day.

**MCP server** for Claude Desktop and Antigravity: `uv run demand-planner mcp --root carpeta`. It is read-only, local and
limited to that folder, with three tools (suggest an order, explain a line, summarize the backtest). The configuration
of each application is in [`docs/mcp/`](docs/mcp/README.md).

## Results and savings in pesos

What each ordering rule costs, computed from `results/leaderboard.json`:

<!-- case:costos -->
Day-by-day replay of 176 days on a sample of 1,000 series (product by store) from 94 stores. Mexican pesos of the sample, with a 95% interval.

| Ordering rule | Lost sales | Waste | Inventory cost | Total | 95% interval of the total |
| --- | ---: | ---: | ---: | ---: | --- |
| The manager orders last week's amounts | $783,286 | $102,225 | $24,277 | $909,788 | $768,551 to $1,068,334 |
| Tool's forecast (LightGBM before decision 008, quantiles) | $494,614 | $87,303 | $38,897 | $620,815 | $501,070 to $755,848 |
| Reference: true demand known | $436,644 | $25,320 | $23,761 | $485,725 | $376,241 to $611,593 |

**Saving:** $288,973 in the sample and over these 176 days, 32% of the manager's cost. Knowing the true demand would save about $424,063, the ceiling of what a forecast can improve. Comparing the two rules store by store with the same resamples, the 95% interval of the saving is $258,626 to $322,144 and excludes zero: the tool costs less in 94 of 94 stores.
Lost sales weigh 86% of the manager's cost and waste 11%.
<!-- /case:costos -->

### What remains even with perfect demand

What changing a limit of the order would change, computed from `results/whatif.json`:

<!-- case:anaquel -->
With perfect demand the order still loses $436,644 of sales, because `suggest_order` does not order more than fits on the shelf or more than sells before it expires, and suppliers deliver on fixed days. The same 176 days were replayed with three changes to those limits, without touching the tool's values. Each saving is compared with its own baseline store by store, with the same resamples.

| Change | Saving in the total | 95% interval | Stores that save | Lost sales it removes | Share of lost sales with perfect demand | Verdict |
| --- | ---: | --- | ---: | ---: | ---: | --- |
| **With perfect demand** | | | | | | |
| Split each store's shelf space by margin and demand | -$14,993 | -$58,745 to $31,917 | 33 of 94 | -$17,340 | -4.0% | not separable from no change |
| One extra delivery day for each supplier that does not deliver daily | $284,124 | $221,048 to $354,795 | 94 of 94 | $282,259 | 64.6% | helps |
| Shelf times 1.5 (reference) | $337,004 | $258,639 to $424,516 | 89 of 94 | $339,854 | 77.8% | helps |
| **With the tool's forecast (LightGBM before decision 008)** | | | | | | |
| Split each store's shelf space by margin and demand | -$26,203 | -$66,142 to $17,275 | 30 of 94 | -$30,332 | -6.9% | not separable from no change |
| One extra delivery day for each supplier that does not deliver daily | $251,007 | $199,683 to $307,826 | 94 of 94 | $250,453 | 57.4% | helps |
| Shelf times 1.5 (reference) | $320,103 | $243,755 to $404,772 | 78 of 94 | $333,883 | 76.5% | helps |

They do not help: split each store's shelf space by margin and demand with perfect demand; split each store's shelf space by margin and demand with the tool's forecast (LightGBM before decision 008). Their best estimate is a higher cost, not a saving.

The extra day is added at the midpoint of each supplier's longest gap between deliveries (ALM Saturday, BOT Sunday, REF Saturday); it was fixed with the calendar, before seeing which one works best. Space is shared by unit margin, using the observed sales of the previous 84 days, in full cases, with at least one case per product: 40,406 units in total against 40,422. Savings are measured on the total (lost sales, waste and inventory) and, separately, on lost sales. Removing the shelf-life limit was not tested. None of the three changes is part of the product: the tool's values do not change.
<!-- /case:anaquel -->

### Forecasts, with intervals

<!-- case:modelos -->
Among the 7 forecasts scored, the total ranges from $587,842 (timesfm-2.5) to $738,083 (seasonal-naive). Benchmark decision: timesfm-2.5 wins, with a paired 95% interval of the difference that excludes zero against all the others.

The p10-to-p90 range the manager sees should contain 80% of the true sales; across 26 weekly cutoffs it contains 83%.
<!-- /case:modelos -->

The benchmark decides with paired differences, store by store; see [the decision](docs/decisions/006-comparaciones-pareadas.md)
(in Spanish). The tool uses LightGBM in the chain, trained on sales with the stockout days raised to an estimate of the demand the
shelf cut off ([decision 008](docs/decisions/008-demanda-censurada.md), in Spanish; the costs table ("What each ordering rule costs") and the shelf table score the plain
LightGBM of decision 006) (the nightly run, the replay of the manager page and the service
levels; the last live day uses the night's champion, which the Piloto view shows) and AutoETS with single-store CSV
files, because they are the cheapest that clearly beat last week's amount for the same weekday, run without keys on one
CPU, and fit in the nightly run and on the page. The detail of each model is in [`docs/reference.md`](docs/reference.md).

### Against the truth

Because the data are invented, the generator keeps the true effects of each area on demand. They are compared with what
the models learned, with each store left out of the fit that scores it:

<!-- case:verdad -->
| Area variable | Categories with a true effect | Correlation with the true effect |
| --- | ---: | ---: |
| competitors | 8 | 0.75 |
| population | 8 | 0.51 |
| schooling | 4 | 0.10 |
| cars per dwelling | 3 | -0.17 |

With areas shuffled at random (control) the correlations range from -0.17 to 0.04: that is the size of the noise.
<!-- /case:verdad -->

## New stores

A store that opens has no history. Its first order is computed from the census and competitors of its area (QGIS), or
from the average of similar stores:

<!-- case:tiendas_nuevas -->
First 28 days of 33 stores that opened between 2025-01-01 and 2026-08-10.

| Method | Error (WAPE) | Lost sales | Waste | Total | 95% interval of the total |
| --- | ---: | ---: | ---: | ---: | --- |
| Average of similar stores | 0.80 | $36,341 | $301,658 | $358,065 | $312,154 to $403,399 |
| LightGBM without area variables | 0.53 | $68,078 | $122,247 | $207,448 | $187,710 to $229,756 |
| LightGBM with census and competitors of the area | 0.50 | $57,135 | $127,649 | $201,722 | $182,949 to $222,053 |

The area variables change the total by -$5,726 (95% interval: -$24,541 to $13,165), which includes zero: it cannot be claimed that they help.
<!-- /case:tiendas_nuevas -->

## The map

Influence zones of the stores over INEGI's AGEBs, colored by lost margin, waste and clustering of the forecast error
(LISA):

![Lost sales](docs/maps/faltantes.png)
![Waste](docs/maps/merma.png)
![Local clustering of the forecast error (LISA)](docs/maps/lisa.png)

<!-- case:mapa -->
- Moran's index of the forecast error by store area: 0.28 (p = 0.0002, 9,999 permutations). With shuffled areas: 0.02 (p = 0.31).
- Spearman correlation of the error with the generator's hidden spatial pattern: -0.52; 19 of the 20 stores in significant error clusters have that sign.
<!-- /case:mapa -->

## Where to open a store, 101

`make sites-points` (QGIS) puts a candidate in each of the 2,431 urban AGEBs and measures its distance to the nearest
store; `make sites` scores them and writes `results/sites.json` and `geo/sites_scores.csv`. `make sites-web` and
`make project` redraw the `sitios` map.

A store placed on a candidate keeps the AGEBs that are closer to it than to its current store (the same Voronoi rule as
the influence zones). Those AGEBs are its area, and a sales model fitted with the 89 stores that were already stable
values it with population, competitors, schooling and cars. Those residents already bought at a neighboring store, so
each neighbor is charged its sales for the share of its residents the new store keeps. A site is ordered by its own
units minus that charge. Sites within 400 m of a store, or outside the range of the store variables (where the model
would only extrapolate), are not scored.

The model uses saturation forms: population saturates and competitors take a share
(log sales = a + log(p / (p + p0)) - log(1 + k / k0) + schooling + cars), plus a 3 km kernel average of the residuals of
the neighboring stores. It ranks stores it did not see with Spearman 0.85 against the true demand (mean error 15%). A
log-linear fit of the same variables, tried first, gave 0.46, and a Huff capture model gave 0.13: neither was kept.

Because the data are invented, the recommendation is also compared with the generator's area effects applied to the same
set of AGEBs. The model's order over the 2,113 eligible sites matches them with Spearman 0.96; ordering only by own
sales, without counting the neighbors, matches them with 0.56. The recommended site ranks 18 of 2,113 according to the
generator, with 78% of the net units of the best. The peak is optimistic in size: the model gives 830 net units a day
to the recommended site, and the generator's effects give 505.

![Where to open a store, 101](docs/maps/sitios.png)

What this does not show: the generator has no cannibalization event, so the charge is an assumption (residents move to
the nearest store) that no data confirms, and its hidden spatial field is only estimated from the neighbors at a new
site. Seven of the ten sites on the list are in Gustavo A. Madero: that is where to look first, not a sales forecast.

## Limits

- The data are invented: the results say the method works when the effects are the ones the generator set, not that a
  real chain behaves the same way.
- The savings come from a sample of series and one replay period, not from the whole chain all year; they are given
  with their interval and are estimates.
- The census and competitors come from a single edition (Census 2020, DENUE) and do not change over the simulation.
- Only the area variables with a high correlation in the table "Against the truth" are recovered; for the others the
  models cannot tell the effect from noise, and for new stores the interval must be read before claiming an improvement.
- The tool's forecast (LightGBM trained on uncensored sales, or the night's champion in the chain, and AutoETS with a single-store CSV) only knows
  sales and the calendar; when history is missing or there are promotions, nothing else corrects it.
- The order is sent to a supplier outside the tool.

## Next steps

1. Try it with real sales and stock of a store, with permission, and measure it against that store's current rule.
2. Publish the page in a Firebase project and review access with a manager; today it is on GitHub Pages, without
   accounts.
3. Review the pilot: the chain advances one day each night, with 50 stores that order what is suggested and 50 that
   follow the manager's rule (`make live`, the Piloto view of the page, see
   [the technical reference](docs/reference.md#the-chain-lives)).

## How it was built

It was built with code agents (Claude Code, inside Infinitary), with human review of the data, the benchmark, the map
and the orders.

## For developers

```sh
make data            # generates the fictitious sales that the tests read
uv run pytest        # no network, after make data
make readme          # fills the numbers of both READMEs from results/
make ci              # lint, data and tests; the technical reference is in docs/reference.md
```

INEGI data: see its [terms of use](https://www.inegi.org.mx/inegi/terminos.html) and the
[technical reference](docs/reference.md). MIT license (`LICENSE`): it covers the code and the synthetic data, not the
INEGI data.
