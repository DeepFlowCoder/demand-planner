# demand-planner

> Versión en inglés: [README.md](README.md)

**Ventas ficticias sobre geografía real del INEGI.** Las tiendas, ventas y pedidos de este repositorio son inventados;
los mapas, el censo y los competidores son datos públicos del INEGI. Es el caso de una cadena ficticia de tiendas de
conveniencia en la Ciudad de México y de la herramienta que le sugiere sus pedidos.

<!-- case:datos -->
- 100 tiendas ficticias sobre manzanas reales de 16 alcaldías de la Ciudad de México; 33 abrieron desde 2025.
- 81 productos de 8 categorías y 5 proveedores con días de entrega distintos.
- Ventas diarias por tienda y producto hasta 2026-11-30: 6,706,233 renglones.
<!-- /case:datos -->

## El problema del gerente

Cada mañana el gerente de una tienda decide cuánto pedir a cada proveedor de lo que se vende mañana y los días
siguientes. Hoy pide lo mismo que la semana pasada. Si pide de menos, el producto se acaba y se pierde la venta; si
pide de más, lo que no se vende caduca. Los proveedores entregan en días distintos, el pan y los lácteos duran pocos
días y el anaquel tiene un tamaño. El gerente no tiene tiempo de hacer cuentas por 81 productos, y no se fía de una
caja negra que no explica su cantidad.

## Preguntas de discovery

Antes de construir nada, las preguntas que se le hacen a una cadena real, y qué se hizo aquí con cada una:

1. ¿Qué cuesta más hoy, el faltante o la merma? Se mide los dos en pesos (ver más abajo).
2. ¿Cuándo entrega cada proveedor y con cuánta anticipación se pide? Cada proveedor tiene sus días; un pedido cubre
   hasta la entrega que sigue a la de mañana.
3. ¿Qué se hace hoy y con qué regla? El gerente repite la semana pasada; esa regla es el punto de comparación.
4. ¿Cómo sabremos si funciona? Contra el costo en pesos de esa regla, en una repetición día por día.
5. ¿Qué datos hay? Fecha, producto, ventas y existencia; con eso basta para la herramienta (ver «Úsela con su tienda»).
6. ¿Una tienda nueva sin historia qué pide? Ver «Tiendas nuevas».
7. ¿Quién decide el pedido? El gerente: la herramienta sugiere, explica y deja editar.

## Por qué hay faltantes y merma

Un pronóstico nunca es exacto, y los dos errores no cuestan igual: un faltante pierde el margen de la venta; la merma
pierde el costo del producto. Por eso la herramienta no pide «lo esperado», sino la cantidad que cubre un nivel de
servicio por producto, elegido por lo que más deja en las 13 semanas previas a la repetición
(`results/service_levels.json`; los niveles por categoría, pan 80%, lácteos, limpieza y cuidado personal 90%, el resto 95%, son la base contra la que se compara y el respaldo sin ese archivo), con un tope por lo que cabe
en el anaquel y por lo que se vende antes de caducar. Cada línea guarda sus números y el motivo, en palabras.

Las decisiones de diseño, incluida la de usar datos ficticios, están en [`docs/decisions/`](docs/decisions/README.md).

## Dónde vive la herramienta y QGIS

