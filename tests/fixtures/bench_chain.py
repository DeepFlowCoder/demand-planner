"""Generate a short CI slice of the actual fictitious chain on its tracked trade areas."""

import sys
from pathlib import Path

from demand_planner.data.generate import build, load_areas, write
from demand_planner.data.simulate import Config


def bench_chain(path: Path) -> None:
    cfg = Config(start="2026-04-01", end="2026-07-20")
    stores, provenance = load_areas()
    stores = stores[stores["opened"] <= cfg.start].drop_duplicates("alcaldia")
    write(build(cfg, stores), cfg, path / "generated", path / "truth", path / "MANIFEST.json", provenance=provenance)


if __name__ == "__main__":
    bench_chain(Path(sys.argv[1]))
