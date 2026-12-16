"""Benchmark acceptance: the forecaster cannot see the demand it is later scored on."""

import json
import os
from pathlib import Path

import pandas as pd
import pytest

from demand_planner.bench.evaluate import evaluate, select_winner
from demand_planner.bench.forecast import BIGQUERY, forecast
from demand_planner.bench.models import Forecaster
from demand_planner.bench.panel import KEY, WINDOW, load_public
from demand_planner.bench.sandbox import Unavailable, assert_no_billing, bigquery, observed_sales, rejected
from fixtures.bench_chain import bench_chain


@pytest.fixture(scope="module")
def chain(tmp_path_factory):
    path = tmp_path_factory.mktemp("bench-chain")
    bench_chain(path)
    return path


def test_predictor_does_not_read_truth_or_future(chain, tmp_path, monkeypatch):
    """An earlier origin predicts identically while both runs can load later observed sales."""
    public = chain / "generated"
    original_reader = pd.read_parquet
    observed = original_reader(public / "daily.parquet")
    cutoff, later = sorted(pd.read_csv(public / "cuts.csv")["cutoff"].unique())[-2:]
    next_day = pd.Timestamp(cutoff) + pd.Timedelta(days=1)
    future = observed["date"] == next_day
    assert next_day <= pd.Timestamp(later) and future.any()
    series = "seasonal-naive"

    def checked_read(path, *args, **kwargs):
        assert "truth" not in Path(path).parts, "a forecaster attempted to read demand truth"
        return original_reader(path, *args, **kwargs)

    monkeypatch.setattr(pd, "read_parquet", checked_read)
    forecast(public, tmp_path / "before", (series,), {}, weeks=2, cohort_only=True, size=32)
    perturbed = tmp_path / "changed"
    perturbed.mkdir()
    for file in public.glob("*.csv"):
        (perturbed / file.name).write_bytes(file.read_bytes())
    # A one-unit sales correction after the first origin must affect only later predictions.
    observed.loc[future, "units_sold"] += 1
    observed.to_parquet(perturbed / "daily.parquet")
    forecast(perturbed, tmp_path / "after", (series,), {}, weeks=2, cohort_only=True, size=32)
    a, b = (original_reader(tmp_path / branch / series / f"{cutoff}.parquet") for branch in ("before", "after"))
    pd.testing.assert_frame_equal(a, b)
    monkeypatch.undo()
    with pytest.raises(FileNotFoundError, match="demand.parquet"):
        evaluate(public, tmp_path / "missing", tmp_path / "before", tmp_path / "results")


def test_stopped_forecast_resumes_without_redoing_finished_models(chain, tmp_path, monkeypatch):
    """A full run takes hours on a laptop, so a stopped run continues from the models it has not finished."""
    public = chain / "generated"
    models, options = ("seasonal-naive", "manager-last-week"), {"weeks": 2, "cohort_only": True, "size": 8}
    forecast(public, tmp_path / "whole", models, {}, **options)
    predict, calls = Forecaster.predict, []

    def stop_midway(self, panel, i, ids, **kwargs):
        calls.append(self.name)
        if calls.count("manager-last-week") == 3:
            raise KeyboardInterrupt
        return predict(self, panel, i, ids, **kwargs)

    monkeypatch.setattr(Forecaster, "predict", stop_midway)
    stopped = tmp_path / "stopped"
    with pytest.raises(KeyboardInterrupt):
        forecast(public, stopped, models, {}, **options)
    monkeypatch.undo()
    assert not (stopped / "session.json").exists()
    finished = {f.name: f.stat().st_mtime_ns for f in (stopped / "seasonal-naive").iterdir()}
    with pytest.raises(SystemExit, match="other data or options"):
        forecast(public, stopped, models, {}, **{**options, "size": 16}, resume=True)
    forecast(public, stopped, models, {}, **options, resume=True)
    assert {f.name: f.stat().st_mtime_ns for f in (stopped / "seasonal-naive").iterdir()} == finished
    assert (stopped / "session.json").read_text() == (tmp_path / "whole" / "session.json").read_text()
    for model in models:
        files = sorted(f.name for f in (tmp_path / "whole" / model).iterdir())
        assert sorted(f.name for f in (stopped / model).iterdir()) == files
        for name in files:
            expected = pd.read_parquet(tmp_path / "whole" / model / name)
            pd.testing.assert_frame_equal(pd.read_parquet(stopped / model / name), expected)


def test_overlapping_cost_intervals_do_not_choose_winner():
    """The lower point estimate does not settle an overlap in peso costs."""
    costs = {
        "seasonal-naive": {"total_mxn": 27_550.0, "total_ci95": [26_150.0, 29_050.0]},
        "autoets": {"total_mxn": 28_200.0, "total_ci95": [27_350.0, 29_550.0]},
    }
    assert select_winner(costs, complete=True)["winner"] is None


