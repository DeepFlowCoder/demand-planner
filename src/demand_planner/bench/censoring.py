"""Demand behind stockout days: a day that stocked out shows what the shelf held, not what customers wanted.

All three estimators read each weekday on its own along a window of WEEKS same-weekday days centred on the day (a
window at either end of the series keeps the days it has) and only ever raise a stockout day's sales, never lower
them. They differ in what a stockout day is raised to:

- `median`: the median of the window's non-stockout days. The days that did not stock out are the ones where
  demand fell under the shelf, so the median is biased low, and the more days stock out the lower it falls.
- `km`: the median, among demands larger than the day's own sales, of the Kaplan-Meier estimate of the
  window's demand with each stockout day a right-censored sale. It keeps the demand the shelf cut off in the tail.
  Probability the estimate leaves beyond the window's largest sale is put at that sale, so it cannot read demand
  above every sale the window saw.
- `poisson`: the expected demand of the day given that it exceeded its sales, with the window's daily demand a Poisson
  whose mean is fitted by expectation-maximisation to the window's days, each stockout day a right-censored sale.
  It reads above the largest sale, where the other two cannot, and needs the day to be Poisson-like.
"""

from __future__ import annotations

import warnings

import numpy as np
from numpy.lib.stride_tricks import sliding_window_view

WEEKS = 9
METHODS = ("median", "km", "poisson")
EM_STEPS = 25
LEAD = (WEEKS // 2) * 7  # days before a day that its estimate reads
CHUNK = 4096  # series per block, so the (series, days, WEEKS) windows stay small


def _windows(block: np.ndarray, weeks: int) -> np.ndarray:
    half = weeks // 2
    padded = np.pad(block, ((0, 0), (half, half)), constant_values=np.nan)
    return sliding_window_view(padded, weeks, axis=1)


def _median_fill(day: np.ndarray, flag: np.ndarray, weeks: int) -> np.ndarray:
    clean = np.where(flag, np.nan, day)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", RuntimeWarning)
        return np.nanmedian(_windows(clean, weeks), axis=2)


def _km_fill(day: np.ndarray, flag: np.ndarray, weeks: int) -> np.ndarray:
    """The Kaplan-Meier conditional median for every censored day; NaN where the window has nothing above it."""
    sales = _windows(day, weeks)
    censored = _windows(np.where(flag, 1.0, 0.0), weeks)
    target = np.argwhere(flag)
    out = np.full(day.shape, np.nan)
    if not len(target):
        return out
    rows, cols = target[:, 0], target[:, 1]
    values, cens, own = sales[rows, cols], censored[rows, cols] > 0, day[rows, cols]
    finite = np.isfinite(values)
    # Sales are whole units, so half a unit puts a day that stocked out after the days that sold the same amount.
    order = np.argsort(np.where(finite, values + 0.5 * cens, np.inf), axis=1, kind="stable")
    v, c, ok = (np.take_along_axis(a, order, axis=1) for a in (values, cens, finite))
    at_risk = ok.sum(axis=1)[:, None] - np.arange(weeks)[None, :]
    event = ok & ~c
    hazard = np.where(event, 1.0 / np.maximum(at_risk, 1), 0.0)
    survival = np.cumprod(1.0 - hazard, axis=1)
    mass = np.concatenate([np.ones((len(v), 1)), survival[:, :-1]], axis=1) - survival
    last = np.maximum(ok.sum(axis=1) - 1, 0)
    mass[np.arange(len(v)), last] += survival[:, -1]
    mass = np.where(ok & (v > own[:, None]), mass, 0.0)
    cumulative = np.cumsum(mass, axis=1)
    total = cumulative[:, -1]
    first = (cumulative >= 0.5 * total[:, None]).argmax(axis=1)
    out[rows, cols] = np.where(total > 0, v[np.arange(len(v)), first], np.nan)
    return out


def _poisson_fill(day: np.ndarray, flag: np.ndarray, weeks: int) -> np.ndarray:
    """E[demand | demand > sales] under a Poisson fitted to each censored day's window by EM; NaN without a sale."""
    from scipy.special import pdtrc

    sales = _windows(day, weeks)
    censored = _windows(np.where(flag, 1.0, 0.0), weeks) > 0
    target = np.argwhere(flag)
    out = np.full(day.shape, np.nan)
    if not len(target):
        return out
    rows, cols = target[:, 0], target[:, 1]
    values, cens, own = sales[rows, cols], censored[rows, cols], day[rows, cols]
    finite = np.isfinite(values)
    count = finite.sum(axis=1)
    known = np.where(finite, values, 0.0)

    def tail(k: np.ndarray, mean: np.ndarray) -> np.ndarray:
        """P(D >= k) for a Poisson of the given mean; 1 where k is not positive."""
        return np.where(k > 0, pdtrc(np.maximum(k - 1, 0), mean), 1.0)

    def expected(low: np.ndarray, mean: np.ndarray) -> np.ndarray:
        # k P(k) = mean P(k - 1), so E[D | D >= s] = mean P(D >= s - 1) / P(D >= s); never below s. A stockout day
        # means demand beyond the sales, so callers pass sales + 1.
        with np.errstate(divide="ignore", invalid="ignore"):
            value = mean * tail(low - 1, mean) / tail(low, mean)
        return np.where(np.isfinite(value), np.maximum(value, low), low)

    mean = np.maximum(known.sum(axis=1) / np.maximum(count, 1), 0.1)
    cap = 3 * np.maximum(known.max(axis=1), 1)  # a window that only ever stocked out has no upper bound on demand
    for _ in range(EM_STEPS):
        filled = np.where(cens & finite, expected(known + 1, mean[:, None]), known)
        mean = np.minimum(np.maximum((filled * finite).sum(axis=1) / np.maximum(count, 1), 0.1), cap)
    out[rows, cols] = np.where(count > 0, expected(own + 1, mean), np.nan)
    return out


def uncensor_tail(history: np.ndarray, stockout: np.ndarray, method: str, keep: int, weeks: int = WEEKS) -> np.ndarray:
    """The last `keep` days of `history` as `uncensor` would give them for the whole series, without the whole series.

    A day's estimate reads the same weekday up to weeks // 2 weeks back, so only that much history before the kept
    days is needed.
    """
    span = keep + (weeks // 2) * 7
    return uncensor(history[:, -span:], stockout[:, -span:], method, weeks)[:, -keep:]


def uncensor(values: np.ndarray, stockout: np.ndarray, method: str = "median", weeks: int = WEEKS) -> np.ndarray:
    """`values` (series, days, last column = forecast origin) with each stockout day raised to its estimated demand.

    A day with no estimate (no usable same-weekday sale in its window) keeps its sales. NaN, a closed store, stays NaN.
    """
    if method not in METHODS:
        raise ValueError(f"unknown method {method!r}; choose {METHODS}")
    result = values.astype(float).copy()
    days = values.shape[1]
    for offset in range(7):
        columns = np.arange(days - 1 - offset, -1, -7)[::-1]
        for start in range(0, len(values), CHUNK):
            block = slice(start, start + CHUNK)
            day = values[block][:, columns].astype(float)
            flag = stockout[block][:, columns].astype(bool) & np.isfinite(day)
            if not flag.any():
                continue
            fill = {"median": _median_fill, "km": _km_fill, "poisson": _poisson_fill}[method](day, flag, weeks)
            raised = np.where(flag & np.isfinite(fill), np.maximum(day, fill), day)
            result[start : start + CHUNK, columns] = raised
    return result
