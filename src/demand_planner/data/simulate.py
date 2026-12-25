"""Seeded simulation of daily demand and of a simple ordering rule that creates stockouts and waste."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

import numpy as np
import pandas as pd

from .calendar import calendar_multipliers
from .catalog import CATEGORIES, LEAD_TIME_DAYS, REFERENCE_RATE, SUPPLIERS

REMAINING_LIFE_BUCKETS = 32  # perishables up to 32 days are aged per day; longer life never expires
ESTIMATE_SMOOTHING = 0.13  # about a two-week average of the manager's own (censored) sales
ORDER_NOISE_SD = 0.25  # the manager's rule is imperfect: lognormal noise on the order-up-to level
OVERDISPERSION = 20.0  # gamma-Poisson shape; larger is closer to plain Poisson
# (date, sold, on_hand, stockout) -> units to order, NaN where the rule decides
Policy = Callable[[pd.Timestamp, np.ndarray, np.ndarray, np.ndarray], np.ndarray]
ANNUAL_GROWTH = 0.04


@dataclass(frozen=True)
class Config:
    seed: int = 20261204
    start: str = "2024-01-01"
    end: str = "2026-11-30"


def zone_reference(stores: pd.DataFrame) -> tuple[float, float]:
    """The population and competitor level at which the area effects equal 1: the chain's medians."""
    comp = stores["n_abarrotes"] + 3 * stores["n_minisuper"]
    return float(np.median(stores["pobtot"])), float(np.median(comp))


def zone_effects(stores: pd.DataFrame, reference: tuple[float, float] | None = None) -> pd.DataFrame:
    """Non-linear effect of the store's trade area, per category (rows are stores).

    `reference` fixes the medians the effects are measured against, so a counterfactual table that changes a
    variable is read on the same scale as the real one.
    """
    pob_ref, comp_ref = reference or zone_reference(stores)
    pob = stores["pobtot"].to_numpy(float)
    size = 2 * pob / (pob + pob_ref)  # saturates: a 4x larger area sells about 1.6x, not 4x
    comp = (stores["n_abarrotes"] + 3 * stores["n_minisuper"]).to_numpy(float)
    comp_eff = 2 / (1 + (comp / comp_ref) ** 1.5)  # competitors bite harder past the median
    school = stores["graproes"].to_numpy(float)
    cars = (stores["vph_autom"] / stores["tvivhab"]).to_numpy(float)
    car_eff = 0.9 + 0.3 / (1 + np.exp(-(cars - 0.4) / 0.1))
    out = {}
    for c in CATEGORIES:
        if c in ("refrescos", "botanas"):
            edu = np.clip(1.15 - 0.03 * (school - 10), 0.8, 1.3)  # less schooling, more soda and snacks
        elif c in ("lacteos", "cuidado_personal"):
            edu = np.clip(0.85 + 0.04 * (school - 8), 0.8, 1.3)
        else:
            edu = np.ones_like(school)
        car = car_eff if c in ("refrescos", "agua", "botanas") else np.ones_like(cars)
        out[c] = size * comp_eff * edu * car
    z = pd.DataFrame(out)
    z.insert(0, "store_id", stores["store_id"].to_numpy())
    return z


def hidden_field(stores: pd.DataFrame, rng: np.random.Generator) -> np.ndarray:
    """Smooth spatial multiplier not derivable from census or competitor features."""
    x, y = stores["x"].to_numpy(float), stores["y"].to_numpy(float)
    k = 6
    cx = rng.uniform(x.min(), x.max(), k)
    cy = rng.uniform(y.min(), y.max(), k)
    amp = rng.normal(0, 0.25, k)
    width = rng.uniform(3000, 8000, k)  # metres in EPSG:6372
    f = sum(
        a * np.exp(-((x - px) ** 2 + (y - py) ** 2) / (2 * w**2))
        for a, px, py, w in zip(amp, cx, cy, width, strict=True)
    )
    f = f - f.mean()
    return np.exp(f)


def _cover_days() -> np.ndarray:
    """cover[dow, supplier]: days from a delivery on dow until the next delivery after it."""
    cover = np.zeros((7, len(SUPPLIERS)), dtype=np.int16)
    for j, days in enumerate(SUPPLIERS["delivery_days"]):
        for d in range(7):
            k = 1
            while (d + k) % 7 not in days:
                k += 1
            cover[d, j] = k
    return cover


