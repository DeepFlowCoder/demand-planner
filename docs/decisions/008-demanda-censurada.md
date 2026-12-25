# 8. Entrenar con la demanda, no con lo que cortó el anaquel

**Decisión.** El LightGBM de la cadena (corrida nocturna, piloto, página del gerente y niveles de servicio) se entrena
y lee sus rezagos de ventas en las que cada día con faltante (la columna pública `stockout`) se sustituye por una
estimación de la demanda: la esperanza de la demanda dado que llegó a lo vendido, con la demanda de cada día de la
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

| Comparación | Ahorro del segundo frente al primero | Intervalo pareado | Tiendas |
| --- | ---: | --- | ---: |
| *Banco* (1,000 series, 94 tiendas, 26 cortes, historia con la regla del gerente, faltante de 5 a 7%) | | | |
| lightgbm frente a lightgbm-uncensored (mediana) | $2,298 | -$869 a $5,541 (no separa) | 43 de 94 |
| lightgbm frente a lightgbm-poisson | -$4,527 | $1,991 a $7,346 a favor de lightgbm | 50 de 94 |
| lightgbm frente a lightgbm-km | -$5,057 | $1,818 a $8,460 a favor de lightgbm | 44 de 94 |
| *Gemela* (por tienda y día, 207 días, faltante de pan de 25% a 41% con lightgbm) | | | |
| lightgbm-uncensored (mediana) frente a lightgbm | $12.27 | $10.27 a $14.24 | 98 de 100 |
| lightgbm-km frente a lightgbm | $16.64 | $14.05 a $19.34 | 99 de 100 |
| lightgbm-poisson frente a lightgbm | $18.46 | $15.52 a $21.48 | 100 de 100 |
| lightgbm-poisson frente a la mediana | $6.19 | $4.66 a $7.92 | 90 de 100 |
| lightgbm-poisson frente a km | $1.82 | $0.99 a $2.76 | 60 de 100 |

En el banco, cuyo faltante es raro, ninguna versión sin faltantes le gana al LightGBM y Poisson y Kaplan-Meier
cuestan un poco más (0.7% a 0.8% del total). En la gemela, donde el faltante es frecuente, las tres le ganan y Poisson
gana a las otras dos. El faltante de pan del último mes baja de 40.9% (sin corregir) a 33.8% (mediana), 29.8% (km) y
26.4% (Poisson). La mediana de los días sin faltante se sesga a la baja cuando el faltante es frecuente, porque los
días sin faltante son los de menor demanda; Kaplan-Meier no puede leer demanda por encima de la mayor venta de su
ventana; Poisson sí, a cambio de suponer que la demanda del día se parece a una Poisson.

**Qué se vio.** El ahorro del primer ensayo de DEP-25 ($16.77, de $13.96 a $19.50) usó otra versión de la mediana
(con un respaldo a la mediana de toda la serie cuando una ventana no tiene días sin faltante); la de Poisson, $18.46,
cae dentro de ese intervalo. Los niveles de servicio se volvieron a elegir con `make service`: 63 de 81 productos
cambiaron, y el costo del tramo de prueba con los niveles propios es $2,413,231 contra $2,502,743 con los de categoría.
Repetido el piloto desde el 2026-12-01 con este pronóstico, la verdad gemela de las 50 tiendas piloto pasa de $139.7 a
$141.1 por tienda y día en los 24 días que lleva (en un mes la espiral apenas empieza). La prueba de punta a punta
(`tests/test_twin_stockouts.py`) corre 26 semanas de pan en una réplica y falla si el faltante sube semana tras semana.

**Qué se descartó.** Reemplazar cada día con faltante por el máximo de venta y la mediana de 9 semanas, porque la
mediana se sesga justo cuando el faltante es frecuente; un nivel de servicio propio del domingo (DEP-25: no ahorra);
dejar el pronóstico corregido solo como contendiente (el tratamiento del piloto cambiaría a la mitad); el estimador
de Kaplan-Meier (gana a la mediana pero pierde contra Poisson).

**Alcance.** Son 100 tiendas ficticias. Poisson supone una demanda que en la vida real tiene más dispersión, y el
banco muestra que cuesta un poco donde casi no hay faltante; el ahorro depende de que la herramienta cree faltantes
frecuentes, y se reevalúa con el piloto. Bebidas y abarrotes no cambian con ningún pronóstico: los limitan el anaquel y
las entregas.
