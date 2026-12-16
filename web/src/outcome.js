// Scores an order on the window it covers. Same formula as window_cost in src/demand_planner/tool/engine.py;
// tests/fixtures/outcome_cases.json is read by both.
export function windowCost({ supply, units, demand, horizon, margin, unitCost, life }) {
  const available = supply + units;
  const sold = Math.min(demand, available);
  const lost = demand - sold;
  const leftover = available - sold;
  const wasteShare = Math.min(1, horizon / life);
  return { sold, lost, leftover, cost: lost * margin + leftover * unitCost * wasteShare };
}