class Inventory:
    """Stock by remaining life, the manager's smoothed sales estimate and the order in transit, one day at a time.

    The history loop and the live chain both advance it with `day`, so a live day follows the same rules as a
    simulated one.
    """

    def __init__(self, catalog: pd.DataFrame, n_stores: int) -> None:
        n_p = len(catalog)
        self.case = catalog["case_size"].to_numpy()[None, :]
        life = catalog["shelf_life_days"].to_numpy()
        self.perishable = life <= REMAINING_LIFE_BUCKETS
        self.fresh_idx = np.where(
            self.perishable, np.minimum(life, REMAINING_LIFE_BUCKETS) - 1, REMAINING_LIFE_BUCKETS - 1
        )
        self.capacity = catalog["shelf_capacity_units"].to_numpy()[None, :]
        self.reference = catalog["category"].map(REFERENCE_RATE).to_numpy(float)
        sup_index = catalog["supplier_id"].map({s: i for i, s in enumerate(SUPPLIERS["supplier_id"])}).to_numpy()
        sup_days = [set(d) for d in SUPPLIERS["delivery_days"]]
        delivers = np.array([[dw in sup_days[j] for j in range(len(sup_days))] for dw in range(7)])
        cover = _cover_days()
        self.sup_index, self.delivers, self.cover = sup_index, delivers, cover
        self.stock = np.zeros((n_stores, n_p, REMAINING_LIFE_BUCKETS), dtype=np.int64)
        self.est = np.tile(self.reference * 0.8, (n_stores, 1))  # chain default until the store has its own history
        self.arriving = np.zeros((n_stores, n_p), dtype=np.int64)
        self.sp = np.arange(n_stores)[:, None], np.arange(n_p)[None, :]
        self.n_stores, self.n_products = n_stores, n_p

    def _add_fresh(self, qty: np.ndarray) -> None:
        self.stock[self.sp[0], self.sp[1], np.broadcast_to(self.fresh_idx, (self.n_stores, self.n_products))] += qty

    def day(
        self,
        dow: int,
        demand: np.ndarray,
        is_open: np.ndarray,
        starting: np.ndarray,
        init_days: float,
        order_noise: np.ndarray,
        order_override: np.ndarray | Callable[[np.ndarray, np.ndarray, np.ndarray], np.ndarray] | None = None,
    ) -> dict[str, np.ndarray]:
        """Receive, sell, expire and order for one day; `order` is what arrives tomorrow.

        `order_override` holds units a manager chose, NaN where the rule decides. Where the supplier does not
        deliver tomorrow or the store is closed it is ignored, as the rule's own order would be. A callable gets
        the day's sales, the stock left after them and which series stocked out, so an order can use what today
        taught, as the rule does.
        """
        initial = np.ceil(self.reference[None, :] * init_days / self.case) * self.case
        init_qty = np.where(starting[:, None], initial, 0).astype(np.int64)
        self._add_fresh(init_qty)
        self._add_fresh(self.arriving)
        received = self.arriving + init_qty
        self.arriving = np.zeros_like(self.arriving)

        open_now = is_open[:, None]
        d = demand.astype(np.int64)
        avail = self.stock.sum(-1)
        sold = np.minimum(d, avail)
        # First-expired-first-out: consume the oldest buckets first.
        cum = np.cumsum(self.stock, axis=-1)
        self.stock -= np.clip(sold[..., None] - (cum - self.stock), 0, self.stock)

        waste = np.where(self.perishable[None, :], self.stock[..., 0], 0)
        shifted = np.zeros_like(self.stock)
        shifted[..., :-1] = self.stock[..., 1:]
        self.stock = np.where((~self.perishable)[None, :, None], self.stock, shifted)
        on_hand = self.stock.sum(-1)

        self.est = np.where(open_now, self.est + ESTIMATE_SMOOTHING * (sold - self.est), self.est)
        tomorrow = (dow + LEAD_TIME_DAYS) % 7
        # Today's order for tomorrow's delivery, only where the supplier delivers tomorrow.
        deliver_tomorrow = self.delivers[tomorrow][self.sup_index][None, :]
        cov = self.cover[tomorrow][self.sup_index][None, :]
        target = self.est * (cov + 0.5) * order_noise
        need = np.maximum(target - on_hand, 0)
        qty = np.ceil(need / self.case) * self.case
        room = np.floor(np.maximum(self.capacity - on_hand, 0) / self.case) * self.case
        qty = np.minimum(qty, room).astype(np.int64)
        if callable(order_override):
            order_override = order_override(sold, on_hand, (d > avail) & open_now)
        if order_override is not None:
            qty = np.where(np.isnan(order_override), qty, np.nan_to_num(order_override)).astype(np.int64)
        qty = np.where(deliver_tomorrow & open_now, qty, 0)
        self.arriving = qty
        return {
            "sold": sold,
            "stockout": (d > avail) & open_now,
            "eod": on_hand,
            "waste": waste,
            "received": received,
            "order": qty,
        }


