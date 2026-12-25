"""Benchmark acceptance: the forecaster cannot see the demand it is later scored on."""

import json
import os
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from demand_planner.bench.evaluate import carried_rows, cluster_interval, evaluate, paired_differences, select_winner
from demand_planner.bench.forecast import BIGQUERY, forecast
from demand_planner.bench.models import Forecaster, uncensor
from demand_planner.bench.panel import KEY, WINDOW, load_public
from demand_planner.bench.sandbox import Unavailable, assert_no_billing, bigquery, observed_sales, rejected
from demand_planner.bench.whatif import extra_delivery_days, reallocate_capacity, whatif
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


def store_costs(base: np.ndarray, savings: np.ndarray) -> pd.DataFrame:
    """Two contenders on one chain of stores: a store's cost differs a lot between stores, little between contenders."""
    return pd.DataFrame({"steady": base, "rival": base + savings})


# Stores of very different size, as in the chain: the shared store effect is what the marginal intervals cannot cancel.
BASE = np.array([4_800, 9_100, 15_400, 22_000, 31_500, 6_300, 12_700, 27_900, 38_800, 18_200] * 9, dtype=float)
DRAWS = np.random.default_rng(20261204).integers(len(BASE), size=(2000, len(BASE)))


def test_paired_interval_names_a_winner_while_marginal_intervals_overlap():
    """The decision rule of docs/decisions/006: the paired interval of the difference decides, not the marginals."""
    costs = store_costs(BASE, np.tile([210.0, 260.0, 180.0, 240.0, 300.0], 18))
    totals = {name: cluster_interval(costs[name].to_numpy(), DRAWS) for name in costs}
    assert totals["steady"][1] > totals["rival"][0], "the marginal intervals overlap"
    pairs = paired_differences(costs, DRAWS)
    assert [(p["cheaper"], p["other"], p["stores_cheaper"], p["separated"]) for p in pairs] == [
        ("steady", "rival", 90, True)
    ]
    assert pairs[0]["saving_mxn"] == pytest.approx(-(-costs["rival"] + costs["steady"]).sum())
    assert pairs[0]["saving_ci95"][0] > 0
    assert select_winner(pairs, complete=True)["winner"] == "steady"


def test_paired_interval_that_spans_zero_names_no_winner():
    """A lower total is not a win when the stores disagree about which contender is cheaper."""
    costs = store_costs(BASE, np.tile([-400.0, 350.0, -300.0, 420.0, -250.0, 90.0], 15))
    pairs = paired_differences(costs, DRAWS)
    assert pairs[0]["cheaper"] == "rival" and pairs[0]["saving_mxn"] > 0
    assert pairs[0]["saving_ci95"][0] < 0 < pairs[0]["saving_ci95"][1]
    decision = select_winner(pairs, complete=True)
    assert decision["winner"] is None and "spans zero" in decision["reason"]


def test_a_partial_comparison_names_no_winner_whatever_the_intervals_say():
    costs = store_costs(BASE, np.tile([210.0, 260.0], 45))
    assert select_winner(paired_differences(costs, DRAWS), complete=False)["winner"] is None


def test_stockout_days_take_the_median_of_that_weekdays_other_days():
    """Sundays stock out 21.8% of the time against 4.5 to 6.4% on weekdays, so a Sunday's sales understate demand."""
    start = pd.Timestamp("2026-10-05")  # a Monday; the window ends on Sunday 2026-11-01
    days = pd.date_range(start, periods=28)
    sold = np.array([[3.0] * 28, [5.0] * 28])
    sold[0, days.day_of_week == 6] = [9, 11, 10, 2]
    sold[1, days.day_of_week == 6] = [8, 8, 8, 2]
    out = np.zeros_like(sold, dtype=bool)
    out[0, -1] = out[1, -1] = True
    out[1, 6] = out[1, 13] = out[1, 20] = True
    clean = uncensor(sold, out)
    assert clean[0, -1] == 10.0  # the median of 9, 11 and 10
    assert clean[1, -1] == 2.0  # every Sunday stocked out: the observed sale stays
    assert (clean[:, days.day_of_week != 6] == sold[:, days.day_of_week != 6]).all()
    assert (clean[0, :-1] == sold[0, :-1]).all()


def test_stockout_aware_contender_differs_from_the_plain_one_only_on_series_with_a_stockout(chain, tmp_path):
    """The two contenders share every number except the days a stockout censored."""
    public = chain / "generated"
    options = {"weeks": 2, "cohort_only": True, "size": 64}
    forecast(public, tmp_path / "out", ("seasonal-naive", "stockout-aware-naive"), {}, **options)
    cutoff = sorted(pd.read_csv(public / "cuts.csv")["cutoff"].unique())[-1]
    plain, aware = (
        pd.read_parquet(tmp_path / "out" / name / f"{cutoff}.parquet")
        for name in ("seasonal-naive", "stockout-aware-naive")
    )
    panel = load_public(public, cutoff)
    flagged = panel.stockout[-28:].any(axis=0)
    stocked_out = pd.MultiIndex.from_frame(panel.series[KEY][flagged])
    rows = pd.MultiIndex.from_frame(plain[KEY])
    assert not rows.isin(stocked_out).all() and rows.isin(stocked_out).any()
    assert (aware["q50"][~rows.isin(stocked_out)] == plain["q50"][~rows.isin(stocked_out)]).all()
    assert (aware["q50"] != plain["q50"]).any()


