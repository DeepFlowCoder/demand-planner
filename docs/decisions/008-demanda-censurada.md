# 8. Entrenar con la demanda, no con lo que cortó el anaquel

**Decisión.** El LightGBM de la cadena (corrida nocturna, piloto, página del gerente y niveles de servicio) se entrena
y lee sus rezagos de ventas en las que cada día con faltante (la columna pública `stockout`) se sustituye por una
estimación de la demanda: la esperanza de la demanda dado que superó lo vendido, con la demanda de cada día de la
semana Poisson con la media ajustada por esperanza-maximización a 9 semanas centradas, donde cada día con faltante es
una venta censurada (`bench/censoring.py`, estimador `poisson`; contendiente `lightgbm-poisson`). Esta decisión ajusta
la [007](007-piloto-en-vivo.md): las tiendas piloto siguen pidiendo con el mismo pronosticador todos los días, pero
ese pronosticador es este, y la corrida nocturna repite desde el 2026-12-01 con él, así que el tratamiento es igual
todos los días. Los números ya publicados del piloto cambian (abajo). La decisión [006](006-comparaciones-pareadas.md)
sigue vigente en lo demás: el pronóstico de las órdenes de una sola tienda (comando y MCP) sigue siendo AutoETS.

**Por qué.** Una tienda que pide con un pronóstico bajo se queda sin producto, vende menos, y el pronóstico entrenado
con esas ventas baja más: una espiral. En el mundo de la herramienta, con la gemela del 1 de junio al 24 de diciembre
(207 días, 100 tiendas, las mismas que `results/live.json` reproduce al centavo), el faltante de pan sube de 24.6%
el primer mes a 40.9% el último con el LightGBM sin corregir.

**Cómo se decidió.** Con la regla de la 006: gana quien tiene intervalo pareado de 95% de la diferencia (tiendas
completas, remuestreos de siempre) que excluye el cero. Dos mundos dieron respuestas distintas, y la decisión sigue al
segundo porque es el que crea la herramienta:

| Comparación | Ahorro del primero frente al segundo | Intervalo pareado | Tiendas donde el primero es más barato |
| --- | ---: | --- | ---: |
| *Banco* (1,000 series, 94 tiendas, 26 cortes, historia con la regla del gerente, faltante de 5 a 7%) | | | |
| lightgbm-uncensored (mediana) frente a lightgbm | -$2,298 | -$5,541 a $869 (no separa) | 51 de 94 |
| lightgbm-poisson frente a lightgbm | -$6,297 | -$9,603 a -$2,855 (cuesta más) | 37 de 94 |
| lightgbm-km frente a lightgbm | -$7,554 | -$11,079 a -$4,458 (cuesta más) | 46 de 94 |
| lightgbm-poisson frente a la mediana | -$4,000 | -$7,661 a -$587 (cuesta más) | 32 de 94 |
| lightgbm-poisson frente a km | $1,257 | -$1,287 a $4,070 (no separa) | 33 de 94 |
| *Gemela* (por tienda y día, 207 días, faltante de pan de 25% a 41% con lightgbm) | | | |
| lightgbm-uncensored (mediana) frente a lightgbm | $12.27 | $10.27 a $14.24 | 98 de 100 |
| lightgbm-km frente a lightgbm | $14.96 | $11.82 a $18.21 | 83 de 100 |
| lightgbm-poisson frente a lightgbm | $18.65 | $15.13 a $22.22 | 92 de 100 |
| lightgbm-poisson frente a la mediana | $6.38 | $4.32 a $8.57 | 66 de 100 |
| lightgbm-poisson frente a km | $3.68 | $2.82 a $4.60 | 86 de 100 |

En el banco, cuyo faltante es raro, ninguna versión sin faltantes le gana al LightGBM y Poisson y Kaplan-Meier
cuestan algo más (1.0% y 1.2% del total); entre las tres, la mediana le gana a Poisson y a Kaplan-Meier por
intervalo pareado y Poisson no se separa de Kaplan-Meier. En la gemela, donde el faltante es frecuente, las tres le ganan y Poisson
gana a las otras dos. El faltante de pan del último mes baja de 40.9% (sin corregir) a 33.8% (mediana), 32.5% (km) y
27.7% (Poisson). La mediana de los días sin faltante se sesga a la baja cuando el faltante es frecuente, porque los
días sin faltante son los de menor demanda; Kaplan-Meier no puede leer demanda por encima de la mayor venta de su
ventana; Poisson sí, a cambio de suponer que la demanda del día se parece a una Poisson. Un día con faltante significa
demanda mayor que lo vendido, y los estimadores de Poisson y Kaplan-Meier condicionan en eso. La comparación de la
gemela se corrió con una réplica de laboratorio que no está en el repositorio; el repositorio guarda el banco
(`results/uncensored.json`) y la prueba de punta a punta de abajo.

**Qué se vio.** Un primer ensayo, previo a esta decisión, dio un ahorro de $16.77 (de $13.96 a $19.50) con otra
versión de la mediana (con un respaldo a la mediana de toda la serie cuando una ventana no tiene días sin faltante); el
de Poisson, $18.65, cae dentro de ese intervalo. Los niveles de servicio se volvieron a elegir con `make service`:
61 de 81 productos quedan con un nivel distinto al de su categoría (10 cambiaron frente a los niveles
anteriores), y el costo del tramo de prueba con los niveles propios es $2,418,032 contra $2,512,472
con los de categoría. Repetido el piloto desde el 2026-12-01 con este pronóstico, la verdad gemela de las 50 tiendas
piloto pasa de $144.0 a $145.8 por tienda y día en los 25 días del 1 al 25 de diciembre (en un mes la espiral apenas
empieza). La prueba de punta a punta (`tests/test_twin_stockouts.py`) corre 26 semanas de pan en una réplica y falla si
el faltante sube semana tras semana; con Poisson sube 0.11 puntos por semana y llega a 24.7% en el último mes, y con el
LightGBM sin corregir sube 0.20 puntos por semana.

**Qué se descartó.** Reemplazar cada día con faltante por el máximo de venta y la mediana de 9 semanas, porque la
mediana se sesga justo cuando el faltante es frecuente; un nivel de servicio propio del domingo (el ensayo previo: no ahorra);
dejar el pronóstico corregido solo como contendiente (el tratamiento del piloto cambiaría a la mitad); el estimador
de Kaplan-Meier (gana a la mediana pero pierde contra Poisson).

**Alcance.** Son 100 tiendas ficticias. Poisson supone una demanda que en la vida real tiene más dispersión, y el
banco muestra que cuesta algo (1%) donde casi no hay faltante; el ahorro depende de que la herramienta cree faltantes
frecuentes, y se reevalúa con el piloto. Bebidas y abarrotes no cambian con ningún pronóstico: los limitan el anaquel y
las entregas.