@dataclass
class Chain:
    """Everything the live chain needs to continue the simulation past `last`; advancing mutates it."""

    cfg: Config
    last: pd.Timestamp
    stores: pd.DataFrame
    catalog: pd.DataFrame
    zone_p: np.ndarray
    store_mult: np.ndarray
    inventory: Inventory


def simulate(stores: pd.DataFrame, catalog: pd.DataFrame, cfg: Config) -> dict[str, pd.DataFrame]:
    return simulate_chain(stores, catalog, cfg)[0]


def simulate_chain(stores: pd.DataFrame, catalog: pd.DataFrame, cfg: Config) -> tuple[dict[str, pd.DataFrame], Chain]:
    rng = np.random.default_rng(cfg.seed)
    dates = pd.date_range(cfg.start, cfg.end)
    n_d, n_s, n_p = len(dates), len(stores), len(catalog)

    cal = calendar_multipliers(dates)
    cat_idx = catalog["category"].map({c: i for i, c in enumerate(CATEGORIES)}).to_numpy()
    cal_p = cal[CATEGORIES].to_numpy()[:, cat_idx]  # (D, P)

    zone = zone_effects(stores)
    zone_p = zone[CATEGORIES].to_numpy()[:, cat_idx]  # (S, P)
    hidden = hidden_field(stores, rng)
    store_noise = np.exp(rng.normal(0, 0.08, n_s))
    day_shock = np.exp(rng.normal(0, 0.06, (n_d, n_s)))
    trend = (1 + ANNUAL_GROWTH) ** (np.arange(n_d) / 365.25)

    opened = pd.to_datetime(stores["opened"]).to_numpy()
    open_idx = np.searchsorted(dates.to_numpy(), opened)  # first simulated day the store sells
    day = np.arange(n_d)
    is_open = day[:, None] >= open_idx[None, :]  # (D, S)
    days_open = np.maximum(day[:, None] - open_idx[None, :], 0)
    ramp = 0.55 + 0.45 * (1 - np.exp(-days_open / 45.0))  # a new store takes weeks to reach its level
    ramp = np.where(open_idx[None, :] <= 0, 1.0, ramp)  # stores open before the data start are mature

    base = catalog["base_rate"].to_numpy()
    store_mult = hidden * store_noise  # (S,)
    lam = (
        base[None, None, :]
        * cal_p[:, None, :]
        * zone_p[None, :, :]
        * (store_mult[None, :, None])
        * (trend[:, None, None] * day_shock[:, :, None] * ramp[:, :, None])
    )
    lam = np.round(np.where(is_open[:, :, None], lam, 0.0), 6)  # rounding keeps draws portable
    gamma = rng.gamma(OVERDISPERSION, 1 / OVERDISPERSION, lam.shape)
    demand = rng.poisson(lam * gamma).astype(np.int32)

    # ---- inventory with a simple order-up-to rule -------------------------------------------
    inventory = Inventory(catalog, n_s)
    order_noise = np.exp(rng.normal(0, ORDER_NOISE_SD, (n_d, n_s, n_p)))
    rows = {
        k: np.zeros((n_d, n_s, n_p), dtype=np.int32)
        for k in ("sold", "stockout", "eod", "waste", "received", "ordered")
    }
    for t in range(n_d):
        # Opening stock is a chain template, not tailored; stores open before the data start get it on day 0.
        starting = (open_idx <= 0) if t == 0 else (open_idx == t)
        out = inventory.day(
            dates[t].day_of_week, demand[t], is_open[t], starting, 2.0 if t == 0 else 3.0, order_noise[t]
        )
        for k in ("sold", "stockout", "eod", "waste", "received"):
            rows[k][t] = out[k]
        if t + 1 < n_d:
            rows["ordered"][t] = out["order"]

    # ---- long tables, only for days the store is open ----------------------------------------
    mask = np.broadcast_to(is_open[:, :, None], (n_d, n_s, n_p))

    def flat(a: np.ndarray) -> np.ndarray:
        return np.transpose(a, (1, 2, 0))[np.transpose(mask, (1, 2, 0))]

    si, pi, di = np.meshgrid(np.arange(n_s), np.arange(n_p), np.arange(n_d), indexing="ij")
    keep = np.transpose(mask, (1, 2, 0))
    idx = pd.DataFrame(
        {
            "store_id": stores["store_id"].to_numpy()[si[keep]],
            "product_id": catalog["product_id"].to_numpy()[pi[keep]],
            "date": dates.to_numpy()[di[keep]],
        }
    )
    daily = idx.assign(
        units_sold=flat(rows["sold"]).astype(np.int32),
        stockout=flat(rows["stockout"]).astype(bool),
        on_hand_eod=flat(rows["eod"]).astype(np.int32),
        waste_units=flat(rows["waste"]).astype(np.int32),
        received_units=flat(rows["received"]).astype(np.int32),
        ordered_units=flat(rows["ordered"]).astype(np.int32),
    )
    truth_demand = idx.assign(
        true_demand=flat(demand).astype(np.int32),
        true_rate=flat(lam).astype(np.float32),
    )

    store_truth = zone.copy()
    store_truth["hidden_field"] = hidden
    store_truth["store_noise"] = store_noise
    cal_truth = cal.reset_index()
    tables = {
        "daily": daily,
        "truth_demand": truth_demand,
        "truth_zone_effects": store_truth,
        "truth_calendar_effects": cal_truth,
    }
    # The history's last order is dropped from its rows; the chain still places it, so the first live day
    # receives a delivery like any other.
    return tables, Chain(cfg, dates[-1], stores, catalog, zone_p, store_mult, inventory)