- **Línea de comandos y MCP** (local): ver la siguiente sección.
- **[Página del gerente](https://deepflowcoder.github.io/demand-planner/)** (`web/`): Pedido del día (abre en el último día en vivo), Tienda nueva, Piloto y Vista regional. Funciona sin cuentas, guardando los
  pedidos en el navegador, o con Firebase (plan Spark, sin pago). Todavía no está publicada en un proyecto de Firebase;
  ver [la decisión](docs/decisions/004-donde-vive.md) y [la referencia técnica](docs/reference.md).
- **QGIS 3.44 LTR**: el modelo [`geo/trade_areas.model3`](geo/trade_areas.model3) calcula la zona de influencia de cada
  tienda con su censo y sus competidores, y el proyecto [`geo/demand-planner.qgz`](geo/demand-planner.qgz) dibuja los
  mapas de abajo. CI ejecuta ambos en la imagen oficial de QGIS.

## Úsela con su tienda

Requiere Python 3.12 y [uv](https://docs.astral.sh/uv/). Los archivos se procesan en su computadora; el comando no
abre conexiones de red.

```sh
uv run demand-planner order examples/ventas.csv examples/inventario.csv
uv run demand-planner explain examples/ventas.csv examples/inventario.csv "Cola 600 ml"
```

| Archivo | Columnas |
| --- | --- |
| `ventas.csv` | `fecha` (AAAA-MM-DD), `producto`, `ventas`: una fila por día y producto; al menos 28 días |
| `inventario.csv` | `producto`, `existencia`; opcionales: `en_camino`, `caja`, `vida_util_dias`, `capacidad`, `nivel_servicio` (0.8, 0.9, 0.95 o 0.99), `dias_entrega` (`lun mie vie` o `0 2 4`) |

Los archivos de [`examples/`](examples) son una tienda ficticia (`python -m demand_planner.example` los regenera). Un
error nombra el archivo, la fila y la columna. `--salida pedido.csv` guarda el pedido completo con el motivo de cada
línea; `--fecha` pide al cierre de un día anterior.

**Servidor MCP** para Claude Desktop y Antigravity: `uv run demand-planner mcp --root carpeta`. Es de solo lectura, local
y limitado a esa carpeta, con tres herramientas (sugerir pedido, explicar una línea, resumen del backtest). La
configuración de cada aplicación está en [`docs/mcp/`](docs/mcp/README.md).

## Resultados y ahorro en pesos

Lo que cuesta cada regla de pedido, calculado desde `results/leaderboard.json`:

<!-- case:costos -->
Repetición día por día de 176 días en una muestra de 1,000 series (producto por tienda) de 94 tiendas. Pesos de la muestra, con intervalo de 95%.

| Regla de pedido | Ventas perdidas | Merma | Costo de inventario | Total | Intervalo 95% del total |
| --- | ---: | ---: | ---: | ---: | --- |
| El gerente pide lo de la semana pasada | $783,286 | $102,225 | $24,277 | $909,788 | $768,551 a $1,068,334 |
| Pronóstico de la herramienta (LightGBM antes de la decisión 008, cuantiles) | $494,614 | $87,303 | $38,897 | $620,815 | $501,070 a $755,848 |
| Referencia: demanda verdadera conocida | $436,644 | $25,320 | $23,761 | $485,725 | $376,241 a $611,593 |

**Ahorro:** $288,973 en la muestra y en estos 176 días, 32% del costo del gerente. Conocer la demanda verdadera ahorraría cerca de $424,063, el techo de lo que puede mejorar un pronóstico. Comparando las dos reglas tienda por tienda con los mismos remuestreos, el intervalo de 95% del ahorro es $258,626 a $322,144 y excluye el cero: la herramienta cuesta menos en 94 de 94 tiendas.
Las ventas perdidas pesan 86% del costo del gerente y la merma 11%.
<!-- /case:costos -->

### Qué queda aun con demanda perfecta

Lo que cambiaría quitar un límite del pedido, calculado desde `results/whatif.json`:

<!-- case:anaquel -->
Con demanda perfecta el pedido sigue perdiendo $436,644 de ventas, porque `suggest_order` no pide más de lo que cabe en el anaquel ni más de lo que se vende antes de caducar, y los proveedores entregan en días fijos. Se repitieron los mismos 176 días con tres cambios a esos límites, sin tocar los valores de la herramienta. Cada ahorro se compara con su propia base tienda por tienda, con los mismos remuestreos.

| Cambio | Ahorro en el total | Intervalo 95% | Tiendas que ahorran | Ventas perdidas que quita | Parte de las ventas perdidas con demanda perfecta | Veredicto |
| --- | ---: | --- | ---: | ---: | ---: | --- |
| **Con demanda perfecta** | | | | | | |
| Repartir el mismo espacio de cada tienda por margen y demanda | -$14,993 | -$58,745 a $31,917 | 33 de 94 | -$17,340 | -4.0% | no se distingue de no hacer nada |
| Un día de entrega más por proveedor que no entrega a diario | $284,124 | $221,048 a $354,795 | 94 de 94 | $282,259 | 64.6% | ayuda |
| Anaquel por 1.5 (referencia) | $337,004 | $258,639 a $424,516 | 89 de 94 | $339,854 | 77.8% | ayuda |
| **Con el pronóstico de la herramienta (LightGBM antes de la decisión 008)** | | | | | | |
| Repartir el mismo espacio de cada tienda por margen y demanda | -$26,203 | -$66,142 a $17,275 | 30 de 94 | -$30,332 | -6.9% | no se distingue de no hacer nada |
| Un día de entrega más por proveedor que no entrega a diario | $251,007 | $199,683 a $307,826 | 94 de 94 | $250,453 | 57.4% | ayuda |
| Anaquel por 1.5 (referencia) | $320,103 | $243,755 a $404,772 | 78 de 94 | $333,883 | 76.5% | ayuda |

No ayudan: repartir el mismo espacio de cada tienda por margen y demanda con demanda perfecta; repartir el mismo espacio de cada tienda por margen y demanda con el pronóstico de la herramienta (LightGBM antes de la decisión 008). Su mejor estimación es un costo mayor, no un ahorro.

El día que se agrega parte a la mitad el mayor hueco entre entregas de cada proveedor (ALM sábado, BOT domingo, REF sábado); se fijó con el calendario, antes de ver cuál conviene. El espacio se reparte con las ventas observadas de los 84 días previos por el margen unitario, en cajas completas, con al menos una caja por producto: 40,406 unidades en total contra 40,422. Los ahorros se miden en el total (ventas perdidas, merma e inventario) y, aparte, en ventas perdidas. No se probó quitar el límite por caducidad. Ninguno de los tres cambios es parte del producto: los valores de la herramienta no cambian.
<!-- /case:anaquel -->

### Pronósticos, con intervalos

<!-- case:modelos -->
Entre los 7 pronósticos calificados, el total va de $587,842 (timesfm-2.5) a $738,083 (seasonal-naive). Decisión del banco de pruebas: gana timesfm-2.5, con un intervalo pareado de 95% de la diferencia que excluye el cero frente a todos los demás.

El rango p10 a p90 que ve el gerente debería contener 80% de las ventas verdaderas; en 26 cortes semanales contiene 83%.
<!-- /case:modelos -->

El banco de pruebas decide con diferencias pareadas, tienda por tienda; ver
[la decisión](docs/decisions/006-comparaciones-pareadas.md). La herramienta usa LightGBM en la cadena, entrenado con las ventas en las que los días con faltante se sustituyen por una
estimación de la demanda que el anaquel cortó ([decisión 008](docs/decisions/008-demanda-censurada.md); la tabla «Lo que cuesta cada regla de pedido» y la del anaquel califican
el LightGBM sin corregir de la decisión 006) (corrida
nocturna, repetición de la página del gerente y niveles de servicio; el último día en vivo usa el campeón de la
noche, que muestra la vista Piloto) y AutoETS con los CSV de una sola tienda, porque son los más
baratos que ganan con claridad al mismo día de la semana pasada, corren sin llaves en un CPU y caben en la corrida
nocturna y en la página. El detalle de cada modelo está en [`docs/reference.md`](docs/reference.md).

### Contra la verdad

Como los datos son inventados, el generador guarda los efectos verdaderos de la zona sobre la demanda. Se comparan con
lo que los modelos aprendieron, con cada tienda fuera del ajuste que la califica:

<!-- case:verdad -->
| Variable de la zona | Categorías con efecto verdadero | Correlación con el efecto verdadero |
| --- | ---: | ---: |
| competidores | 8 | 0.75 |
| población | 8 | 0.51 |
| escolaridad | 4 | 0.10 |
| autos por vivienda | 3 | -0.17 |

Con las zonas revueltas al azar (control) las correlaciones van de -0.17 a 0.04: ese es el tamaño del ruido.
<!-- /case:verdad -->

## Tiendas nuevas

Una tienda que abre no tiene historia. Su primer pedido se calcula con el censo y los competidores de su zona
(QGIS), o con el promedio de tiendas parecidas:

<!-- case:tiendas_nuevas -->
Primeros 28 días de 33 tiendas que abrieron entre 2025-01-01 y 2026-08-10.

| Método | Error (WAPE) | Ventas perdidas | Merma | Total | Intervalo 95% del total |
| --- | ---: | ---: | ---: | ---: | --- |
| Promedio de tiendas parecidas | 0.80 | $36,341 | $301,658 | $358,065 | $312,154 a $403,399 |
| LightGBM sin variables de la zona | 0.53 | $68,078 | $122,247 | $207,448 | $187,710 a $229,756 |
| LightGBM con censo y competidores de la zona | 0.50 | $57,135 | $127,649 | $201,722 | $182,949 a $222,053 |

Las variables de la zona cambian el total en -$5,726 (intervalo 95%: -$24,541 a $13,165), que incluye el cero: no se puede afirmar que ayuden.
<!-- /case:tiendas_nuevas -->

## El mapa

Zonas de influencia de las tiendas sobre las AGEB del INEGI, coloreadas por margen perdido, merma y agrupamiento del
error de pronóstico (LISA):

![Ventas perdidas](docs/maps/faltantes.png)
![Merma](docs/maps/merma.png)
![Agrupamiento local del error de pronóstico (LISA)](docs/maps/lisa.png)

<!-- case:mapa -->
- Índice de Moran del error de pronóstico por zona de tienda: 0.28 (p = 0.0002, 9,999 permutaciones). Con zonas revueltas: 0.02 (p = 0.31).
- Correlación de Spearman del error con el patrón espacial oculto del generador: -0.52; 19 de las 20 tiendas en clústeres significativos tienen ese signo.
<!-- /case:mapa -->

## Dónde abrir la tienda 101

`make sites-points` (QGIS) pone un candidato en cada una de las 2,431 AGEB urbanas y mide su distancia a la tienda más
cercana; `make sites` los califica y escribe `results/sites.json` y `geo/sites_scores.csv`. `make sites-web` y
`make project` redibujan el mapa `sitios`.

Una tienda en un candidato se queda con las AGEB que quedan más cerca de ella que de su tienda actual (la misma regla de
Voronoi de las zonas de influencia). Esas AGEB son su zona, y un modelo de ventas ajustado con las 89 tiendas que ya
estaban estables la valora con población, competidores, escolaridad y autos. Esos habitantes ya compraban en una tienda
vecina, así que a cada vecina se le cobra su venta por la fracción de sus habitantes que la nueva se queda. Un sitio se
ordena por sus unidades propias menos ese cobro. No se califican los sitios a menos de 400 m de una tienda ni los
que quedan fuera del rango de variables de las tiendas (el modelo solo extrapolaría).

El modelo usa formas con saturación: la población satura y los competidores se llevan una parte
(log ventas = a + log(p / (p + p0)) - log(1 + k / k0) + escolaridad + autos), más un promedio con núcleo de 3 km de los
residuos de las tiendas vecinas. Ordena tiendas que no vio con Spearman 0.85 contra la demanda verdadera (error medio
15%). Un ajuste log-lineal de las mismas variables, probado primero, dio 0.46, y un modelo de captura de Huff dio 0.13:
ninguno se conservó.

Como los datos son inventados, la recomendación también se compara con los efectos de zona del generador aplicados a la
misma toma de AGEB. El orden del modelo sobre los 2,113 sitios elegibles coincide con ellos con Spearman 0.96; ordenar
solo por ventas propias, sin contar a las vecinas, coincide con 0.56. El sitio recomendado queda en el lugar 18 de 2,113
según el generador, con 78% de las unidades netas del mejor. La cima es optimista en tamaño: el modelo da 830 unidades
netas al día al sitio recomendado y los efectos del generador, 505.

![Dónde abrir la tienda 101](docs/maps/sitios.png)

Lo que esto no muestra: el generador no tiene un evento de canibalización, así que el cobro es un supuesto (los
habitantes pasan a la tienda más cercana) que ningún dato confirma, y su campo espacial oculto solo se estima con las
vecinas en un sitio nuevo. Siete de los diez sitios de la lista están en Gustavo A. Madero: es dónde mirar primero, no
un pronóstico de ventas.

## Límites

- Los datos son inventados: los resultados dicen que el método funciona cuando los efectos son los que el generador
  puso, no que una cadena real se comporte igual.
- Los ahorros son de una muestra de series y de un periodo de repetición, no de toda la cadena todo el año; se dan
  con su intervalo y son estimaciones.
- El censo y los competidores son de una sola edición (Censo 2020, DENUE) y no cambian en el tiempo de la simulación.
- Solo las variables de la zona con correlación alta en la tabla «Contra la verdad» se recuperan; para las demás los
  modelos no distinguen el efecto del ruido, y en las tiendas nuevas se debe leer el intervalo antes de afirmar una mejora.
- El pronóstico de la herramienta (LightGBM entrenado con ventas sin censura o el campeón de la noche en la cadena, AutoETS con un CSV de una tienda)
  solo conoce las ventas y el calendario; cuando falta historia o hay promociones no hay nada más que lo corrija.
- El pedido se envía a un proveedor fuera de la herramienta.

## Siguientes pasos

1. Probarla con ventas y existencia reales de una tienda, con permiso, y medir contra su regla actual.
2. Publicar la página en un proyecto de Firebase y revisar el acceso con un gerente; hoy está en GitHub Pages sin cuentas.
3. Revisar el piloto: la cadena avanza un día cada noche con 50 tiendas que piden lo sugerido y 50 que siguen la regla del gerente (`make live`, vista Piloto de la página, ver [la referencia técnica](docs/reference.md#the-chain-lives)).

## Cómo se construyó

Se construyó con agentes de código (Claude Code, dentro de Infinitary), con revisión humana en los datos, el banco de
pruebas, el mapa y los pedidos.

## Para desarrollar

```sh
make data            # genera las ventas ficticias que leen las pruebas
uv run pytest        # sin red, después de make data
make readme          # rellena los números de este archivo desde results/
make ci              # lint, datos y pruebas; la referencia técnica está en docs/reference.md
```

Datos del INEGI: ver sus [términos de uso](https://www.inegi.org.mx/inegi/terminos.html) y la
[referencia técnica](docs/reference.md). Licencia MIT (`LICENSE`): cubre el código y los datos sintéticos, no los
datos del INEGI.
