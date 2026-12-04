"""Product catalog and supplier schedule of the fictitious chain."""

from __future__ import annotations

import numpy as np
import pandas as pd

CATEGORIES = [
    "refrescos", "agua", "botanas", "pan", "lacteos", "abarrotes", "limpieza", "cuidado_personal",
]  # fmt: skip

# Mon=0 ... Sun=6. Each supplier delivers on the morning of these days; orders go in the day before.
SUPPLIERS = pd.DataFrame(
    [
        ("PAN", "Panificadora Ficticia", (0, 1, 2, 3, 4, 5, 6)),
        ("LAC", "Lacteos Ficticios", (0, 1, 2, 3, 4, 5, 6)),
        ("REF", "Bebidas Ficticias", (0, 2, 4)),
        ("BOT", "Botanas Ficticias", (1, 3, 5)),
        ("ALM", "Almacen Central Ficticio", (0, 3)),
    ],
    columns=["supplier_id", "supplier_name", "delivery_days"],
)
LEAD_TIME_DAYS = 1

CATEGORY_SUPPLIER = {
    "refrescos": "REF", "agua": "REF", "botanas": "BOT", "pan": "PAN", "lacteos": "LAC",
    "abarrotes": "ALM", "limpieza": "ALM", "cuidado_personal": "ALM",
}  # fmt: skip

# Per category: units/day for an average store (min, max), pack size choices, shelf life in days,
# unit cost (min, max) in MXN and retail markup.
_PARAMS = {
    "refrescos": dict(rate=(5, 20), cases=(6, 12, 24), life=(180, 270), cost=(9, 24), markup=(1.25, 1.4)),
    "agua": dict(rate=(4, 12), cases=(6, 12, 12), life=(365, 540), cost=(5, 14), markup=(1.3, 1.5)),
    "botanas": dict(rate=(3, 10), cases=(12, 24, 36), life=(90, 150), cost=(8, 22), markup=(1.3, 1.45)),
    "pan": dict(rate=(6, 18), cases=(6, 10, 12), life=(2, 6), cost=(4, 28), markup=(1.3, 1.5)),
    "lacteos": dict(rate=(3, 12), cases=(6, 12, 12), life=(7, 21), cost=(10, 38), markup=(1.2, 1.35)),
    "abarrotes": dict(rate=(1.5, 6), cases=(6, 12, 24), life=(60, 700), cost=(8, 45), markup=(1.2, 1.4)),
    "limpieza": dict(rate=(0.6, 2.5), cases=(6, 12), life=(700, 1000), cost=(12, 60), markup=(1.25, 1.45)),
    "cuidado_personal": dict(rate=(0.5, 2.5), cases=(6, 12), life=(700, 1000), cost=(10, 70), markup=(1.3, 1.5)),
}  # fmt: skip

# Fixed chain reference per category (middle of its rate range) for opening stock and the first ordering estimate.
# Shelf capacity and these starts never use a product's drawn rate, so the public catalog does not reveal it.
REFERENCE_RATE = {cat: (p["rate"][0] + p["rate"][1]) / 2 for cat, p in _PARAMS.items()}

_NAMES = {
    "refrescos": ["Cola 600 ml", "Cola 2 L", "Cola light 600 ml", "Naranja 600 ml", "Lima-limon 600 ml",
                  "Manzana 600 ml", "Toronja 600 ml", "Cola lata 355 ml", "Naranja lata 355 ml",
                  "Energetica 473 ml", "Te helado limon 600 ml", "Cola 3 L", "Uva 600 ml"],
    "agua": ["Agua 600 ml", "Agua 1 L", "Agua 1.5 L", "Agua 5 L", "Agua mineral 600 ml", "Agua saborizada 600 ml"],
    "botanas": ["Papas sal 45 g", "Papas adobadas 45 g", "Papas grandes 170 g", "Churritos 40 g",
                "Cacahuate japones 90 g", "Cacahuate salado 100 g", "Palomitas 60 g", "Tostadas 120 g",
                "Chicharron 50 g", "Cacahuate enchilado 100 g", "Galletas saladas 180 g", "Barra de cereal", "Chocolate 40 g"],
    "pan": ["Bolillo", "Telera", "Concha", "Pan blanco grande", "Pan integral", "Donas azucaradas"],
    "lacteos": ["Leche entera 1 L", "Leche deslactosada 1 L", "Leche semidescremada 1 L", "Yogur bebible 220 g",
                "Yogur natural 1 kg", "Queso panela 400 g", "Queso oaxaca 400 g", "Crema 450 ml",
                "Mantequilla 90 g", "Huevo 12 piezas", "Leche saborizada 250 ml"],
    "abarrotes": ["Arroz 1 kg", "Frijol 900 g", "Aceite 900 ml", "Azucar 1 kg", "Sal 1 kg", "Atun lata",
                  "Sopa de pasta 200 g", "Cafe soluble 100 g", "Galletas marias", "Mayonesa 190 g",
                  "Salsa picante 145 ml", "Harina de maiz 1 kg", "Avena 400 g", "Chiles en lata", "Lentejas 500 g"],
    "limpieza": ["Detergente 1 kg", "Jabon de barra", "Cloro 1 L", "Limpiador multiusos 1 L", "Papel higienico 4 rollos",
                 "Servilletas", "Bolsas de basura", "Lavatrastes 500 ml", "Suavizante 850 ml"],
    "cuidado_personal": ["Shampoo 400 ml", "Jabon de tocador", "Pasta dental 100 ml", "Desodorante", "Toallas femeninas",
                         "Rastrillos 2 piezas", "Panales chico", "Papel higienico personal"],
}  # fmt: skip


def build_catalog(seed: int) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    rows = []
    for cat in CATEGORIES:
        p = _PARAMS[cat]
        for name in _NAMES[cat]:
            case = int(rng.choice(p["cases"]))
            life = int(rng.integers(p["life"][0], p["life"][1] + 1))
            rate = float(np.round(rng.uniform(*p["rate"]), 2))
            cost = float(np.round(rng.uniform(*p["cost"]), 2))
            price = float(np.ceil(cost * rng.uniform(*p["markup"]) * 2) / 2)
            if name.startswith(("Bolillo", "Telera", "Concha")):
                life = 2
            if name.startswith("Huevo"):
                life = 21
            rows.append(
                dict(
                    category=cat,
                    name=name,
                    supplier_id=CATEGORY_SUPPLIER[cat],
                    case_size=case,
                    shelf_life_days=life,
                    unit_cost=cost,
                    unit_price=price,
                    base_rate=rate,
                    shelf_capacity_units=int(max(2 * case, np.ceil(p["rate"][1] * 3 / case) * case)),
                )  # fmt: skip
            )
    df = pd.DataFrame(rows)
    df.insert(0, "product_id", [f"P{i:03d}" for i in range(1, len(df) + 1)])
    return df
