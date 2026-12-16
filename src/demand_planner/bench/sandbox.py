"""BigQuery ARIMA_PLUS and AI.FORECAST, run only in a Google Cloud project without billing.

Only the cohort's observed daily sales reach BigQuery, never realized demand, in a temporary dataset that
is deleted before the command returns. The results become ordinary per-origin forecast files.
"""

import io
import json
import subprocess
import sys
import uuid
from pathlib import Path

import numpy as np
import pandas as pd

from .forecast import BIGQUERY, write_origin
from .models import H, finalize
from .panel import QCOLS, WINDOW, Panel, load_public, read_cohort

ARIMA, AI_FORECAST = BIGQUERY
DAY_MS = 86_400_000


class Unavailable(Exception):
    """The project cannot be used without risking a charge or failing later; nothing has been uploaded."""


def assert_no_billing(billing_info: str) -> None:
    """Stop unless the project's billing reading says billing is off, so nothing can be charged."""
    try:
        enabled = json.loads(billing_info)["billingEnabled"]
    except (ValueError, KeyError, TypeError) as error:
        raise Unavailable("cannot read the project's billing status") from error
    if enabled is not False:
        raise Unavailable("the project has billing enabled; BigQuery runs only in a project without billing")


def connect(project: str, location: str):
    """A client once billing reads as off and the local Google credentials refresh."""
    try:
        reading = subprocess.run(
            ["gcloud", "billing", "projects", "describe", project, "--format=json"], capture_output=True, text=True
        )
    except OSError as error:
        raise Unavailable("cannot run gcloud to read the project's billing status") from error
    if reading.returncode != 0:
        print(reading.stderr.strip(), file=sys.stderr)
        raise Unavailable("cannot read the project's billing status")
    assert_no_billing(reading.stdout)

    import google.auth
    from google.auth.exceptions import GoogleAuthError
    from google.auth.transport.requests import Request
    from google.cloud import bigquery as bq

    try:
        credentials, _ = google.auth.default(scopes=["https://www.googleapis.com/auth/bigquery"])
        # Quota and any charge attach to the sandbox, never to a default project saved in the local credentials.
        credentials = credentials.with_quota_project(project)
        credentials.refresh(Request())
    except (GoogleAuthError, OSError) as error:
        print(error, file=sys.stderr)
        raise Unavailable(f"cannot use the local Google credentials ({type(error).__name__})") from error
    return bq.Client(project=project, credentials=credentials, location=location)


def observed_sales(panel: Panel, cohort: np.ndarray, start: int, end: int) -> pd.DataFrame:
    first = max(0, start + 1 - WINDOW)
    values = panel.sold[first : end + 1, cohort]
    day, series = np.nonzero(np.isfinite(values))
    return pd.DataFrame(
        {
            "series": series.astype(np.int64),
            "date": panel.dates[first + day].date,
            "units": values[day, series].astype(np.float64),
        }
    )


def windows(table: str, first: str, last: str) -> str:
    # Every origin sees the trailing window the local univariate models see, ending that evening.
    return (
        f"SELECT s.series, DATE_DIFF(o, DATE '{first}', DAY) AS origin, s.date, s.units FROM `{table}` AS s "
        f"CROSS JOIN UNNEST(GENERATE_DATE_ARRAY(DATE '{first}', DATE '{last}')) AS o "
        f"WHERE s.date BETWEEN DATE_SUB(o, INTERVAL {WINDOW - 1} DAY) AND o"
    )


def quantile_query(source, status: str, first: str) -> str:
    # A central interval at level c spans the (1 - c) / 2 and (1 + c) / 2 quantiles.
    branches = " UNION ALL ".join(
        f"SELECT series, origin, forecast_timestamp, forecast_value, prediction_interval_lower_bound AS lower, "
        f"prediction_interval_upper_bound AS upper, {status} AS status, {level} AS level FROM {source(level / 100)}"
        for level in (60, 80, 90)
    )
    return (
        "SELECT series, origin, "
        f"DATE_DIFF(DATE(forecast_timestamp), DATE_ADD(DATE '{first}', INTERVAL origin DAY), DAY) AS horizon, "
        "MIN(IF(level = 80, lower, NULL)) AS q10, MIN(IF(level = 80, forecast_value, NULL)) AS q50, "
        "MIN(IF(level = 60, upper, NULL)) AS q80, MIN(IF(level = 80, upper, NULL)) AS q90, "
        "MIN(IF(level = 90, upper, NULL)) AS q95, STRING_AGG(DISTINCT NULLIF(status, '')) AS status "
        f"FROM ({branches}) GROUP BY series, origin, horizon"
    )


def arrays(result: pd.DataFrame, origins: int, series: int) -> np.ndarray:
    preds = np.full((origins, series, H, len(QCOLS)), np.nan)
    keep = result["origin"].between(0, origins - 1) & result["series"].between(0, series - 1)
    keep &= result["horizon"].between(1, H)
    rows = result[keep]
    preds[rows["origin"].to_numpy(), rows["series"].to_numpy(), rows["horizon"].to_numpy() - 1] = rows[QCOLS].to_numpy()
    return preds


def rejected(error, project: str) -> str:
    # An HTTP error's message starts with the request method and URL; the API's own reason and text are in errors.
    detail = (getattr(error, "errors", None) or [{}])[0]
    detail = detail if isinstance(detail, dict) else {}
    reason = detail.get("reason") or type(error).__name__
    message = detail.get("message") or str(getattr(error, "message", error))
    message = " ".join(message.split()).replace(project, "the sandbox project")
    return f"Not scored: BigQuery rejected the run ({reason}): {message[:500]}"


