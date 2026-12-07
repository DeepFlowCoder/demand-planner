"""Calendar effects on demand. All are known in advance, so a cut may use them for the future."""

from __future__ import annotations

import numpy as np
import pandas as pd

from .catalog import CATEGORIES

# Mexico's matches in the group stage of the 2026 World Cup (11, 18 and 24 June) and the
# tournament window (11 June to 19 July). Dates are fixed here, not fetched.
WORLD_CUP_MEXICO_MATCHES = ("2026-06-11", "2026-06-18", "2026-06-24")
WORLD_CUP_WINDOW = ("2026-06-11", "2026-07-19")

# Multiplicative lift per category in each event (1.0 = none).
_LIFT = {
    "payday": dict(refrescos=1.08, agua=1.03, botanas=1.10, pan=1.03, lacteos=1.08, abarrotes=1.15, limpieza=1.20, cuidado_personal=1.15),
    "buen_fin": dict(refrescos=1.03, agua=1.0, botanas=1.05, pan=1.0, lacteos=1.03, abarrotes=1.10, limpieza=1.25, cuidado_personal=1.25),
    "christmas": dict(refrescos=1.35, agua=1.10, botanas=1.30, pan=1.40, lacteos=1.15, abarrotes=1.25, limpieza=1.05, cuidado_personal=1.0),
    "wc_match": dict(refrescos=1.45, agua=1.10, botanas=1.60, pan=1.05, lacteos=1.0, abarrotes=1.05, limpieza=1.0, cuidado_personal=1.0),
    "wc_window": dict(refrescos=1.08, agua=1.03, botanas=1.08, pan=1.0, lacteos=1.0, abarrotes=1.0, limpieza=1.0, cuidado_personal=1.0),
}  # fmt: skip
WEEKDAY = {  # Monday ... Sunday
    "refrescos": [0.90, 0.90, 0.95, 1.00, 1.15, 1.20, 1.10],
    "agua": [0.95, 0.95, 1.00, 1.00, 1.10, 1.10, 1.00],
    "botanas": [0.90, 0.90, 0.95, 1.00, 1.15, 1.20, 1.05],
    "pan": [1.05, 1.00, 1.00, 1.00, 1.05, 1.00, 0.90],
    "lacteos": [1.05, 1.00, 1.00, 1.00, 1.05, 1.00, 0.90],
    "abarrotes": [0.95, 0.95, 1.00, 1.00, 1.05, 1.10, 0.95],
    "limpieza": [0.85, 0.90, 0.95, 1.00, 1.10, 1.30, 0.90],
    "cuidado_personal": [0.85, 0.90, 0.95, 1.00, 1.10, 1.30, 0.90],
}  # fmt: skip


def _buen_fin(year: int) -> pd.DatetimeIndex:
    """Friday through the third Monday of November."""
    mondays = pd.date_range(f"{year}-11-01", f"{year}-11-30", freq="W-MON")
    third = mondays[2]
    return pd.date_range(third - pd.Timedelta(days=3), third)


def event_flags(dates: pd.DatetimeIndex) -> pd.DataFrame:
    d = pd.DataFrame(index=dates)
    d["dow"] = dates.day_of_week
    d["payday"] = ((dates.day == 15) | dates.is_month_end | (dates.day == 16) | (dates.day == 1)).astype(float)
    bf = pd.DatetimeIndex(np.concatenate([_buen_fin(y).values for y in sorted(set(dates.year))]))
    d["buen_fin"] = dates.isin(bf).astype(float)
    xmas = ((dates.month == 12) & (dates.day >= 20) & (dates.day <= 24)) | ((dates.month == 12) & (dates.day == 31))
    d["christmas"] = xmas.astype(float)
    d["wc_match"] = dates.isin(pd.to_datetime(WORLD_CUP_MEXICO_MATCHES)).astype(float)
    d["wc_window"] = ((dates >= WORLD_CUP_WINDOW[0]) & (dates <= WORLD_CUP_WINDOW[1])).astype(float)
    # Closed-day dips: the day after Christmas lull and New Year's Day.
    d["closed_dip"] = (((dates.month == 12) & (dates.day == 25)) | ((dates.month == 1) & (dates.day == 1))).astype(
        float
    )
    return d


def calendar_multipliers(dates: pd.DatetimeIndex) -> pd.DataFrame:
    """Calendar multiplier per date (rows) and category (columns), plus the event columns."""
    flags = event_flags(dates)
    out = {}
    for c in CATEGORIES:
        m = np.array(WEEKDAY[c])[flags["dow"].to_numpy()]
        for ev in ("payday", "buen_fin", "christmas", "wc_match", "wc_window"):
            m = m * np.where(flags[ev] > 0, _LIFT[ev][c], 1.0)
        m = m * np.where(flags["closed_dip"] > 0, 0.55, 1.0)
        out[c] = m
    mult = pd.DataFrame(out, index=dates)
    mult.index.name = "date"
    return mult
