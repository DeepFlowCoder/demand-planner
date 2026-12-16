"""Local, read-only MCP server (stdio): suggest an order, explain one line, summarize the committed backtest.

It opens no network connection and writes nothing. CSV paths are resolved inside `root`, so an assistant can
only read the folder the person chose.
"""

from __future__ import annotations

import datetime as dt
import json
from pathlib import Path

from mcp.server.fastmcp import FastMCP

from demand_planner.ordering import InputError, suggest


def inside(root: Path, name: str) -> Path:
    path = (root / name).resolve()
    if not path.is_relative_to(root):
        raise InputError(f"{name}: está fuera de la carpeta permitida {root}")
    return path


def parse_date(text: str | None) -> dt.date | None:
    try:
        return dt.date.fromisoformat(text) if text else None
    except ValueError:
        raise InputError(f"fecha: {text!r} no es AAAA-MM-DD") from None


def backtest_summary(results: Path) -> dict:
    board = json.loads((results / "leaderboard.json").read_text())
    costs = {
        model: {"total_mxn": round(c["total_mxn"]), "ci95_mxn": [round(x) for x in c["total_ci95"]]}
        for model, c in board["costs"].items()
    }
    oracle = board["perfect_demand"]
    return {
        "datos": "ficticios (ventas inventadas sobre geografía real del INEGI)",
        "tiendas_en_la_comparacion": board["cohort_stores"],
        "dias_repetidos": board["replay_days"],
        "decision": board["decision"],
        "costo_total_mxn_por_modelo": costs,
        "oraculo_con_demanda_real_mxn": {
            "total_mxn": round(oracle["total_mxn"]),
            "ci95_mxn": [round(x) for x in oracle["total_ci95"]],
        },
    }


def build(root: Path, results: Path) -> FastMCP:
    server = FastMCP("demand-planner")

    @server.tool()
    def suggest_order(
        ventas_csv: str, inventario_csv: str, fecha: str | None = None, solo_con_pedido: bool = True
    ) -> dict:
        """Suggested order for a store from its sales and stock CSV files (paths relative to the allowed folder)."""
        result = suggest(inside(root, ventas_csv), inside(root, inventario_csv), parse_date(fecha))
        lines = result.lines if not solo_con_pedido else result.lines[result.lines["units"] > 0]
        return {
            "al_cierre_de": result.as_of.isoformat(),
            "dias_de_historia": result.history_days,
            "lineas": [
                {
                    "producto": r.product, "pedir_unidades": int(r.units), "pedir_cajas": int(r.cases),
                    "existencia": int(r.on_hand), "pronostico_p10": float(r.low), "pronostico_p50": float(r.median),
                    "pronostico_p90": float(r.high),
                }
                for r in lines.itertuples()
            ],
            "sin_pedido": result.omitted,
        }  # fmt: skip

    @server.tool()
    def explain_line(ventas_csv: str, inventario_csv: str, producto: str, fecha: str | None = None) -> str:
        """Why one product gets its suggested quantity: forecast range, service level, stock and caps."""
        result = suggest(inside(root, ventas_csv), inside(root, inventario_csv), parse_date(fecha))
        match = result.lines[result.lines["product"] == producto]
        if match.empty:
            return (
                f"No hay pedido calculado para {producto}: {result.omitted.get(producto, 'no está en inventario.csv')}"
            )
        return f"{producto}: pedir {int(match['units'].iloc[0])} piezas. {match['reason'].iloc[0]}"

    @server.tool(name="backtest_summary")
    def backtest_summary_tool() -> dict:
        """Costs in pesos of each forecasting model replaying the ordering policy, against the true-demand floor."""
        return backtest_summary(results)

    return server


def run(root: Path, results: Path) -> None:
    build(root, results).run("stdio")