def sandbox_forecasts(client, forecasts: Path, panel: Panel, cohort: np.ndarray, start: int, end: int, models) -> dict:
    from google.api_core.exceptions import GoogleAPIError
    from google.auth.exceptions import GoogleAuthError
    from google.cloud import bigquery as bq

    # A dropped connection arrives as OSError and an expired sign-in as GoogleAuthError; both become a status.
    failures = (GoogleAPIError, GoogleAuthError, OSError)
    project = client.project
    first, last = (str(panel.dates[i].date()) for i in (start, end))
    sales = observed_sales(panel, cohort, start, end)
    dataset = f"{project}.demand_planner_bench_{uuid.uuid4().hex[:8]}"
    table, model_id = f"{dataset}.observed_sales", f"{dataset}.arima_plus"
    sources = {
        ARIMA: lambda level: f"ML.FORECAST(MODEL `{model_id}`, STRUCT({H} AS horizon, {level} AS confidence_level))",
        AI_FORECAST: lambda level: (
            f"AI.FORECAST(({windows(table, first, last)}), data_col => 'units', timestamp_col => 'date', "
            f"id_cols => ['series', 'origin'], horizon => {H}, confidence_level => {level}, model => 'TimesFM 2.5')"
        ),
    }
    statuses = {}
    try:
        try:
            temporary = bq.Dataset(dataset)
            temporary.default_table_expiration_ms = DAY_MS
            client.create_dataset(temporary)
            buffer = io.BytesIO()
            sales.to_parquet(buffer, index=False)
            buffer.seek(0)
            config = bq.LoadJobConfig(source_format=bq.SourceFormat.PARQUET, write_disposition="WRITE_EMPTY")
            client.load_table_from_file(buffer, table, job_config=config).result()
            print(f"Uploaded {len(sales):,} observed daily sales of {len(cohort):,} series ({', '.join(sales)})")
        except failures as error:
            statuses = dict.fromkeys(models, rejected(error, project))
        for model in [m for m in models if m not in statuses]:
            try:
                # job_retry=None: a failed statement is reported, never silently started again as a new job.
                if model == ARIMA:
                    client.query(
                        f"CREATE MODEL `{model_id}` OPTIONS(model_type = 'ARIMA_PLUS', "
                        "time_series_timestamp_col = 'date', time_series_data_col = 'units', "
                        f"time_series_id_col = ['series', 'origin'], data_frequency = 'DAILY', horizon = {H}, "
                        f"decompose_time_series = FALSE) AS {windows(table, first, last)}",
                        job_retry=None,
                    ).result()
                status = "ai_forecast_status" if model == AI_FORECAST else "CAST(NULL AS STRING)"
                job = client.query(quantile_query(sources[model], status, first), job_retry=None)
                result = job.to_arrow(create_bqstorage_client=False).to_pandas()
            except failures as error:
                statuses[model] = rejected(error, project)
                continue
            preds = arrays(result, end - start + 1, len(cohort))
            missing = int((~np.isfinite(preds).all(axis=(2, 3))).sum())
            if missing:
                notes = sorted(set(result["status"].dropna()))[:1]
                statuses[model] = (
                    f"Not scored: BigQuery returned no complete forecast for {missing:,} of "
                    f"{preds.shape[0] * preds.shape[1]:,} series-origins. {' '.join(notes)}".rstrip()
                )
                continue
            (forecasts / model).mkdir()
            rows = 0
            for j, i in enumerate(range(start, end + 1)):
                daily = finalize(preds[j], len(cohort), f"{model} at {panel.dates[i].date()}")
                rows += write_origin(forecasts / model, panel, cohort, i, daily)
            statuses[model] = {"forecast_rows": rows}
            print(f"{model}: {rows:,} forecast rows on {end - start + 1} origins", flush=True)
    finally:
        try:
            client.delete_dataset(dataset, delete_contents=True, not_found_ok=True)
        except failures as error:
            print(
                f"Could not delete {dataset} ({error}); delete it with: bq rm -r -f -d {dataset.replace('.', ':', 1)}",
                file=sys.stderr,
            )
    return statuses


def bigquery(public: Path, forecasts: Path, project: str, location: str, models: tuple[str, ...]) -> dict:
    """Add the BigQuery contenders to a finished forecast folder; a refusal becomes their status, never an exit."""
    for model in models:
        if (forecasts / model).exists():
            raise SystemExit(f"{forecasts / model} already exists")
    session_file = forecasts / "session.json"
    session = json.loads(session_file.read_text())
    cutoffs = pd.DatetimeIndex(session["cutoffs"])
    panel = load_public(public, str(cutoffs[-1].date()))
    _, cohort = read_cohort(forecasts, panel, session["cohort_size"])
    start, end = panel.dates.get_indexer(cutoffs[[0, -1]])
    try:
        statuses = sandbox_forecasts(connect(project, location), forecasts, panel, cohort, start, end, models)
    except Unavailable as error:
        statuses = dict.fromkeys(models, f"Not run: {error}.")
    session["contenders"].update(statuses)
    session_file.write_text(json.dumps(session, indent=2, sort_keys=True) + "\n")
    return statuses
