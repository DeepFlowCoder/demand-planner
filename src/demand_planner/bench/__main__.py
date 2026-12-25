"""Repeatable two-stage benchmark for the fictitious convenience-store chain."""

import argparse
from pathlib import Path

from .evaluate import evaluate
from .forecast import BIGQUERY, forecast
from .models import CORE, FOUNDATION, UNCENSORED
from .panel import SAMPLE
from .reporting import SECTIONS, render, track
from .sandbox import Unavailable, bigquery, connect
from .whatif import whatif


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    predict = commands.add_parser("forecast", help="fit and forecast from observed sales only")
    predict.add_argument("--public", type=Path, default=Path("data/generated"))
    predict.add_argument("--output", required=True, type=Path)
    predict.add_argument("--models", nargs="+", choices=(*CORE, *FOUNDATION, *UNCENSORED), default=[*CORE, *FOUNDATION])
    predict.add_argument("--chronos", type=Path)
    predict.add_argument("--timesfm", type=Path)
    predict.add_argument("--weeks", type=int)
    predict.add_argument("--size", type=int, default=SAMPLE)
    predict.add_argument("--cohort-only", action="store_true")
    predict.add_argument("--through", help="last allowed cutoff, as YYYY-MM-DD")
    predict.add_argument("--jobs", type=int, default=1, help="processes for AutoETS; forecasts do not depend on it")
    predict.add_argument("--resume", action="store_true", help="continue a stopped run with the same options")
    cloud = commands.add_parser("bigquery", help="add BigQuery forecasts from a Google Cloud project without billing")
    cloud.add_argument("--public", type=Path, default=Path("data/generated"))
    cloud.add_argument("--forecasts", type=Path)
    cloud.add_argument("--project", required=True)
    cloud.add_argument("--location", default="US")
    cloud.add_argument("--models", nargs="+", choices=BIGQUERY, default=list(BIGQUERY))
    cloud.add_argument("--check", action="store_true", help="only confirm billing is off and the credentials work")
    score = commands.add_parser("evaluate", help="reveal demand and replay orders")
    score.add_argument("--public", type=Path, default=Path("data/generated"))
    score.add_argument("--truth", type=Path, default=Path("data/truth"))
    score.add_argument("--forecasts", required=True, type=Path)
    score.add_argument("--output", type=Path, default=Path("results"))
    score.add_argument("--carry", type=Path, help="earlier leaderboard whose sandbox rows are kept, marked not rerun")
    score.add_argument("--mlflow-db", type=Path)
    shelf = commands.add_parser("whatif", help="replay shelf, delivery and capacity what-ifs on stored forecasts")
    shelf.add_argument("--public", type=Path, default=Path("data/generated"))
    shelf.add_argument("--truth", type=Path, default=Path("data/truth"))
    shelf.add_argument("--forecasts", required=True, type=Path)
    shelf.add_argument("--leaderboard", type=Path, default=Path("results/leaderboard.json"))
    shelf.add_argument("--forecaster", default="lightgbm", choices=(*CORE, *FOUNDATION))
    shelf.add_argument("--output", type=Path, default=Path("results/whatif.json"))
    markdown = commands.add_parser("render", help="generate the README table from the current leaderboard")
    markdown.add_argument("--leaderboard", type=Path, default=Path("results/leaderboard.json"))
    markdown.add_argument("--readme", type=Path)
    markdown.add_argument("--section", choices=SECTIONS, default="bench")
    args = parser.parse_args()
    if args.command == "forecast":
        if args.size < 1 or args.size > SAMPLE or (args.weeks is not None and args.weeks < 1):
            parser.error("size must be 1 to 1000 and weeks must be positive")
        checkpoints = {k: v for k, v in zip(FOUNDATION, (args.chronos, args.timesfm), strict=True) if v is not None}
        forecast(
            args.public,
            args.output,
            tuple(dict.fromkeys(args.models)),
            checkpoints,
            weeks=args.weeks,
            cohort_only=args.cohort_only,
            size=args.size,
            last_cutoff=args.through,
            resume=args.resume,
            jobs=args.jobs,
        )
    elif args.command == "bigquery" and args.check:
        try:
            connect(args.project, args.location)
        except Unavailable as error:
            raise SystemExit(f"BigQuery sandbox unavailable: {error}.") from error
        print("BigQuery sandbox ready: billing is off and the credentials work.")
    elif args.command == "bigquery":
        if args.forecasts is None:
            parser.error("bigquery needs --forecasts unless --check")
        bigquery(args.public, args.forecasts, args.project, args.location, tuple(dict.fromkeys(args.models)))
    elif args.command == "evaluate":
        record = evaluate(args.public, args.truth, args.forecasts, args.output, args.carry)
        print(f"Scored {len(record['by_cut'])} model-cut results. {record['decision']['reason']}")
        if args.mlflow_db is not None:
            track(args.output / "leaderboard.json", args.mlflow_db)
    elif args.command == "whatif":
        record = whatif(args.public, args.truth, args.forecasts, args.output, args.leaderboard, args.forecaster)
        print(f"Wrote {args.output}: {len(record['scenarios']) - 1} what-ifs on {len(record['results'])} forecasts.")
    else:
        render(args.leaderboard, args.readme, args.section)


if __name__ == "__main__":
    main()
