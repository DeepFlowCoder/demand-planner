"""Seeded simulation of daily demand and of a simple ordering rule that creates stockouts and waste."""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd

from .calendar import calendar_multipliers
from .catalog import CATEGORIES, LEAD_TIME_DAYS, REFERENCE_RATE, SUPPLIERS

REMAINING_LIFE_BUCKETS = 32  # perishables up to 32 days are aged per day; longer life never expires
ESTIMATE_SMOOTHING = 0.13  # about a two-week average of the manager's own (censored) sales
ORDER_NOISE_SD = 0.25  # the manager's rule is imperfect: lognormal noise on the order-up-to level
OVERDISPERSION = 20.0  # gamma-Poisson shape; larger is closer to plain Poisson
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


def simulate(stores: pd.DataFrame, catalog: pd.DataFrame, cfg: Config) -> dict[str, pd.DataFrame]:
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
    case = catalog["case_size"].to_numpy()[None, :]
    life = catalog["shelf_life_days"].to_numpy()
    perishable = life <= REMAINING_LIFE_BUCKETS
    fresh_idx = np.where(perishable, np.minimum(life, REMAINING_LIFE_BUCKETS) - 1, REMAINING_LIFE_BUCKETS - 1)
    capacity = catalog["shelf_capacity_units"].to_numpy()[None, :]
    sup_index = catalog["supplier_id"].map({s: i for i, s in enumerate(SUPPLIERS["supplier_id"])}).to_numpy()
    sup_days = [set(d) for d in SUPPLIERS["delivery_days"]]
    delivers = np.array([[dw in sup_days[j] for j in range(len(sup_days))] for dw in range(7)])
    cover = _cover_days()
    order_noise = np.exp(rng.normal(0, ORDER_NOISE_SD, (n_d, n_s, n_p)))

    stock = np.zeros((n_s, n_p, REMAINING_LIFE_BUCKETS), dtype=np.int64)
    reference = catalog["category"].map(REFERENCE_RATE).to_numpy(float)
    est = np.tile(reference * 0.8, (n_s, 1))  # chain default until the store has its own history
    arriving = np.zeros((n_s, n_p), dtype=np.int64)
    rows = {
        k: np.zeros((n_d, n_s, n_p), dtype=np.int32)
        for k in ("sold", "stockout", "eod", "waste", "received", "ordered")
    }
    sp = np.arange(n_s)[:, None], np.arange(n_p)[None, :]
    long_life = ~perishable

    def add_fresh(qty: np.ndarray, mask: np.ndarray) -> None:
        qty = np.where(mask, qty, 0)
        stock[sp[0], sp[1], np.broadcast_to(fresh_idx, (n_s, n_p))] += qty

    for t in range(n_d):
        dow = dates[t].day_of_week
        opening = (open_idx == t)[:, None]
        # Opening stock is a chain template (about 3 days of the category's reference rate), not tailored.
        init_days = 2.0 if t == 0 else 3.0
        initial = np.ceil(reference[None, :] * init_days / case) * case
        first_day = (open_idx <= 0)[:, None] if t == 0 else opening
        init_qty = np.where(first_day, initial, 0).astype(np.int64)
        add_fresh(init_qty, np.ones((n_s, n_p), bool))
        add_fresh(arriving, np.ones((n_s, n_p), bool))
        rows["received"][t] = arriving + init_qty
        arriving = np.zeros((n_s, n_p), dtype=np.int64)

        open_now = is_open[t][:, None]
        d = demand[t].astype(np.int64)
        avail = stock.sum(-1)
        sold = np.minimum(d, avail)
        # First-expired-first-out: consume the oldest buckets first.
        cum = np.cumsum(stock, axis=-1)
        taken = np.clip(sold[..., None] - (cum - stock), 0, stock)
        stock -= taken
        rows["sold"][t] = sold
        rows["stockout"][t] = (d > avail) & open_now

        waste = np.where(perishable[None, :], stock[..., 0], 0)
        shifted = np.zeros_like(stock)
        shifted[..., :-1] = stock[..., 1:]
        stock = np.where(long_life[None, :, None], stock, shifted)
        rows["waste"][t] = waste
        on_hand = stock.sum(-1)
        rows["eod"][t] = on_hand

        est = np.where(open_now, est + ESTIMATE_SMOOTHING * (sold - est), est)
        tomorrow = (dow + LEAD_TIME_DAYS) % 7
        if t + 1 < n_d:
            # Today's order for tomorrow's delivery, only where the supplier delivers tomorrow.
            deliver_tomorrow = delivers[tomorrow][sup_index][None, :]
            cov = cover[tomorrow][sup_index][None, :]
            target = est * (cov + 0.5) * order_noise[t]
            need = np.maximum(target - on_hand, 0)
            qty = np.ceil(need / case) * case
            room = np.floor(np.maximum(capacity - on_hand, 0) / case) * case
            qty = np.minimum(qty, room).astype(np.int64)
            # A store opening tomorrow gets its template stock instead of a rule-based order.
            qty = np.where(deliver_tomorrow & open_now, qty, 0)
            arriving = qty
            rows["ordered"][t] = qty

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
    return {
        "daily": daily,
        "truth_demand": truth_demand,
        "truth_zone_effects": store_truth,
        "truth_calendar_effects": cal_truth,
    }
