"""Suggested-order acceptance: respect supplier schedules, whole cases, shelf space and expiry."""

import numpy as np

from demand_planner.orders import horizons, suggest_order


def test_order_is_rounded_to_cases_and_respects_both_caps():
    """Suggested cases still fit on the shelf and sell before expiry."""
    order = suggest_order(
        service_demand=np.array([33, 48, 58]),
        median_before_expiry=np.array([27, 60, 60]),
        on_hand=np.array([9, 24, 18]),
        in_transit=np.array([6, 0, 0]),
        case_size=np.array([6, 12, 6]),
        capacity=np.array([48, 47, 66]),
        display=np.array([1, 1, 1]),
    )
    np.testing.assert_array_equal(order.units, [12, 12, 42])


def test_beverage_delivery_protection_window():
    """An order before a Friday delivery must cover the weekend."""
    assert horizons(3, (0, 2, 4), 1) == (3, True)
    assert horizons(4, (0, 2, 4), 1) == (2, False)
