"""Fills the numbers of README.md from the committed result files, so no figure in the case study is typed by hand.

`python -m demand_planner.casestudy` rewrites every block between `<!-- case:NAME -->` and `<!-- /case:NAME -->`;
`--check` exits 1 when the README differs from what the files say.
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
BLOCK = re.compile(r"(<!-- case:(\w+) -->\n)(.*?)(<!-- /case:\2 -->)", re.S)
MANAGER, TOOL = "manager-last-week", "lightgbm"


def mxn(value: float) -> str:
    return f"-${-value:,.0f}" if round(value) < 0 else f"${value:,.0f}"


def interval(pair: list[float]) -> str:
    return f"{mxn(pair[0])} a {mxn(pair[1])}"


def load(name: str) -> dict:
    return json.loads((ROOT / "results" / name).read_text())


def paired(board: dict, a: str, b: str) -> dict:
    """The stored paired difference of two contenders, as the saving of `a` over `b` (negative when `b` is cheaper)."""
    for pair in board["pairs"]:
        if (pair["cheaper"], pair["other"]) == (a, b):
            return pair
        if (pair["cheaper"], pair["other"]) == (b, a):
            low, high = pair["saving_ci95"]
            return {
                **pair,
                "saving_mxn": -pair["saving_mxn"],
                "saving_ci95": [-high, -low],
                "stores_cheaper": pair["stores"] - pair["stores_cheaper"],
            }
    raise KeyError(f"no paired difference of {a} and {b} in results/leaderboard.json")


def data() -> str:
    manifest = json.loads((ROOT / "data/MANIFEST.json").read_text())
    stores = pd.read_csv(ROOT / "data/generated/stores.csv")
    products = pd.read_csv(ROOT / "data/generated/products.csv")
    suppliers = pd.read_csv(ROOT / "data/generated/suppliers.csv")
    rows = manifest["files"]["generated/daily.parquet"]["rows"]
    opened = stores[stores["opened"] >= "2025-01-01"]
    return (
        f"- {len(stores)} tiendas ficticias sobre manzanas reales de {stores['alcaldia'].nunique()} alcaldías de la "
        f"Ciudad de México; {len(opened)} abrieron desde 2025.\n"
        f"- {len(products)} productos de {products['category'].nunique()} categorías y {len(suppliers)} proveedores "
        f"con días de entrega distintos.\n"
        f"- Ventas diarias por tienda y producto hasta {manifest['end']}: {rows:,} renglones.\n"
    )


def costs() -> str:
    board = load("leaderboard.json")
    c = board["costs"]
    oracle = board["perfect_demand"]
    manager, tool = c[MANAGER], c[TOOL]
    lines = [
        f"Repetición día por día de {board['replay_days']} días en una muestra de {board['cohort_series']:,} series "
        f"(producto por tienda) de {board['cohort_stores']} tiendas. Pesos de la muestra, con intervalo de 95%.",
        "",
        "| Regla de pedido | Ventas perdidas | Merma | Costo de inventario | Total | Intervalo 95% del total |",
        "| --- | ---: | ---: | ---: | ---: | --- |",
    ]
    names = {
        MANAGER: "El gerente pide lo de la semana pasada",
        TOOL: "Pronóstico de la herramienta (LightGBM, cuantiles)",
    }
    for key, label in (*names.items(), ("perfect", "Referencia: demanda verdadera conocida")):
        row = oracle if key == "perfect" else c[key]
        lines.append(
            f"| {label} | {mxn(row['lost_mxn'])} | {mxn(row['waste_mxn'])} | {mxn(row['holding_mxn'])} | "
            f"{mxn(row['total_mxn'])} | {interval(row['total_ci95'])} |"
        )
    pair = paired(board, TOOL, MANAGER)
    saved = manager["total_mxn"] - tool["total_mxn"]
    ceiling = manager["total_mxn"] - oracle["total_mxn"]
    low, high = pair["saving_ci95"]
    lines += [
        "",
        f"**Ahorro:** {mxn(saved)} en la muestra y en estos {board['replay_days']} días, {saved / manager['total_mxn']:.0%} "
        f"del costo del gerente. Conocer la demanda verdadera ahorraría cerca de {mxn(ceiling)}, el techo de lo que puede mejorar un pronóstico. "
        f"Comparando las dos reglas tienda por tienda con los mismos remuestreos, el intervalo de 95% del ahorro es "
        f"{interval(pair['saving_ci95'])} y "
        + (
            f"excluye el cero: la herramienta cuesta menos en {pair['stores_cheaper']} de {pair['stores']} tiendas."
            if low > 0
            else "incluye el cero: la diferencia es la mejor estimación, no una certeza."
        ),
        f"Las ventas perdidas pesan {manager['lost_mxn'] / manager['total_mxn']:.0%} del costo del gerente y la merma "
        f"{manager['waste_mxn'] / manager['total_mxn']:.0%}.",
    ]
    return "\n".join(lines) + "\n"


WEEKDAYS = ("lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo")
VERDICTS = {
    "helps": "ayuda",
    "hurts": "empeora",
    "not separable from no change": "no se distingue de no hacer nada",
}


def whatifs() -> str:
    board = load("whatif.json")
    remaining = board["remaining_lost_margin_mxn"]
    labels = {
        "reallocate-shelf": "Repartir el mismo espacio de cada tienda por margen y demanda",
        "extra-delivery-day": "Un día de entrega más por proveedor que no entrega a diario",
        "capacity-x1.5": "Anaquel por 1.5 (referencia)",
    }
    names = {"perfect-demand": "Con demanda perfecta", TOOL: "Con el pronóstico de la herramienta (LightGBM)"}
    lines = [
        f"Con demanda perfecta el pedido sigue perdiendo {mxn(remaining)} de ventas, porque `suggest_order` no pide "
        "más de lo que cabe en el anaquel ni más de lo que se vende antes de caducar, y los proveedores entregan en "
        "días fijos. Se repitieron los mismos "
        f"{board['replay_days']} días con tres cambios a esos límites, sin tocar los valores de la herramienta. "
        "Cada ahorro se compara con su propia base tienda por tienda, con los mismos remuestreos.",
        "",
        "| Cambio | Ahorro en el total | Intervalo 95% | Tiendas que ahorran | Ventas perdidas que quita | "
        "Parte de las ventas perdidas con demanda perfecta | Veredicto |",
        "| --- | ---: | --- | ---: | ---: | ---: | --- |",
    ]
    for key, title in names.items():
        lines.append(f"| **{title}** | | | | | | |")
        for scenario, label in labels.items():
            row = board["results"][key][scenario]
            lines.append(
                f"| {label} | {mxn(row['saving_mxn'])} | {interval(row['saving_ci95'])} | "
                f"{row['stores_cheaper']} de {row['stores']} | {mxn(row['lost_saving_mxn'])} | "
                f"{row['share_of_remaining_lost_margin']:.1%} | {VERDICTS[row['verdict']]} |"
            )
    added = ", ".join(f"{supplier} {WEEKDAYS[days[0]]}" for supplier, days in board["added_delivery_days"].items())
    capacity = board["capacity_units"]
    flat = [
        f"{labels[scenario].lower()} con {title.lower()[4:] if title.startswith('Con ') else title.lower()}"
        for key, title in names.items()
        for scenario in labels
        if board["results"][key][scenario]["verdict"] != "helps"
    ]
    lines += [
        "",
        "No ayudan: " + "; ".join(flat) + ". Su mejor estimación es un costo mayor, no un ahorro."
        if flat
        else "Los tres cambios ayudan.",
        "",
        f"El día que se agrega parte a la mitad el mayor hueco entre entregas de cada proveedor ({added}); se fijó "
        "con el calendario, antes de ver cuál conviene. El espacio se reparte con las ventas observadas de los "
        f"{board['allocation_history_days']} días previos por el margen unitario, en cajas completas, con al menos una caja por producto: {capacity['reallocate-shelf']:,} "
        f"unidades en total contra {capacity['baseline']:,}. Los ahorros se miden en el total (ventas perdidas, merma e inventario) y, "
        "aparte, en ventas perdidas. No se probó quitar el límite por caducidad. Ninguno de los tres cambios es parte del producto: los valores de la herramienta no cambian.",
    ]
    return "\n".join(lines) + "\n"


def decision(verdict: dict) -> str:
    if verdict["winner"] is not None:
        return f"gana {verdict['winner']}, con un intervalo pareado de 95% de la diferencia que excluye el cero frente a todos los demás"
    return "sin ganador, porque el intervalo pareado de 95% de la diferencia incluye el cero entre el más barato y al menos otro"


def models() -> str:
    board = load("leaderboard.json")
    scored = [m for m, c in board["costs"].items() if m not in (MANAGER,)]
    best = min(scored, key=lambda m: board["costs"][m]["total_mxn"])
    worst = max(scored, key=lambda m: board["costs"][m]["total_mxn"])
    cuts = pd.DataFrame(board["by_cut"])
    cover = cuts[cuts["model"] == TOOL]
    covered = (cover["coverage_p10_p90"] * cover["targets"]).sum() / cover["targets"].sum()
    return (
        f"Entre los {len(scored)} pronósticos calificados, el total va de {mxn(board['costs'][best]['total_mxn'])} "
        f"({best}) a {mxn(board['costs'][worst]['total_mxn'])} ({worst}). "
        f"Decisión del banco de pruebas: {decision(board['decision'])}.\n\n"
        f"El rango p10 a p90 que ve el gerente debería contener 80% de las ventas verdaderas; en "
        f"{board['weekly_cutoffs']} cortes semanales contiene {covered:.0%}.\n"
    )


def new_stores() -> str:
    result = load("new_stores.json")
    methods = result["methods"]
    labels = {
        "similar-stores": "Promedio de tiendas parecidas",
        "lightgbm-no-area": "LightGBM sin variables de la zona",
        "lightgbm-area": "LightGBM con censo y competidores de la zona",
    }
    lines = [
        f"Primeros {result['first_days']} días de {result['stores']} tiendas que abrieron entre "
        f"{result['opened_from']} y {result['opened_to']}.",
        "",
        "| Método | Error (WAPE) | Ventas perdidas | Merma | Total | Intervalo 95% del total |",
        "| --- | ---: | ---: | ---: | ---: | --- |",
    ]
    for key, label in labels.items():
        m = methods[key]
        lines.append(
            f"| {label} | {m['wape']['value']:.2f} | {mxn(m['lost_mxn']['value'])} | {mxn(m['waste_mxn']['value'])} | "
            f"{mxn(m['total_mxn']['value'])} | {interval(m['total_mxn']['ci95'])} |"
        )
    diff = result["differences"]["lightgbm-area minus lightgbm-no-area"]["total_mxn"]
    lo, hi = diff["ci95"]
    verdict = "incluye el cero" if lo <= 0 <= hi else "no incluye el cero"
    lines += [
        "",
        f"Las variables de la zona cambian el total en {mxn(diff['value'])} (intervalo 95%: {interval(diff['ci95'])}), "
        f"que {verdict}: no se puede afirmar que ayuden.",
    ]
    return "\n".join(lines) + "\n"


def truth() -> str:
    recovery = load("recovery.json")
    names = {
        "competidores": "competidores",
        "poblacion": "población",
        "escolaridad": "escolaridad",
        "autos": "autos por vivienda",
    }
    lines = [
        "| Variable de la zona | Categorías con efecto verdadero | Correlación con el efecto verdadero |",
        "| --- | ---: | ---: |",
    ]
    for key, label in names.items():
        v = recovery["variables"][key]
        lines.append(f"| {label} | {v['categories_with_true_effect']} | {v['mean_correlation']:.2f} |")
    shuffled = [v["mean_correlation"] for v in recovery["control_shuffled_areas"].values()]
    lines += [
        "",
        f"Con las zonas revueltas al azar (control) las correlaciones van de {min(shuffled):.2f} a {max(shuffled):.2f}: "
        "ese es el tamaño del ruido.",
    ]
    return "\n".join(lines) + "\n"


def map_numbers() -> str:
    spatial = load("spatial.json")
    m = spatial["moran"]["lightgbm-area"]
    control = spatial["moran_shuffled_control"]["lightgbm-area"]
    field = spatial["hidden_field"]["lightgbm-area"]
    return (
        f"- Índice de Moran del error de pronóstico por zona de tienda: {m['I']:.2f} (p = {m['p_value']:.4f}, "
        f"{spatial['permutations']:,} permutaciones). Con zonas revueltas: {control['I']:.2f} (p = {control['p_value']:.2f}).\n"
        f"- Correlación de Spearman del error con el patrón espacial oculto del generador: {field['spearman']:.2f}; "
        f"{field['of_those_with_the_opposite_sign_to_the_hidden_field']} de las "
        f"{field['stores_in_significant_error_clusters']} tiendas en clústeres significativos tienen ese signo.\n"
    )


BLOCKS = {
    "datos": data,
    "costos": costs,
    "anaquel": whatifs,
    "modelos": models,
    "tiendas_nuevas": new_stores,
    "verdad": truth,
    "mapa": map_numbers,
}


def render(text: str) -> str:
    def fill(match: re.Match) -> str:
        return f"{match[1]}{BLOCKS[match[2]]().strip()}\n{match[4]}"

    return BLOCK.sub(fill, text)


def main(argv: list[str]) -> int:
    readme = ROOT / "README.md"
    current = readme.read_text()
    updated = render(current)
    if "--check" in argv:
        if updated != current:
            print("README.md no coincide con results/: ejecute `make readme`.", file=sys.stderr)
            return 1
        return 0
    readme.write_text(updated)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
