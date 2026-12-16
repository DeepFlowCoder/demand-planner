# 4. Dónde vive la herramienta

**Decisión.** La herramienta del gerente es una página web (`web/`) que funciona sin cuentas, guardando los pedidos
en el navegador, y que con una configuración de compilación guarda los pedidos en Firebase (plan Spark, sin tarjeta
de pago). Las reglas de Firestore limitan a cada visitante a sus propios pedidos.

**Por qué.** El gerente necesita editar y guardar el pedido, algo que un tablero de solo lectura no hace. Firebase
Spark cuesta cero y no pide método de pago; Cloud Run se descartó porque exige facturación.

**Estado.** Las reglas y los recorridos de navegador se prueban contra los emuladores locales. Publicar en un
proyecto de Firebase real requiere crear el proyecto y activar el acceso anónimo, y todavía no se hizo.
