"""The pilot's statistics: who is in which arm, what the pilot estimates and what the twin worlds show it should be.

Everything here is a pure function of arrays, so the nightly run (`live.py`) and the tests read the same rules.
Store is the unit of resampling throughout: a store's days are not independent of each other.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

PILOT_SEED = 20261222  # fixes the arms and the bootstrap draws; never derived from the chain's seed
DRAWS = 2000
PILOT, CONTROL = "pilot", "control"


def assign_arms(stores: pd.DataFrame, volume: pd.Series, seed: int = PILOT_SEED) -> pd.Series:
    """Arm of every store: stratified by zone (alcaldía) and size (volume above or below the chain's median).

    Inside a stratum the stores are shuffled and dealt alternately starting with whichever arm has fewer stores so
    far, so every stratum splits within one store and the arms never differ by more than one. The result depends
    only on the store ids, their zone and volume and the seed, never on the order of the rows.
    """
    table = pd.DataFrame(
        {"zone": stores.set_index("store_id")["alcaldia"], "volume": volume.reindex(stores["store_id"])}
    ).sort_index()
    table["size"] = np.where(table["volume"] >= table["volume"].median(), "grande", "chica")
    rng = np.random.default_rng(seed)
    arm = pd.Series(index=table.index, dtype=object)
    counts = {PILOT: 0, CONTROL: 0}
    for _, group in table.groupby(["zone", "size"], sort=True):
        ids = group.index.to_numpy()[rng.permutation(len(group))]
        coin = bool(rng.integers(2))
        # The arm with fewer stores so far deals first; the coin only breaks a tie, so no stratum tilts the arms.
        if counts[PILOT] != counts[CONTROL]:
            first = PILOT if counts[PILOT] < counts[CONTROL] else CONTROL
        else:
            first = PILOT if coin else CONTROL
        other = CONTROL if first == PILOT else PILOT
        for i, store in enumerate(ids):
            chosen = first if i % 2 == 0 else other
            arm[store] = chosen
            counts[chosen] += 1
    return arm.reindex(stores["store_id"])


def interval(samples: np.ndarray) -> list[float]:
    low, high = np.quantile(samples, [0.025, 0.975])
    return [float(low), float(high)]


def draws(n: int, count: int = DRAWS, seed: int = PILOT_SEED) -> np.ndarray:
    """`count` resamples of `n` stores. The same seed gives the same draws, so every difference is paired."""
    return np.random.default_rng(seed).integers(n, size=(count, n))


def difference_in_differences(pre: np.ndarray, post: np.ndarray, pilot: np.ndarray) -> dict:
    """Pilot's change from before to after minus the control's, in pesos per store per day.

    `pre` and `post` hold each store's mean cost per day; `pilot` marks the pilot stores. The interval resamples
    stores inside each arm, because the arms are the two groups the assignment drew.
    """
    change = post - pre
    treated, control = change[pilot], change[~pilot]
    point = float(treated.mean() - control.mean())
    rng = np.random.default_rng(PILOT_SEED)
    t = treated[rng.integers(len(treated), size=(DRAWS, len(treated)))].mean(axis=1)
    c = control[rng.integers(len(control), size=(DRAWS, len(control)))].mean(axis=1)
    return {
        "mxn_per_store_day": point,
        "ci95": interval(t - c),
        "pilot_change": float(treated.mean()),
        "control_change": float(control.mean()),
    }


def twin_saving(manager: np.ndarray, engine: np.ndarray, subset: np.ndarray) -> dict:
    """What the engine truly saves per store per day, from the same stores run under both rules.

    The two worlds share every day's demand, so each store's difference is exact; the interval only reflects which
    stores are in the subset.
    """
    saving = (manager - engine)[subset]
    resamples = saving[draws(len(saving))].mean(axis=1)
    return {
        "mxn_per_store_day": float(saving.mean()),
        "ci95": interval(resamples),
        "stores": int(len(saving)),
        "stores_cheaper": int((saving > 0).sum()),
    }


def choose_champion(
    losses: dict[str, np.ndarray], current: str, graded_days: int = 0, min_days: int = 0
) -> tuple[str, list[dict]]:
    """Keep `current` unless a challenger's loss is lower with a paired 95% interval that excludes zero.

    `losses` maps each forecaster to its summed loss per store over every graded day. Among challengers that clear
    the bar the one with the lowest total takes over; ties go to the earlier name. Before `min_days` days have been
    graded nobody takes over, though the comparison is still returned.
    """
    n = len(losses[current])
    index = draws(n)
    rows = []
    for name in sorted(losses):
        if name == current:
            continue
        saving = losses[current] - losses[name]
        low, high = interval(saving[index].sum(axis=1))
        rows.append(
            {
                "challenger": name,
                "saving": float(saving.sum()),
                "ci95": [low, high],
                "stores_better": int((saving > 0).sum()),
                "wins": bool(low > 0),
            }
        )
    winners = [r for r in rows if r["wins"]]
    if not winners or graded_days < min_days:
        return current, rows
    best = min(winners, key=lambda r: (-r["saving"], r["challenger"]))
    return best["challenger"], rows
