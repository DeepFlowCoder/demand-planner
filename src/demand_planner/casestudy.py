"""Fills the numbers of README.md and README.es.md from the committed result files, so no figure in the case study is typed by hand.

Both files are the same case study in English and Spanish. `python -m demand_planner.casestudy` rewrites every block
between `<!-- case:NAME -->` and `<!-- /case:NAME -->` in each file, from the same results and the same code, and
`--check` exits 1 when either file differs from what the files say.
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
FILES = {"en": "README.md", "es": "README.es.md"}


def mxn(value: float) -> str:
    return f"-${-value:,.0f}" if round(value) < 0 else f"${value:,.0f}"


def interval(pair: list[float], lang: str) -> str:
    return f"{mxn(pair[0])} {'a' if lang == 'es' else 'to'} {mxn(pair[1])}"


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


def data(lang: str) -> str:
    manifest = json.loads((ROOT / "data/MANIFEST.json").read_text())
    stores = pd.read_csv(ROOT / "data/generated/stores.csv")
    products = pd.read_csv(ROOT / "data/generated/products.csv")
    suppliers = pd.read_csv(ROOT / "data/generated/suppliers.csv")
    rows = manifest["files"]["generated/daily.parquet"]["rows"]
    opened = stores[stores["opened"] >= "2025-01-01"]
    boroughs, categories = stores["alcaldia"].nunique(), products["category"].nunique()
    if lang == "en":
        return (
            f"- {len(stores)} fictitious stores on real blocks in {boroughs} boroughs of Mexico City; {len(opened)} "
            f"opened since 2025.\n"
            f"- {len(products)} products in {categories} categories and {len(suppliers)} suppliers with different "
            f"delivery days.\n"
            f"- Daily sales per store and product through {manifest['end']}: {rows:,} rows.\n"
        )
    return (
        f"- {len(stores)} tiendas ficticias sobre manzanas reales de {boroughs} alcaldías de la "
        f"Ciudad de México; {len(opened)} abrieron desde 2025.\n"
        f"- {len(products)} productos de {categories} categorías y {len(suppliers)} proveedores "
        f"con días de entrega distintos.\n"
        f"- Ventas diarias por tienda y producto hasta {manifest['end']}: {rows:,} renglones.\n"
    )


def costs(lang: str) -> str:
    board = load("leaderboard.json")
    c = board["costs"]
    oracle = board["perfect_demand"]
    manager, tool = c[MANAGER], c[TOOL]
    pair = paired(board, TOOL, MANAGER)
    saved = manager["total_mxn"] - tool["total_mxn"]
    ceiling = manager["total_mxn"] - oracle["total_mxn"]
    low, _ = pair["saving_ci95"]
    days, series, stores = board["replay_days"], board["cohort_series"], board["cohort_stores"]
    if lang == "en":
        names = {
            MANAGER: "The manager orders last week's amounts",
            TOOL: "Tool's forecast (LightGBM before decision 008, quantiles)",
        }
        lines = [
            f"Day-by-day replay of {days} days on a sample of {series:,} series (product by store) from {stores} "
            "stores. Mexican pesos of the sample, with a 95% interval.",
            "",
            "| Ordering rule | Lost sales | Waste | Inventory cost | Total | 95% interval of the total |",
            "| --- | ---: | ---: | ---: | ---: | --- |",
        ]
        reference = "Reference: true demand known"
        tail = (
            f"excludes zero: the tool costs less in {pair['stores_cheaper']} of {pair['stores']} stores."
            if low > 0
            else "includes zero: the difference is the best estimate, not a certainty."
        )
        summary = (
            f"**Saving:** {mxn(saved)} in the sample and over these {days} days, {saved / manager['total_mxn']:.0%} "
            f"of the manager's cost. Knowing the true demand would save about {mxn(ceiling)}, the ceiling of what a "
            f"forecast can improve. Comparing the two rules store by store with the same resamples, the 95% interval "
            f"of the saving is {interval(pair['saving_ci95'], lang)} and {tail}"
        )
        share = (
            f"Lost sales weigh {manager['lost_mxn'] / manager['total_mxn']:.0%} of the manager's cost and waste "
            f"{manager['waste_mxn'] / manager['total_mxn']:.0%}."
        )
    else:
        names = {
            MANAGER: "El gerente pide lo de la semana pasada",
            TOOL: "Pronóstico de la herramienta (LightGBM antes de la decisión 008, cuantiles)",
        }
        lines = [
            f"Repetición día por día de {days} días en una muestra de {series:,} series "
            f"(producto por tienda) de {stores} tiendas. Pesos de la muestra, con intervalo de 95%.",
            "",
            "| Regla de pedido | Ventas perdidas | Merma | Costo de inventario | Total | Intervalo 95% del total |",
            "| --- | ---: | ---: | ---: | ---: | --- |",
        ]
        reference = "Referencia: demanda verdadera conocida"
        tail = (
            f"excluye el cero: la herramienta cuesta menos en {pair['stores_cheaper']} de {pair['stores']} tiendas."
            if low > 0
            else "incluye el cero: la diferencia es la mejor estimación, no una certeza."
        )
        summary = (
            f"**Ahorro:** {mxn(saved)} en la muestra y en estos {days} días, {saved / manager['total_mxn']:.0%} "
            f"del costo del gerente. Conocer la demanda verdadera ahorraría cerca de {mxn(ceiling)}, el techo de lo que "
            f"puede mejorar un pronóstico. Comparando las dos reglas tienda por tienda con los mismos remuestreos, el "
            f"intervalo de 95% del ahorro es {interval(pair['saving_ci95'], lang)} y {tail}"
        )
        share = (
            f"Las ventas perdidas pesan {manager['lost_mxn'] / manager['total_mxn']:.0%} del costo del gerente y la merma "
            f"{manager['waste_mxn'] / manager['total_mxn']:.0%}."
        )
    for key, label in (*names.items(), ("perfect", reference)):
        row = oracle if key == "perfect" else c[key]
        lines.append(
            f"| {label} | {mxn(row['lost_mxn'])} | {mxn(row['waste_mxn'])} | {mxn(row['holding_mxn'])} | "
            f"{mxn(row['total_mxn'])} | {interval(row['total_ci95'], lang)} |"
        )
    lines += ["", summary, share]
    return "\n".join(lines) + "\n"


WEEKDAYS = {
    "es": ("lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo"),
    "en": ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"),
}
VERDICTS = {
    "es": {
        "helps": "ayuda",
        "hurts": "empeora",
        "not separable from no change": "no se distingue de no hacer nada",
    },
    "en": {
        "helps": "helps",
        "hurts": "hurts",
        "not separable from no change": "not separable from no change",
    },
}


def whatifs(lang: str) -> str:
    board = load("whatif.json")
    remaining = board["remaining_lost_margin_mxn"]
    if lang == "en":
        labels = {
            "reallocate-shelf": "Split each store's shelf space by margin and demand",
            "extra-delivery-day": "One extra delivery day for each supplier that does not deliver daily",
            "capacity-x1.5": "Shelf times 1.5 (reference)",
        }
        names = {
            "perfect-demand": "With perfect demand",
            TOOL: "With the tool's forecast (LightGBM before decision 008)",
        }
        short = {"perfect-demand": "perfect demand", TOOL: "the tool's forecast (LightGBM before decision 008)"}
    else:
        labels = {
            "reallocate-shelf": "Repartir el mismo espacio de cada tienda por margen y demanda",
            "extra-delivery-day": "Un día de entrega más por proveedor que no entrega a diario",
            "capacity-x1.5": "Anaquel por 1.5 (referencia)",
        }
        names = {
            "perfect-demand": "Con demanda perfecta",
            TOOL: "Con el pronóstico de la herramienta (LightGBM antes de la decisión 008)",
        }
        short = {
            "perfect-demand": "demanda perfecta",
            TOOL: "el pronóstico de la herramienta (LightGBM antes de la decisión 008)",
        }
    if lang == "en":
        intro = (
            f"With perfect demand the order still loses {mxn(remaining)} of sales, because `suggest_order` does not "
            "order more than fits on the shelf or more than sells before it expires, and suppliers deliver on fixed "
            f"days. The same {board['replay_days']} days were replayed with three changes to those limits, without "
            "touching the tool's values. Each saving is compared with its own baseline store by store, with the same "
            "resamples."
        )
        header = (
            "| Change | Saving in the total | 95% interval | Stores that save | Lost sales it removes | "
            "Share of lost sales with perfect demand | Verdict |"
        )
    else:
        intro = (
            f"Con demanda perfecta el pedido sigue perdiendo {mxn(remaining)} de ventas, porque `suggest_order` no pide "
            "más de lo que cabe en el anaquel ni más de lo que se vende antes de caducar, y los proveedores entregan en "
            f"días fijos. Se repitieron los mismos {board['replay_days']} días con tres cambios a esos límites, sin "
            "tocar los valores de la herramienta. Cada ahorro se compara con su propia base tienda por tienda, con los "
            "mismos remuestreos."
        )
        header = (
            "| Cambio | Ahorro en el total | Intervalo 95% | Tiendas que ahorran | Ventas perdidas que quita | "
            "Parte de las ventas perdidas con demanda perfecta | Veredicto |"
        )
    lines = [intro, "", header, "| --- | ---: | --- | ---: | ---: | ---: | --- |"]
    for key, title in names.items():
        lines.append(f"| **{title}** | | | | | | |")
        for scenario, label in labels.items():
            row = board["results"][key][scenario]
            of = "de" if lang == "es" else "of"
            lines.append(
                f"| {label} | {mxn(row['saving_mxn'])} | {interval(row['saving_ci95'], lang)} | "
                f"{row['stores_cheaper']} {of} {row['stores']} | {mxn(row['lost_saving_mxn'])} | "
                f"{row['share_of_remaining_lost_margin']:.1%} | {VERDICTS[lang][row['verdict']]} |"
            )
    days_of = WEEKDAYS[lang]
    added = ", ".join(f"{supplier} {days_of[days[0]]}" for supplier, days in board["added_delivery_days"].items())
    capacity = board["capacity_units"]
    flat = [
        f"{labels[scenario][0].lower() + labels[scenario][1:]} with {short[key]}"
        if lang == "en"
        else f"{labels[scenario].lower()} con {short[key]}"
        for key in names
        for scenario in labels
        if board["results"][key][scenario]["verdict"] != "helps"
    ]
    if lang == "en":
        verdict = (
            "They do not help: " + "; ".join(flat) + ". Their best estimate is a higher cost, not a saving."
            if flat
            else "All three changes help."
        )
        rest = (
            f"The extra day is added at the midpoint of each supplier's longest gap between deliveries ({added}); it was "
            "fixed with the calendar, before seeing which one works best. Space is shared by unit margin, using the "
            f"observed sales of the previous {board['allocation_history_days']} days, in full cases, with at least one "
            f"case per product: {capacity['reallocate-shelf']:,} units in total against {capacity['baseline']:,}. "
            "Savings are measured on the total (lost sales, waste and inventory) and, separately, on lost sales. "
            "Removing the shelf-life limit was not tested. None of the three changes is part of the product: the tool's "
            "values do not change."
        )
    else:
        verdict = (
            "No ayudan: " + "; ".join(flat) + ". Su mejor estimación es un costo mayor, no un ahorro."
            if flat
            else "Los tres cambios ayudan."
        )
        rest = (
            f"El día que se agrega parte a la mitad el mayor hueco entre entregas de cada proveedor ({added}); se fijó "
            "con el calendario, antes de ver cuál conviene. El espacio se reparte con las ventas observadas de los "
            f"{board['allocation_history_days']} días previos por el margen unitario, en cajas completas, con al menos una "
            f"caja por producto: {capacity['reallocate-shelf']:,} unidades en total contra {capacity['baseline']:,}. Los "
            "ahorros se miden en el total (ventas perdidas, merma e inventario) y, aparte, en ventas perdidas. No se "
            "probó quitar el límite por caducidad. Ninguno de los tres cambios es parte del producto: los valores de la "
            "herramienta no cambian."
        )
    lines += ["", verdict, "", rest]
    return "\n".join(lines) + "\n"


def decision(verdict: dict, lang: str) -> str:
    if lang == "en":
        if verdict["winner"] is not None:
            return (
                f"{verdict['winner']} wins, with a paired 95% interval of the difference that excludes zero against "
                "all the others"
            )
        return (
            "no winner, because the paired 95% interval of the difference includes zero between the cheapest and at "
            "least one other"
        )
    if verdict["winner"] is not None:
        return f"gana {verdict['winner']}, con un intervalo pareado de 95% de la diferencia que excluye el cero frente a todos los demás"
    return "sin ganador, porque el intervalo pareado de 95% de la diferencia incluye el cero entre el más barato y al menos otro"


def models(lang: str) -> str:
    board = load("leaderboard.json")
    scored = [m for m, c in board["costs"].items() if m not in (MANAGER,)]
    best = min(scored, key=lambda m: board["costs"][m]["total_mxn"])
    worst = max(scored, key=lambda m: board["costs"][m]["total_mxn"])
    cuts = pd.DataFrame(board["by_cut"])
    cover = cuts[cuts["model"] == TOOL]
    covered = (cover["coverage_p10_p90"] * cover["targets"]).sum() / cover["targets"].sum()
    if lang == "en":
        return (
            f"Among the {len(scored)} forecasts scored, the total ranges from {mxn(board['costs'][best]['total_mxn'])} "
            f"({best}) to {mxn(board['costs'][worst]['total_mxn'])} ({worst}). "
            f"Benchmark decision: {decision(board['decision'], lang)}.\n\n"
            "The p10-to-p90 range the manager sees should contain 80% of the true sales; across "
            f"{board['weekly_cutoffs']} weekly cutoffs it contains {covered:.0%}.\n"
        )
    return (
        f"Entre los {len(scored)} pronósticos calificados, el total va de {mxn(board['costs'][best]['total_mxn'])} "
        f"({best}) a {mxn(board['costs'][worst]['total_mxn'])} ({worst}). "
        f"Decisión del banco de pruebas: {decision(board['decision'], lang)}.\n\n"
        f"El rango p10 a p90 que ve el gerente debería contener 80% de las ventas verdaderas; en "
        f"{board['weekly_cutoffs']} cortes semanales contiene {covered:.0%}.\n"
    )


def new_stores(lang: str) -> str:
    result = load("new_stores.json")
    methods = result["methods"]
    if lang == "en":
        labels = {
            "similar-stores": "Average of similar stores",
            "lightgbm-no-area": "LightGBM without area variables",
            "lightgbm-area": "LightGBM with census and competitors of the area",
        }
        lines = [
            f"First {result['first_days']} days of {result['stores']} stores that opened between "
            f"{result['opened_from']} and {result['opened_to']}.",
            "",
            "| Method | Error (WAPE) | Lost sales | Waste | Total | 95% interval of the total |",
            "| --- | ---: | ---: | ---: | ---: | --- |",
        ]
    else:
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
            f"{mxn(m['total_mxn']['value'])} | {interval(m['total_mxn']['ci95'], lang)} |"
        )
    diff = result["differences"]["lightgbm-area minus lightgbm-no-area"]["total_mxn"]
    lo, hi = diff["ci95"]
    if lang == "en":
        verdict = "includes zero" if lo <= 0 <= hi else "excludes zero"
        conclusion = "it cannot be claimed that they help." if lo <= 0 <= hi else "the difference is not zero."
        lines += [
            "",
            f"The area variables change the total by {mxn(diff['value'])} (95% interval: "
            f"{interval(diff['ci95'], lang)}), which {verdict}: {conclusion}",
        ]
    else:
        verdict = "incluye el cero" if lo <= 0 <= hi else "no incluye el cero"
        conclusion = "no se puede afirmar que ayuden." if lo <= 0 <= hi else "la diferencia no es cero."
        lines += [
            "",
            f"Las variables de la zona cambian el total en {mxn(diff['value'])} (intervalo 95%: "
            f"{interval(diff['ci95'], lang)}), que {verdict}: {conclusion}",
        ]
    return "\n".join(lines) + "\n"


def truth(lang: str) -> str:
    recovery = load("recovery.json")
    if lang == "en":
        names = {
            "competidores": "competitors",
            "poblacion": "population",
            "escolaridad": "schooling",
            "autos": "cars per dwelling",
        }
        header = "| Area variable | Categories with a true effect | Correlation with the true effect |"
    else:
        names = {
            "competidores": "competidores",
            "poblacion": "población",
            "escolaridad": "escolaridad",
            "autos": "autos por vivienda",
        }
        header = "| Variable de la zona | Categorías con efecto verdadero | Correlación con el efecto verdadero |"
    lines = [header, "| --- | ---: | ---: |"]
    for key, label in names.items():
        v = recovery["variables"][key]
        lines.append(f"| {label} | {v['categories_with_true_effect']} | {v['mean_correlation']:.2f} |")
    shuffled = [v["mean_correlation"] for v in recovery["control_shuffled_areas"].values()]
    if lang == "en":
        tail = (
            f"With areas shuffled at random (control) the correlations range from {min(shuffled):.2f} to "
            f"{max(shuffled):.2f}: that is the size of the noise."
        )
    else:
        tail = (
            f"Con las zonas revueltas al azar (control) las correlaciones van de {min(shuffled):.2f} a {max(shuffled):.2f}: "
            "ese es el tamaño del ruido."
        )
    lines += ["", tail]
    return "\n".join(lines) + "\n"


def map_numbers(lang: str) -> str:
    spatial = load("spatial.json")
    m = spatial["moran"]["lightgbm-area"]
    control = spatial["moran_shuffled_control"]["lightgbm-area"]
    field = spatial["hidden_field"]["lightgbm-area"]
    if lang == "en":
        return (
            f"- Moran's index of the forecast error by store area: {m['I']:.2f} (p = {m['p_value']:.4f}, "
            f"{spatial['permutations']:,} permutations). With shuffled areas: {control['I']:.2f} (p = {control['p_value']:.2f}).\n"
            f"- Spearman correlation of the error with the generator's hidden spatial pattern: {field['spearman']:.2f}; "
            f"{field['of_those_with_the_opposite_sign_to_the_hidden_field']} of the "
            f"{field['stores_in_significant_error_clusters']} stores in significant error clusters have that sign.\n"
        )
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


def render(text: str, lang: str) -> str:
    names = [match[2] for match in BLOCK.finditer(text)]
    if sorted(names) != sorted(BLOCKS):
        raise ValueError(f"{FILES[lang]} needs one block per figure: {', '.join(sorted(BLOCKS))}")

    def fill(match: re.Match) -> str:
        return f"{match[1]}{BLOCKS[match[2]](lang).strip()}\n{match[4]}"

    return BLOCK.sub(fill, text)


def main(argv: list[str]) -> int:
    stale = []
    for lang, name in FILES.items():
        path = ROOT / name
        current = path.read_text()
        updated = render(current, lang)
        if "--check" in argv:
            if updated != current:
                stale.append(name)
        else:
            path.write_text(updated)
    if stale:
        print(f"{' y '.join(stale)} no coinciden con results/: ejecute `make readme`.", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
