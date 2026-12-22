"""Suggested order for any store from two CSV files, computed on this machine with the benchmark's order policy.

ventas.csv has one row per day and product sold (fecha, producto, ventas); inventario.csv has one row per
product with the shelf stock (producto, existencia) and optional product parameters. Nothing here opens a
network connection.
"""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
import pandas as pd

from demand_planner.bench.panel import MIN_HISTORY, QUANTILES, WINDOW
from demand_planner.data.catalog import LEAD_TIME_DAYS
from demand_planner.forecaster import store_forecast
from demand_planner.orders import horizons
from demand_planner.tool.engine import suggest_lines

DAYS = ("lun", "mar", "mie", "jue", "vie", "sab", "dom")
DAY_NAMES = ("lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo")
DEFAULT_SERVICE_LEVEL = 0.95
NO_SHELF_LIFE = 3650  # a product with no shelf life in the file never expires
NO_CAPACITY = 10**9  # no shelf capacity in the file means the shelf never caps the order
EVERY_DAY = tuple(range(7))

SALES_COLUMNS = {"fecha": "date", "producto": "product", "ventas": "sales"}
INVENTORY_COLUMNS = {
    "producto": "product",
    "existencia": "on_hand",
    "en_camino": "in_transit",
    "caja": "case_size",
    "vida_util_dias": "shelf_life_days",
    "capacidad": "shelf_capacity_units",
    "nivel_servicio": "service_level",
    "dias_entrega": "delivery_days",
}
REQUIRED_INVENTORY = ("producto", "existencia")
# Each file may use the Spanish headings above or these English ones.
ENGLISH = {
    "date": "fecha", "product": "producto", "sales": "ventas", "on_hand": "existencia",
    "in_transit": "en_camino", "case_size": "caja", "shelf_life_days": "vida_util_dias",
    "shelf_capacity_units": "capacidad", "service_level": "nivel_servicio", "delivery_days": "dias_entrega",
}  # fmt: skip


class InputError(ValueError):
    """The files cannot be read as sales or stock; the message says which file, row or column and why."""


@dataclass
class Suggestion:
    as_of: dt.date
    history_days: int
    lines: pd.DataFrame
    omitted: dict[str, str] = field(default_factory=dict)

    @property
    def weekday(self) -> str:
        return DAY_NAMES[self.as_of.weekday()]


def read_table(path: Path, required: tuple[str, ...], label: str) -> pd.DataFrame:
    try:
        frame = pd.read_csv(path, dtype=str, keep_default_na=False, skipinitialspace=True, encoding="utf-8-sig")
    except FileNotFoundError:
        raise InputError(f"{label}: no existe el archivo {path}") from None
    except (pd.errors.ParserError, pd.errors.EmptyDataError, UnicodeDecodeError) as error:
        raise InputError(f"{label}: no se pudo leer {path} como CSV ({error})") from None
    frame.columns = [ENGLISH.get(c.strip().lower(), c.strip().lower()) for c in frame.columns]
    missing = [c for c in required if c not in frame.columns]
    if missing:
        raise InputError(f"{label}: faltan las columnas {', '.join(missing)}; tiene {', '.join(frame.columns)}")
    return frame


def number(frame: pd.DataFrame, column: str, label: str, *, whole: bool = False) -> pd.Series:
    """A numeric column; names the first bad row (counted as in a spreadsheet, header = row 1)."""
    values = pd.to_numeric(frame[column], errors="coerce")
    bad = values.isna() | ~np.isfinite(values.fillna(0)) | (values < 0)
    if whole:
        bad |= values != np.floor(values.fillna(0))
    if bad.any():
        row = bad.idxmax() + 2
        kind = "un número entero no negativo" if whole else "un número no negativo"
        raise InputError(f"{label}: fila {row}, columna {column}: {frame.loc[bad.idxmax(), column]!r} no es {kind}")
    return values


