"""demand-planner: suggested orders from a store's own CSV files, run on this machine."""

from __future__ import annotations

import argparse
import datetime as dt
import sys
from pathlib import Path

import pandas as pd

from demand_planner.ordering import InputError, Suggestion, suggest

CSV_COLUMNS = {
    "product": "producto",
    "units": "pedir_unidades",
    "cases": "pedir_cajas",
    "case_size": "caja",
    "on_hand": "existencia",
    "in_transit": "en_camino",
    "low": "pronostico_p10",
    "median": "pronostico_p50",
    "high": "pronostico_p90",
    "service_level": "nivel_servicio",
    "horizon": "dias_protegidos",
    "binding": "tope",
    "reason": "motivo",
}


FORMULA_START = ("=", "+", "-", "@", "\t", "\r")


def neutralize(out: pd.DataFrame) -> pd.DataFrame:
    """A spreadsheet runs a text cell starting with = + - @ tab or return as a formula; an apostrophe makes it text."""
    return out.map(lambda v: f"'{v}" if isinstance(v, str) and v.startswith(FORMULA_START) else v)


def table(result: Suggestion, *, everything: bool) -> str:
    lines = result.lines if everything else result.lines[result.lines["units"] > 0]
    head = (
        f"Pedido sugerido al cierre del {result.weekday} {result.as_of} "
        f"({result.history_days} días de ventas; datos ficticios o propios, nada sale de esta computadora)"
    )
    if lines.empty:
        return f"{head}\n\nNo hay nada que pedir hoy."
    shown = pd.DataFrame(
        {
            "producto": lines["product"],
            "pedir": lines["units"],
            "cajas": lines["cases"],
            "existencia": lines["on_hand"],
            "rango p10-p90": [f"{a:.0f}-{b:.0f}" for a, b in zip(lines["low"], lines["high"], strict=True)],
        }
    )
    return f"{head}\n\n{shown.to_string(index=False)}\n\nUse `demand-planner explain` para ver el porqué de cada línea."


def omitted_note(result: Suggestion) -> str:
    return "".join(f"\nSin pedido: {product}: {why}" for product, why in result.omitted.items())


def order(args: argparse.Namespace) -> int:
    result = suggest(args.ventas, args.inventario, args.fecha)
    if args.salida:
        out = result.lines.rename(columns=CSV_COLUMNS)[list(CSV_COLUMNS.values())]
        neutralize(out).to_csv(args.salida, index=False)
    print(table(result, everything=args.todo) + omitted_note(result))
    if args.salida:
        print(f"Archivo: {args.salida}")
    return 0


def explain_cmd(args: argparse.Namespace) -> int:
    result = suggest(args.ventas, args.inventario, args.fecha)
    match = result.lines[result.lines["product"] == args.producto]
    if match.empty:
        why = result.omitted.get(args.producto, "no está en inventario.csv")
        print(f"No hay pedido calculado para {args.producto}: {why}", file=sys.stderr)
        return 2
    print(f"{args.producto}: pedir {int(match['units'].iloc[0])} piezas.\n{match['reason'].iloc[0]}")
    return 0


def serve(args: argparse.Namespace) -> int:
    try:
        from demand_planner.mcp_server import run
    except ModuleNotFoundError as error:
        print(f"Falta el SDK de MCP ({error.name}); use `uv run --group mcp demand-planner mcp`.", file=sys.stderr)
        return 2
    run(args.root.resolve(), args.resultados.resolve())
    return 0


def parser() -> argparse.ArgumentParser:
    root = argparse.ArgumentParser(prog="demand-planner", description=__doc__)
    commands = root.add_subparsers(dest="command", required=True)

    def files(command: argparse.ArgumentParser) -> None:
        command.add_argument("ventas", type=Path, help="CSV: fecha, producto, ventas (una fila por día y producto)")
        command.add_argument("inventario", type=Path, help="CSV: producto, existencia (y opcionales: ver README)")
        command.add_argument(
            "--fecha",
            type=dt.date.fromisoformat,
            help="pedir al cierre de este día (por omisión, el último con ventas)",
        )

    pedido = commands.add_parser("order", help="sugerir el pedido de hoy")
    files(pedido)
    pedido.add_argument(
        "--salida", type=Path, help="guardar el pedido completo, con el motivo de cada línea, en un CSV"
    )
    pedido.add_argument("--todo", action="store_true", help="mostrar también los productos sin pedido")
    pedido.set_defaults(run=order)

    porque = commands.add_parser("explain", help="explicar el pedido de un producto")
    files(porque)
    porque.add_argument("producto")
    porque.set_defaults(run=explain_cmd)

    servidor = commands.add_parser("mcp", help="servidor MCP local de solo lectura (stdio)")
    servidor.add_argument(
        "--root", type=Path, default=Path.cwd(), help="carpeta donde puede leer CSV (por omisión, la actual)"
    )
    servidor.add_argument("--resultados", type=Path, default=Path(__file__).resolve().parents[2] / "results")
    servidor.set_defaults(run=serve)
    return root


def main(argv: list[str] | None = None) -> int:
    args = parser().parse_args(argv)
    try:
        return args.run(args)
    except InputError as error:
        print(f"Error: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
