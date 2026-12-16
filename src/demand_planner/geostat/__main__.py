"""Geostatistics of the fictitious chain: python -m demand_planner.geostat {new-stores|recovery|spatial|sites|web}."""

import argparse
import json
from pathlib import Path

from .frames import load_chain

GEO = Path("geo")
WEB = GEO / "web"


def write(path: Path, record: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(record, indent=2, sort_keys=True, allow_nan=False) + "\n")
    print(f"wrote {path}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["new-stores", "recovery", "spatial", "sites", "web"])
    parser.add_argument("--public", type=Path, default=Path("data/generated"))
    parser.add_argument("--truth", type=Path, default=Path("data/truth"))
    parser.add_argument("--output", type=Path, default=Path("results"))
    args = parser.parse_args()
    if args.command == "web":
        from .web import attach

        attach(WEB, args.output / "spatial.json", args.output / "new_stores.json", GEO / "trade_areas.csv")
        return
    chain = load_chain(args.public, args.truth)
    if args.command == "new-stores":
        from .new_stores import run

        write(args.output / "new_stores.json", run(chain))
    elif args.command == "sites":
        import pandas as pd

        from .sites import chain_rates, margin_per_unit, run

        candidates = pd.read_csv(GEO / "sites_candidates.csv", dtype={"cvegeo_ageb": str})
        daily = pd.read_parquet(args.public / "daily.parquet", columns=["product_id", "units_sold"])
        rates = chain_rates(pd.read_csv(args.truth / "product_rates.csv"), chain.products)
        record, scores = run(chain, candidates, margin_per_unit(chain.products, daily), rates)
        write(args.output / "sites.json", record)
        scores.to_csv(GEO / "sites_scores.csv", index=False)
        print(f"wrote {GEO / 'sites_scores.csv'}")
    elif args.command == "recovery":
        from .recovery import run

        write(args.output / "recovery.json", run(chain))
    else:
        from .spatial import run

        record = run(args.public, args.truth, chain, WEB / "areas.geojson", WEB / "alcaldias.geojson")
        write(args.output / "spatial.json", record)


if __name__ == "__main__":
    main()
