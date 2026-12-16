# 2. Qué decide el banco de pruebas: pesos, no error

**Decisión.** Un pronóstico gana por el costo en pesos de la regla de pedido, repetida día por día: margen de ventas
perdidas, merma a costo e inventario. El error del pronóstico se reporta, pero no decide.

**Por qué.** Un gerente no pierde por un error de pronóstico sino por un faltante o por producto que caduca. Un
pronóstico con menos error puede costar más si se equivoca del lado caro. Los intervalos de 95% remuestrean tiendas
completas; un ganador necesita un intervalo estrictamente debajo del de todos los demás.

**Resultado.** Con los datos actuales no hay ganador: los intervalos se traslapan. Por eso la herramienta usa el
pronóstico más simple y barato (mismo día de la semana pasada con intervalos calibrados): corre para todas las
tiendas en segundos, sin llaves ni descargas, y otro pronóstico puede reemplazarlo sin tocar el resto.
