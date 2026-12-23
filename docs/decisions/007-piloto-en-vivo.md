# 7. Un piloto con control y gemelo

**Decisión.** Desde el 2026-12-01 la cadena viva corre como un piloto. Cincuenta tiendas piden lo que sugiere la
herramienta (LightGBM, decisión 006) y cincuenta siguen la regla del gerente. Los brazos salen de una semilla fija
(`PILOT_SEED`), estratificados por alcaldía y por tamaño (volumen diario de las 13 semanas anteriores contra la
mediana), y cada estrato se reparte con diferencia de a lo más una tienda.

**Por qué un gemelo.** En una tienda real solo se observa un mundo. Aquí la demanda no depende del inventario, así que
la cadena corre dos veces con los mismos clientes: todas las tiendas con la regla del gerente y todas con la
herramienta. El piloto se lee del segundo mundo para sus 50 tiendas y el control del primero, que es lo que vería un
piloto real, y la diferencia entre mundos es el ahorro verdadero. La página los muestra juntos: la estimación de
diferencias en diferencias (cambio de las tiendas piloto frente al cambio de las de control desde las 13 semanas
anteriores, intervalo de 95% que remuestrea tiendas dentro de cada brazo) y la verdad gemela. Si no coinciden, el
estimador del piloto es el que falla, no la simulación.

**El campeón.** Cada noche se califica el pronóstico de ayer de cada pronosticador sin llave en pesos (pérdida de
cuantiles por margen unitario, sumada por tienda). El campeón cambia solo si otro gana con intervalo pareado de 95%
sobre las mismas tiendas y después de siete días calificados, porque los domingos terminan en faltante mucho más que
los demás días. El campeón decide la sugerencia que muestra la página; las tiendas piloto siguen pidiendo con LightGBM,
porque cambiar el tratamiento a la mitad del experimento ensucia la comparación.

**Qué se descartó.** Cambiar el pronóstico de las tiendas piloto con el campeón (rompe la comparación y AutoETS cuesta
unos 90 s por día en toda la cadena); asignar los brazos al azar sin estratos (con 100 tiendas deja zonas desbalanceadas);
guardar el estado del piloto aparte (la corrida repite todos los días desde la semilla, igual que antes).

**Alcance.** Son 100 tiendas ficticias y unas semanas. La estimación sube de precisión cada noche; lo que muestre hoy
no es un resultado sobre tiendas reales.
