# Servidor MCP local

`demand-planner mcp` es un servidor [MCP](https://modelcontextprotocol.io) por stdio, hecho con el SDK oficial de
Python. Corre en esta computadora, no abre conexiones de red y no escribe nada. Tiene tres herramientas:

| Herramienta | Qué hace |
| --- | --- |
| `suggest_order` | Pedido sugerido a partir de un CSV de ventas y uno de inventario |
| `explain_line` | Por qué un producto recibe su cantidad: rango del pronóstico, nivel de servicio, existencia y topes |
| `backtest_summary` | Costo en pesos de cada pronóstico en la repetición día por día, contra la referencia de demanda verdadera |

Solo lee archivos dentro de `--root` (por omisión, la carpeta actual); una ruta que salga de esa carpeta se rechaza.
Los CSV tienen el formato del README principal. Para probarlo con la tienda de ejemplo, use `--root examples`.

## Claude Desktop

1. Abra Configuración, Desarrollador, Editar configuración, y copie el contenido de
   [`claude_desktop_config.json`](claude_desktop_config.json) dentro de `claude_desktop_config.json`.
2. Cambie las tres rutas `/RUTA/A/...`: `uv` (use `which uv`; las aplicaciones de escritorio no heredan su `PATH`),
   la carpeta de este repositorio y la carpeta con los CSV de la tienda.
3. Reinicie Claude Desktop. Pregunte: «¿Qué pido hoy con ventas.csv e inventario.csv?».

## Antigravity

1. En el panel del agente, abra Manage MCP Servers, View raw config, y copie el contenido de
   [`antigravity_mcp_config.json`](antigravity_mcp_config.json) en `mcp_config.json`.
2. Cambie las mismas tres rutas y actualice la lista de servidores.