def delivery_set(text: str, row: int) -> tuple[int, ...]:
    days = set()
    for token in text.replace(",", " ").split():
        token = token.lower()[:3]
        if token in DAYS:
            days.add(DAYS.index(token))
        elif token.isdigit() and int(token) < 7:
            days.add(int(token))
        else:
            raise InputError(f"inventario: fila {row}, columna dias_entrega: {token!r} no es un día (0-6 o lun..dom)")
    return tuple(sorted(days))


def read_sales(path: Path) -> pd.DataFrame:
    frame = read_table(path, ("fecha", "producto", "ventas"), "ventas")
    if frame.empty:
        raise InputError("ventas: el archivo no tiene filas")
    dates = pd.to_datetime(frame["fecha"], format="%Y-%m-%d", errors="coerce")
    if dates.isna().any():
        row = dates.isna().idxmax() + 2
        raise InputError(f"ventas: fila {row}, columna fecha: {frame.loc[row - 2, 'fecha']!r} no es AAAA-MM-DD")
    units = number(frame, "ventas", "ventas")
    product = frame["producto"].str.strip()
    if (product == "").any():
        raise InputError(f"ventas: fila {(product == '').idxmax() + 2}: el producto está vacío")
    # Several rows for one product and day (tickets, shifts) add up.
    return pd.DataFrame({"date": dates, "product": product, "sales": units}).groupby(["product", "date"]).sum()


def read_inventory(path: Path) -> pd.DataFrame:
    frame = read_table(path, REQUIRED_INVENTORY, "inventario")
    frame["producto"] = frame["producto"].str.strip()
    if (frame["producto"] == "").any():
        raise InputError(f"inventario: fila {(frame['producto'] == '').idxmax() + 2}: el producto está vacío")
    repeated = frame["producto"].duplicated()
    if repeated.any():
        raise InputError(f"inventario: el producto {frame.loc[repeated.idxmax(), 'producto']!r} aparece más de una vez")
    n = len(frame)

    def optional(column: str, default: float, *, whole: bool = False, positive: bool = False) -> np.ndarray:
        if column not in frame:
            return np.full(n, default)
        blank = frame[column].str.strip() == ""
        filled = frame.assign(**{column: frame[column].where(~blank, str(default))})
        values = number(filled, column, "inventario", whole=whole).to_numpy(float)
        if positive and (values <= 0).any():
            raise InputError(
                f"inventario: fila {int(np.argmax(values <= 0)) + 2}, columna {column}: debe ser mayor que 0"
            )
        return values

    level = optional("nivel_servicio", DEFAULT_SERVICE_LEVEL)
    allowed = [q for q in QUANTILES if q != 0.5]
    for i in np.flatnonzero(~np.isin(np.round(level, 4), allowed)):
        raise InputError(
            f"inventario: fila {i + 2}, columna nivel_servicio: {level[i]} no es uno de {', '.join(map(str, allowed))}"
        )
    days = [
        delivery_set(frame["dias_entrega"].iloc[i], i + 2)
        if "dias_entrega" in frame and frame["dias_entrega"].iloc[i].strip()
        else EVERY_DAY
        for i in range(n)
    ]
    return pd.DataFrame(
        {
            "product_id": frame["producto"],
            "on_hand": optional("existencia", 0, whole=True).astype(int),
            "in_transit": optional("en_camino", 0, whole=True).astype(int),
            "case_size": optional("caja", 1, whole=True, positive=True).astype(int),
            "shelf_life_days": optional("vida_util_dias", NO_SHELF_LIFE, whole=True, positive=True).astype(int),
            "shelf_capacity_units": optional("capacidad", NO_CAPACITY, whole=True, positive=True).astype(int),
            "service_level": level,
            "delivery_days": days,
        }
    )


