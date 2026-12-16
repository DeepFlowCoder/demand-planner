# 5. Local por omisión: CSV propio y MCP de solo lectura

**Decisión.** `demand-planner order ventas.csv inventario.csv` sugiere pedidos con los archivos de cualquier tienda y
los procesa en esa computadora. El servidor MCP es local, por stdio, de solo lectura y limitado a una carpeta.

**Por qué.** Las ventas de una tienda son información del negocio. Probar la herramienta no debe exigir mandarlas a
un servicio. Un servidor de solo lectura limitado a una carpeta no puede cambiar nada ni leer más de lo que la
persona eligió, aunque el asistente se equivoque. Las pruebas comprueban que el comando no abre conexiones de red.

**Descartado.** Un servidor MCP remoto (obliga a subir las ventas) y herramientas que escriben pedidos (el pedido lo
confirma el gerente en la web).