def test_bigquery_upload_is_the_cohorts_observed_sales_in_origin_windows(chain):
    """The sandbox receives the cohort's observed sales from the first origin's window through the last cutoff."""
    public = chain / "generated"
    first, last = sorted(pd.read_csv(public / "cuts.csv")["cutoff"].unique())[-2:]
    panel = load_public(public, last)
    start, end = panel.dates.get_indexer(pd.DatetimeIndex([first, last]))
    cohort = panel.sample(start, 8)
    upload = observed_sales(panel, cohort, start, end)
    daily = pd.read_parquet(public / "daily.parquet", columns=[*KEY, "date", "units_sold"])
    series = panel.series.loc[cohort, KEY].reset_index(drop=True).reset_index(names="series")
    window = daily["date"].between(pd.Timestamp(first) - pd.Timedelta(days=WINDOW - 1), pd.Timestamp(last))
    expected = daily[window].merge(series, on=KEY)[["series", "date", "units_sold"]]
    order = ["series", "date"]
    pd.testing.assert_frame_equal(
        upload.assign(date=pd.to_datetime(upload["date"])).sort_values(order, ignore_index=True),
        expected.rename(columns={"units_sold": "units"}).sort_values(order, ignore_index=True),
        check_dtype=False,
    )


def test_bigquery_stops_unless_billing_is_off():
    """The BigQuery contenders cost US$0: billing on, or an unreadable status, stops before any upload."""
    reading = {
        "billingAccountName": "",
        "billingEnabled": False,
        "name": "projects/demand-sandbox-123456/billingInfo",
        "projectId": "demand-sandbox-123456",
    }
    assert_no_billing(json.dumps(reading))
    billed = {**reading, "billingAccountName": "billingAccounts/012345-6789AB-CDEF01", "billingEnabled": True}
    with pytest.raises(Unavailable, match="billing enabled"):
        assert_no_billing(json.dumps(billed))
    with pytest.raises(Unavailable, match="cannot read"):
        assert_no_billing(json.dumps({"name": reading["name"]}))


def test_bigquery_refusal_after_forecasting_keeps_the_forecasts(chain, tmp_path, monkeypatch):
    """make bench deletes its work folder when a step exits, so a refusal after forecasting must become a status."""
    public, forecasts = chain / "generated", tmp_path / "forecasts"
    forecast(public, forecasts, ("seasonal-naive",), {}, weeks=1, cohort_only=True, size=8)
    reading = {
        "billingAccountName": "billingAccounts/012345-6789AB-CDEF01",
        "billingEnabled": True,
        "name": "projects/demand-sandbox-123456/billingInfo",
        "projectId": "demand-sandbox-123456",
    }
    gcloud = tmp_path / "bin" / "gcloud"
    gcloud.parent.mkdir()
    gcloud.write_text(f"#!/bin/sh\necho '{json.dumps(reading)}'\n")
    gcloud.chmod(0o755)
    monkeypatch.setenv("PATH", f"{gcloud.parent}{os.pathsep}{os.environ['PATH']}")
    statuses = bigquery(public, forecasts, reading["projectId"], "US", BIGQUERY)
    contenders = json.loads((forecasts / "session.json").read_text())["contenders"]
    for model in BIGQUERY:
        assert "billing enabled" in statuses[model] and contenders[model] == statuses[model]
        assert not (forecasts / model).exists()
    assert contenders["seasonal-naive"]["forecast_rows"] > 0 and any((forecasts / "seasonal-naive").iterdir())


class BigQueryBadRequest(Exception):
    """What google-api-core raises for an HTTP 400: a message led by the method and URL, and the API's errors."""

    def __init__(self, message, errors):
        super().__init__(message)
        self.message, self.errors = message, errors


def test_bigquery_rejection_status_keeps_the_services_reason():
    """A refused contender's status, shown in the generated table, carries BigQuery's reason and whole text."""
    text = (
        "Query exceeded resource limits. This query used 28839 CPU seconds but would charge only 10M Analysis bytes. "
        "This exceeds the ratio supported by the on-demand pricing model. Please consider moving this workload to a "
        "capacity-based pricing model, which does not have this limit. 28839 CPU seconds were used, and this query "
        "must use less than 2500 CPU seconds."
    )
    url = (
        "https://bigquery.googleapis.com/bigquery/v2/projects/demand-sandbox-123456/queries/"
        "a82c71b3-d770-4f41-a733-2f7e388e9356?maxResults=0&location=US&prettyPrint=false"
    )
    errors = [{"message": text, "domain": "global", "reason": "billingTierLimitExceeded"}]
    error = BigQueryBadRequest(f"GET {url}: {text}", errors)
    status = rejected(error, "demand-sandbox-123456")
    assert status == f"Not scored: BigQuery rejected the run (billingTierLimitExceeded): {text}"