def suggest(sales_path: Path, inventory_path: Path, as_of: dt.date | None = None) -> Suggestion:
    sales = read_sales(sales_path)
    inventory = read_inventory(inventory_path)
    dates = sales.index.get_level_values("date")
    last = dates.max().date() if as_of is None else as_of
    sales = sales[dates <= pd.Timestamp(last)]
    if sales.empty or sales.index.get_level_values("date").max().date() != last:
        raise InputError(f"ventas: no hay ventas el {last}; elija una fecha con ventas")
    first = sales.index.get_level_values("date").min().date()
    history_days = (last - first).days + 1
    if history_days < MIN_HISTORY:
        raise InputError(
            f"ventas: hay {history_days} días de historia ({first} a {last}); se necesitan al menos {MIN_HISTORY}"
        )

    window = pd.date_range(end=pd.Timestamp(last), periods=min(WINDOW, history_days))
    wide = sales["sales"].unstack("date").reindex(columns=window).fillna(0.0)
    first_sale = sales.reset_index().groupby("product")["date"].min()
    # A day before a product's first sale is unknown, not a day of zero sales; the forecaster skips it.
    before_first = window.values[None, :] < first_sale.reindex(wide.index).to_numpy("datetime64[ns]")[:, None]
    wide = wide.mask(before_first)

    omitted: dict[str, str] = {}
    for product in wide.index.difference(inventory["product_id"]):
        omitted[product] = "sin renglón en inventario.csv: no se conoce su existencia"
    keep = []
    for product in inventory["product_id"]:
        if product not in wide.index:
            omitted[product] = "sin ventas en ventas.csv: no hay historia para pronosticar"
        elif (pd.Timestamp(last) - first_sale[product]).days + 1 < MIN_HISTORY:
            omitted[product] = f"menos de {MIN_HISTORY} días de historia (primera venta {first_sale[product].date()})"
        else:
            keep.append(product)
    if not keep:
        raise InputError("ningún producto tiene a la vez existencia y al menos 28 días de ventas")

    catalog = inventory.set_index("product_id").loc[keep].reset_index()
    values = wide.loc[keep].to_numpy(float)
    preds = store_forecast(values, pd.Timestamp(last), "ventas.csv")
    pairs = [horizons(last.weekday(), days, LEAD_TIME_DAYS) for days in catalog["delivery_days"]]
    catalog["supplier_id"] = ""
    lines = suggest_lines(
        catalog,
        preds,
        np.array([p[0] for p in pairs]),
        np.array([p[1] for p in pairs]),
        catalog["on_hand"].to_numpy(),
        catalog["in_transit"].to_numpy(),
        levels=catalog["service_level"].to_numpy(float),
    )
    lines = lines.drop(columns=["supplier_id"]).rename(columns={"product_id": "product"})
    lines["case_size"] = catalog["case_size"].to_numpy()
    lines["cases"] = lines["units"] // lines["case_size"]
    lines["reason"] = [explain(line) for line in lines.itertuples()]
    return Suggestion(last, history_days, lines, omitted)


def explain(line) -> str:
    """The numbers behind one suggested quantity, in the order the engine used them."""
    if not line.orderable:
        return (
            f"El proveedor no entrega mañana, así que hoy no se pide {line.product}; "
            "el pedido de otro día cubre hasta la entrega siguiente."
        )
    parts = [
        f"Hasta la entrega que sigue a la de mañana ({line.horizon} día(s) de venta) se esperan entre "
        f"{line.low:.0f} y {line.high:.0f} piezas (mediana {line.median:.0f}).",
        f"Para cubrir el {line.service_level:.0%} de los casos se protegen {line.service_demand:.0f} piezas, "
        f"más {line.display} en exhibición: objetivo {line.target:.0f}.",
        f"En existencia hay {line.on_hand} y en camino {line.in_transit}, así que faltan {line.need_units:.0f}.",
    ]
    binding = line.binding
    if binding == "sin_faltante":
        parts.append("La existencia ya cubre el objetivo: no se pide.")
    else:
        parts.append(f"Redondeado a cajas de {line.case_size}: {line.uncapped:.0f} piezas.")
        if binding == "anaquel":
            parts.append(f"El anaquel solo admite {line.shelf_limit:.0f} más, así que se piden {line.units}.")
        elif binding == "caducidad":
            parts.append(f"Solo {line.expiry_limit:.0f} se venden antes de caducar, así que se piden {line.units}.")
        else:
            parts.append(f"Se piden {line.units} ({line.cases} caja(s)).")
    return " ".join(parts)
