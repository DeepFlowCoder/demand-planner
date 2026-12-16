"""Writes examples/ventas.csv and examples/inventario.csv: one fictitious store, in the files `order` reads."""

from __future__ import annotations

import sys
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
STORE = "S001"
DAYS = 60


def main(out: Path = ROOT / "examples") -> None:
    daily = pd.read_parquet(ROOT / "data/generated/daily.parquet")
    products = pd.read_csv(ROOT / "data/generated/products.csv").set_index("product_id")
    store = daily[daily["store_id"] == STORE]
    last = store["date"].max()
    window = store[store["date"] > last - pd.Timedelta(days=DAYS)]
    out.mkdir(exist_ok=True)
    sales = pd.DataFrame(
        {
            "fecha": pd.to_datetime(window["date"]).dt.strftime("%Y-%m-%d"),
            "producto": window["product_id"].map(products["name"]),
            "ventas": window["units_sold"],
        }
    ).sort_values(["fecha", "producto"])
    sales.to_csv(out / "ventas.csv", index=False)
    final = window[window["date"] == last].set_index("product_id")
    stock = pd.DataFrame(
        {
            "producto": products["name"],
            "existencia": final["on_hand_eod"].reindex(products.index).fillna(0).astype(int),
            "caja": products["case_size"],
            "vida_util_dias": products["shelf_life_days"],
            "capacidad": products["shelf_capacity_units"],
        }
    )
    stock.to_csv(out / "inventario.csv", index=False)
    print(
        f"{out}: {len(sales)} filas de ventas hasta {pd.Timestamp(last).date()}, {len(stock)} productos",
        file=sys.stderr,
    )


if __name__ == "__main__":
    main()
