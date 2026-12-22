"""Persist daily forecasts without mounting a scoring data directory."""

import json
from pathlib import Path

import numpy as np
import pandas as pd

from .models import CORE, FOUNDATION, Forecaster
from .panel import KEY, QCOLS, SAMPLE, Panel, load_public, read_cohort

BIGQUERY = ("bigquery-arima-plus", "bigquery-ai-forecast")
BIGQUERY_OFFLINE = "Not run by the offline benchmark; no sandbox result supplied."


def write_origin(model_dir: Path, panel: Panel, cohort: np.ndarray, i: int, preds: np.ndarray) -> int:
    """Rows stop at each series' protection horizon: the days the replay reads from this origin."""
    date = panel.dates[i]
    horizon = panel.horizons[date.day_of_week, cohort]
    ix, day = np.where(np.arange(preds.shape[1]) < horizon[:, None])
    keys = panel.series.loc[cohort[ix], KEY].reset_index(drop=True)
    frame = keys.assign(horizon=(day + 1).astype(np.int8), date=date + pd.to_timedelta(day + 1, unit="D"))
    frame[QCOLS] = preds[ix, day]
    frame.to_parquet(model_dir / f"{date.date()}.parquet", index=False)
    return len(frame)


def forecast(
    public: Path,
    output: Path,
    models: tuple[str, ...],
    checkpoints: dict[str, Path],
    *,
    weeks: int | None = None,
    cohort_only: bool = False,
    size: int = SAMPLE,
    last_cutoff: str | None = None,
    resume: bool = False,
    jobs: int = 1,
) -> None:
    """Each finished model is recorded in progress.json, so resume continues a stopped run with the same options."""
    for name, path in checkpoints.items():
        if name in models:
            for filename in ("config.json", "model.safetensors"):
                file = path / filename
                if not file.is_file() or file.stat().st_size == 0:
                    raise ValueError(f"{name} requires a non-empty local {file}")
    panel = load_public(public, last_cutoff)
    cuts = panel.cuts[-weeks:] if weeks else panel.cuts
    start, end = panel.dates.get_indexer(cuts[[0, -1]])
    cohort = panel.sample(start, size)
    if len(cohort) == 0:
        raise ValueError("no series with sufficient history at the first cut")
    session = {
        "cutoffs": [str(c.date()) for c in cuts],
        "cohort_size": len(cohort),
        "lightgbm_trains_on_full_panel": not cohort_only,
        "contenders": {},
    }
    progress = output / "progress.json"
    if resume:
        if not progress.is_file():
            raise SystemExit(f"{output} has no recorded progress to resume")
        recorded = json.loads(progress.read_text())
        finished = recorded.pop("contenders")
        same = recorded == {k: v for k, v in session.items() if k != "contenders"}
        if not same or not np.array_equal(read_cohort(output, panel, len(cohort))[1], cohort):
            raise SystemExit(f"{output} holds a run with other data or options; resume it with the same ones")
        session["contenders"] = finished
    else:
        output.mkdir(parents=True)
        panel.series.loc[cohort, KEY].to_csv(output / "cohort.csv", index=False)
    statuses = dict.fromkeys((*CORE, *FOUNDATION), "Not selected.")
    statuses.update(dict.fromkeys(BIGQUERY, BIGQUERY_OFFLINE))
    for model in models:
        if model in session["contenders"]:
            print(f"{model}: kept from the stopped run", flush=True)
            continue
        checkpoint = checkpoints.get(model)
        if model in FOUNDATION and checkpoint is None:
            statuses[model] = "Not run: local checkpoint not provided."
            continue
        runner = Forecaster(model, checkpoint, jobs)
        model_dir = output / model
        # A model stopped midway starts over: it writes every origin file again, with the same names.
        model_dir.mkdir(exist_ok=resume)
        rows = 0
        for i in range(start, end + 1):
            rows += write_origin(model_dir, panel, cohort, i, runner.predict(panel, i, cohort, cohort_only=cohort_only))
        session["contenders"][model] = {"forecast_rows": rows}
        # Replaced whole, so a stop while writing never leaves a half-written record.
        progress.with_suffix(".tmp").write_text(json.dumps(session, indent=2, sort_keys=True) + "\n")
        progress.with_suffix(".tmp").replace(progress)
        print(f"{model}: {rows:,} forecast rows on {end - start + 1} origins", flush=True)
    session["contenders"] = {**statuses, **session["contenders"]}
    (output / "session.json").write_text(json.dumps(session, indent=2, sort_keys=True) + "\n")
