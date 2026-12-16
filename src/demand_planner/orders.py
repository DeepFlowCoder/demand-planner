"""Shared, vectorized order policy for the benchmark and suggested-order tool."""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

SERVICE_LEVEL = {
    "pan": 0.80,
    "lacteos": 0.90,
    "limpieza": 0.90,
    "cuidado_personal": 0.90,
    "refrescos": 0.95,
    "agua": 0.95,
    "botanas": 0.95,
    "abarrotes": 0.95,
}
HOLDING_RATE_PER_DAY = 0.25 / 365  # annual carrying rate, applied to end-of-day stock at unit cost


@dataclass(frozen=True)
class Order:
    target: np.ndarray
    uncapped: np.ndarray
    shelf_limit: np.ndarray
    expiry_limit: np.ndarray
    units: np.ndarray


def suggest_order(
    service_demand: np.ndarray,
    median_before_expiry: np.ndarray,
    on_hand: np.ndarray,
    in_transit: np.ndarray,
    case_size: np.ndarray,
    capacity: np.ndarray,
    display: np.ndarray,
) -> Order:
    """Order whole cases without exceeding shelf space or sales before a new lot expires."""
    supply = on_hand + in_transit
    target = service_demand + display
    uncapped = np.ceil(np.maximum(0, target - supply) / case_size) * case_size
    shelf_limit = np.floor(np.maximum(0, capacity - supply) / case_size) * case_size
    expiry_limit = np.floor(np.maximum(0, median_before_expiry - supply) / case_size) * case_size
    units = np.minimum(np.minimum(uncapped, shelf_limit), expiry_limit).astype(np.int32)
    return Order(target, uncapped, shelf_limit, expiry_limit, units)


def horizons(day_of_week: int, delivery_days: tuple[int, ...], lead: int) -> tuple[int, bool]:
    """Return the protection horizon (future selling days), and whether an order can arrive on schedule."""
    arrivals = [n for n in range(1, 15) if (day_of_week + n) % 7 in delivery_days]
    orderable = arrivals[0] == lead
    # When placing an order, protect sales until the delivery *after* this order's arrival.
    return (arrivals[1] if orderable else arrivals[0]) - 1 or 1, orderable
