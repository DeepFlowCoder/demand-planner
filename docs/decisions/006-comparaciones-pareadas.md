# 6. Decidir con diferencias pareadas

**Decisión.** Un pronóstico le gana a otro cuando el intervalo de 95% de la *diferencia* de sus costos excluye el
cero. El intervalo remuestrea tiendas completas con los mismos 2,000 remuestreos para todos
(`np.random.default_rng(20261204)`), de modo que cada par se compara sobre las mismas tiendas. Cada par guarda su
diferencia, su intervalo y en cuántas tiendas uno cuesta menos, en `results/leaderboard.json`. Esta decisión
reemplaza solo la regla de ganador de la [002](002-pesos-no-error.md), que sigue vigente en lo demás: los pesos
deciden, no el error.

**Por qué.** Los intervalos de 95% de cada total se traslapan porque las tiendas grandes suben o bajan el costo de
todos los pronósticos a la vez. Esa variación compartida no dice nada sobre cuál es mejor, pero hacía que la regla
anterior declarara empate. La diferencia tienda por tienda la cancela. Con los mismos datos, seasonal-naive ahorra
$171,705 frente al gerente (intervalo pareado $140,793 a $202,853; 81 de 94 tiendas), algo que los totales por
separado no podían afirmar. (Es el ahorro de seasonal-naive, la regla que usaba la herramienta entonces; con
LightGBM, la elección de abajo, el ahorro frente al gerente es $288,973.)

**Qué se agregó al banco.** Un pronóstico "seasonal-naive sin faltantes": en su ventana sustituye las ventas de los
días con faltante (la columna pública `stockout`) por la mediana de los demás días con el mismo día de la semana. Los
domingos terminan en faltante 21.8% de las veces contra 4.5% a 6.4% entre semana, y la venta de un día con faltante
muestra lo que había en el anaquel, no lo que se quería comprar. Ahorra $14,282 frente a seasonal-naive (intervalo
$7,963 a $21,218; 60 de 94 tiendas).

**Qué usa la herramienta.** Entre los pronósticos que ganan a seasonal-naive con intervalo pareado que excluye el
cero, corren sin llaves en un CPU y caben en la corrida nocturna y en la construcción de la página, se eligió el más
barato en pesos de cada lugar:

| Pronóstico | Ahorro frente a seasonal-naive | Intervalo pareado | Tiendas | Cabe |
| --- | ---: | --- | ---: | --- |
| timesfm-2.5, chronos-2 | $150,241 y $145,285 | $119,894 a $184,281 y $116,367 a $178,649 | 90 y 91 | No: descargan un modelo de cientos de MB y necesitan PyTorch |
| autoets | $144,889 | $115,640 a $178,505 | 92 | Una tienda sola, sí; toda la cadena, no: 87 s por día en 4 procesadores, unas 2.2 h para los 91 días de la página |
| lightgbm | $117,268 | $91,943 a $144,576 | 86 | Sí: un ajuste de unos 55 s por semana y menos de 1 s por día |

- La cadena (corrida nocturna `live.py`, página del gerente y niveles de servicio) usa **LightGBM**, ajustado cada
  semana con un año de historia de todas las tiendas.
- El comando `demand-planner order` y el MCP leen los CSV de una sola tienda, sin panel para entrenar un modelo
  global; usan **AutoETS** serie por serie, que en el banco usa una ventana de 84 días.
- AutoETS le gana a LightGBM por $27,621 (intervalo $18,462 a $38,027; 76 de 94 tiendas), así que la elección de la
  cadena cuesta eso a cambio de caber.
- Foundation models quedan en el banco como referencia. TimesFM 2.5 le gana a AutoETS por unos $5,000 (intervalo
  pareado $1,780 a $8,978), pero no cabe; Chronos-2 queda a $396 de AutoETS, con un intervalo que incluye el cero.

**Qué no se reejecutó.** La fila de BigQuery ARIMA_PLUS viene de la corrida anterior y está marcada como no
reejecutada: necesita el inicio de sesión de Google de la persona dueña del proyecto.

**Alcance.** Es una muestra de 1,000 series de 94 tiendas ficticias en 176 días. Que un pronóstico gane aquí no dice
que gane con tiendas reales.