def advance_day(
    chain: Chain,
    orders: pd.DataFrame | None = None,
    policy: Policy | None = None,
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Simulate the day after `chain.last` and return its `daily` and `truth_demand` rows.

    The day's randomness comes from the seed and the day number alone, so the chain is the same whether it is
    advanced one night at a time or all at once. `orders` (store_id, product_id, date, units) are the units a
    manager placed that day for tomorrow's delivery; every other order follows the history's rule. `policy` places
    them instead from the day's sales, the stock left and the stockout flags (all stores by products): it returns
    units, NaN where the rule decides. A file of orders and a policy cannot both be given.
    """
    cfg, stores, catalog, inv = chain.cfg, chain.stores, chain.catalog, chain.inventory
    date = chain.last + pd.Timedelta(days=1)
    t = (date - pd.Timestamp(cfg.start)).days
    if (pd.to_datetime(stores["opened"]) > date).any():
        raise ValueError("a store opens after the live chain starts; the live chain only continues open stores")
    n_s, n_p = len(stores), len(catalog)
    rng = np.random.default_rng([cfg.seed, t])
    cat_idx = catalog["category"].map({c: i for i, c in enumerate(CATEGORIES)}).to_numpy()
    cal_p = calendar_multipliers(pd.DatetimeIndex([date]))[CATEGORIES].to_numpy()[0][cat_idx]  # (P,)
    day_shock = np.exp(rng.normal(0, 0.06, n_s))
    trend = (1 + ANNUAL_GROWTH) ** (t / 365.25)
    lam = np.round(
        catalog["base_rate"].to_numpy()[None, :] * cal_p[None, :] * chain.zone_p * chain.store_mult[:, None]
        * (trend * day_shock[:, None]),
        6,
    )  # fmt: skip
    demand = rng.poisson(lam * rng.gamma(OVERDISPERSION, 1 / OVERDISPERSION, lam.shape)).astype(np.int32)
    order_noise = np.exp(rng.normal(0, ORDER_NOISE_SD, (n_s, n_p)))

    if orders is not None and policy is not None:
        raise ValueError("give a file of orders or a policy, not both")
    override = None if policy is None else (lambda sold, on_hand, out: policy(date, sold, on_hand, out))
    if orders is not None and len(orders):
        today = orders[pd.to_datetime(orders["date"]) == date]
        grid = np.full((n_s, n_p), np.nan)
        s_idx = pd.Index(stores["store_id"]).get_indexer(today["store_id"])
        p_idx = pd.Index(catalog["product_id"]).get_indexer(today["product_id"])
        if (s_idx < 0).any() or (p_idx < 0).any():
            raise ValueError("orders name a store or product the chain does not have")
        grid[s_idx, p_idx] = today["units"].to_numpy(float)
        override = grid
    out = inv.day(date.day_of_week, demand, np.ones(n_s, bool), np.zeros(n_s, bool), 0.0, order_noise, override)
    chain.last = date
    idx = pd.DataFrame(
        {
            "store_id": np.repeat(stores["store_id"].to_numpy(), n_p),
            "product_id": np.tile(catalog["product_id"].to_numpy(), n_s),
            "date": date,
        }
    )
    daily = idx.assign(
        units_sold=out["sold"].ravel().astype(np.int32),
        stockout=out["stockout"].ravel().astype(bool),
        on_hand_eod=out["eod"].ravel().astype(np.int32),
        waste_units=out["waste"].ravel().astype(np.int32),
        received_units=out["received"].ravel().astype(np.int32),
        ordered_units=out["order"].ravel().astype(np.int32),
    )
    truth = idx.assign(true_demand=demand.ravel(), true_rate=lam.ravel().astype(np.float32))
    return daily, truth
