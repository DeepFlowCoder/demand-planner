# 1. Datos ficticios sobre geografía real

**Decisión.** Las tiendas, las ventas y los pedidos son inventados. La geografía, el censo y los competidores son
datos públicos del INEGI (Marco Geoestadístico 2020, Censo 2020 por AGEB y manzana, DENUE).

**Por qué.** No hay una cadena real con la cual trabajar, y los datos reales de una cadena no se pueden publicar.
Además, con datos inventados la respuesta correcta se conoce: el generador guarda la demanda verdadera y los
efectos verdaderos en `data/truth/`, así que cada modelo se califica contra la verdad y no solo contra otros
modelos. Una referencia con demanda conocida muestra cuánto del costo es error de pronóstico y cuánto no se puede
evitar.

**Límites que se aceptan.** Un resultado sobre datos ficticios dice que el método funciona cuando los efectos son
los que el generador puso; no dice que los clientes reales se comporten así. Los efectos que el generador no puso
no se pueden descubrir. Cada número del README lo dice: son datos ficticios.

**Descartado.** Datos públicos de otra cadena (sin geografía mexicana ni verdad conocida) y anonimizar datos reales
(no publicables).