def test_uncensored_lightgbm_forecasts_more_than_the_plain_one_where_stockouts_cut_sales(chain, tmp_path):
    """Decision 008: trained on sales with stockout days raised, LightGBM no longer learns the shelf as demand."""
    public = chain / "generated"
    options = {"weeks": 2, "cohort_only": True, "size": 64}
    models = ("lightgbm", "lightgbm-uncensored", "lightgbm-poisson")
    forecast(public, tmp_path / "out", models, {}, **options)
    cutoff = sorted(pd.read_csv(public / "cuts.csv")["cutoff"].unique())[-1]
    plain, median, poisson = (
        pd.read_parquet(tmp_path / "out" / name / f"{cutoff}.parquet")["q50"].to_numpy() for name in models
    )
    assert median.mean() > plain.mean() and poisson.mean() > plain.mean()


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


def test_a_carried_bigquery_row_must_come_from_the_same_window_and_only_bigquery_rows_carry(tmp_path):
    """A carried row keeps only BigQuery totals, and only from a run over the same cutoffs and cohort."""
    window = {"first_cutoff": "2026-06-01", "last_cutoff": "2026-11-23", "cohort_series": 1000, "cohort_stores": 94}
    earlier = {
        **window,
        "contenders": {"bigquery-arima-plus": "x", "timesfm-2.5": "y"},
        "costs": {"bigquery-arima-plus": {"total_mxn": 599931.83}, "timesfm-2.5": {"total_mxn": 587842.0}},
    }
    path = tmp_path / "old.json"
    path.write_text(json.dumps(earlier))
    unscored = {"bigquery-arima-plus": "Not run.", "timesfm-2.5": "Not run."}
    statuses, rows = carried_rows(unscored, path, {}, window)
    assert list(rows) == ["bigquery-arima-plus"] and rows["bigquery-arima-plus"]["rerun"] is False
    assert statuses["timesfm-2.5"] == "Not run."
    with pytest.raises(ValueError, match="cohort_series"):
        carried_rows(unscored, path, {}, {**window, "cohort_series": 64})


def test_added_delivery_day_splits_the_longest_gap_of_each_supplier(chain):
    """The captain asked for one more delivery day for REF (Mon Wed Fri), BOT (Tue Thu Sat) and ALM (Mon Thu)."""
    suppliers = pd.read_csv(chain / "generated" / "suppliers.csv").set_index("supplier_id")["delivery_days"]
    days = {s: tuple(map(int, text.split())) for s, text in suppliers.items()}
    # Monday is 0: REF gains Saturday, BOT Sunday, ALM Saturday; the daily suppliers keep every day.
    assert extra_delivery_days(days) == {
        "PAN": (0, 1, 2, 3, 4, 5, 6),
        "LAC": (0, 1, 2, 3, 4, 5, 6),
        "REF": (0, 2, 4, 5),
        "BOT": (1, 3, 5, 6),
        "ALM": (0, 3, 5),
    }


def test_reallocated_shelf_keeps_each_stores_total_and_follows_the_weight():
    """Same total space per store: more cases go where margin times demand is larger, never past the old total."""
    products = pd.DataFrame(
        {
            "shelf_capacity_units": [12, 12, 12, 30],
            "case_size": [6, 6, 6, 10],
            "store_id": [1, 1, 1, 2],
        }
    )
    capacity = reallocate_capacity(products, products["store_id"].to_numpy(), np.array([8.0, 1.0, 1.0, 1.0]))
    assert capacity[:3].tolist() == [24, 6, 6] and capacity[3] == 30
    assert capacity[:3].sum() <= 36


def test_whatif_replays_the_leaderboard_baseline_and_separates_a_larger_shelf(chain, tmp_path):
    """Each what-if scores the leaderboard's own replay: the baseline must equal the leaderboard to the peso."""
    public, truth, model = chain / "generated", chain / "truth", "seasonal-naive"
    forecast(public, tmp_path / "forecasts", (model,), {}, weeks=3, cohort_only=True, size=64)
    board = evaluate(public, truth, tmp_path / "forecasts", tmp_path / "results")
    record = whatif(
        public, truth, tmp_path / "forecasts", tmp_path / "whatif.json", tmp_path / "results/leaderboard.json", model
    )
    for name, row in (("perfect-demand", board["perfect_demand"]), (model, board["costs"][model])):
        assert record["results"][name]["baseline"]["total_mxn"] == pytest.approx(row["total_mxn"], rel=1e-9)
    bigger = record["results"]["perfect-demand"]["capacity-x1.5"]
    assert bigger["saving_mxn"] >= 0 and bigger["stores_cheaper"] <= bigger["stores"]
    assert bigger["verdict"] in ("helps", "hurts", "not separable from no change")
    assert record["added_delivery_days"] == {"REF": [5], "BOT": [6], "ALM": [5]}
    assert json.loads((tmp_path / "whatif.json").read_text()) == record
