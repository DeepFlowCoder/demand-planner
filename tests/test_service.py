"""Per-product service level: the level with the lowest lost margin + waste + holding is the one with most profit."""

import numpy as np
import pandas as pd

from demand_planner.bench.replay import COSTS, Replay
from demand_planner.orders import CANDIDATE_LEVELS
from demand_planner.tool.engine import load_levels
from demand_planner.tool.service import choose


def test_each_product_takes_its_cheapest_level_and_a_tie_the_lower_one():
    """Columns are products, rows the levels 50, 80, 90 and 95: product 0 is cheapest at 95, product 1 at 50,
    and product 2 ties between 80 and 90."""
    costs = np.array([[9.0, 1.0, 5.0], [7.0, 2.0, 3.0], [6.0, 3.0, 3.0], [4.0, 4.0, 4.0]])
    assert [CANDIDATE_LEVELS[k] for k in choose(costs)] == [0.95, 0.50, 0.80]


def test_a_thin_margin_costs_more_at_the_high_level_and_a_wide_one_at_the_low_level():
    """Two durable products with the same forecast (median 5, 95th percentile 14) and a spike to 14 every tenth
    day. The high level keeps about 10 extra units on the shelf. For a 40 MXN product with a 0.10 margin that
    holding costs more than the 9 sales a spike loses; for a 10 MXN product with a 3 margin it costs far less."""
    products = pd.DataFrame(
        {
            "shelf_life_days": [700, 700],
            "case_size": [1, 1],
            "shelf_capacity_units": [100, 100],
            "unit_cost": [40.0, 10.0],
            "unit_price": [40.1, 13.0],
            "category": ["abarrotes", "abarrotes"],
        }
    )
    daily = np.tile(np.array([3, 5, 8, 11, 14], dtype=np.float32), (2, 1, 1))
    total = {}
    for level in (0.50, 0.95):
        replay = Replay(products, np.zeros((2, 32), dtype=np.int32), np.full(2, level))
        cost = np.zeros(2)
        for day in range(60):
            demand = np.full(2, 14 if day % 10 == 9 else 5)
            outcome = replay.step(daily, np.array([1, 1]), np.array([True, True]), demand)
            cost += outcome[COSTS].sum(axis=1).to_numpy() if day >= 10 else 0
        total[level] = cost
    assert total[0.50][0] < total[0.95][0]
    assert total[0.95][1] < total[0.50][1]


def test_levels_come_from_the_file_by_product_or_from_the_category(tmp_path):
    products = pd.DataFrame({"product_id": ["P1", "P2"], "category": ["pan", "refrescos"]})
    path = tmp_path / "levels.json"
    path.write_text('{"products": {"P1": {"level": 0.5}, "P2": {"level": 0.9}}}')
    assert load_levels(path, products).tolist() == [0.5, 0.9]
    assert load_levels(None, products).tolist() == [0.80, 0.95]
