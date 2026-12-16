"""Forecast adapters. No adapter takes a data path or any realized target."""

from pathlib import Path

import numpy as np
import pandas as pd

from demand_planner.data.calendar import event_flags

from .panel import QCOLS, QUANTILES, Panel

H = 7
GLOBAL_WINDOW = 371  # include the previous occurrence of annual events before forecasting them again
CORE = ("seasonal-naive", "manager-last-week", "autoets", "lightgbm")
FOUNDATION = ("chronos-2", "timesfm-2.5")


def training_frame(values: np.ndarray, ids: np.ndarray, cutoff: pd.Timestamp) -> pd.DataFrame:
    dates = pd.date_range(end=cutoff, periods=values.shape[1])
    return pd.DataFrame({"unique_id": np.repeat(ids, len(dates)), "ds": np.tile(dates, len(ids)), "y": values.ravel()})


def last_week(values: np.ndarray, calibrated: bool) -> np.ndarray:
    point = values[:, -7:, None]
    if not calibrated:
        return np.broadcast_to(point, (*point.shape[:2], len(QUANTILES)))
    residuals = values[:, -21:] - values[:, -28:-7]
    offsets = np.quantile(residuals, QUANTILES, axis=1).T
    # Both baselines have the manager's same-weekday point; only this one models uncertainty.
    offsets[:, 1] = 0
    offsets[:, 0] = np.minimum(0, offsets[:, 0])
    offsets[:, 2:] = np.maximum(0, offsets[:, 2:])
    return point + offsets[:, None, :]


def autoets(values: np.ndarray, ids: np.ndarray, cutoff: pd.Timestamp) -> np.ndarray:
    from statsforecast import StatsForecast
    from statsforecast.models import AutoETS

    history = training_frame(values, ids, cutoff).dropna()
    model = StatsForecast(models=[AutoETS(season_length=7)], freq="D", n_jobs=1)
    predictions = model.forecast(df=history, h=H, level=[60, 80, 90]).sort_values(["unique_id", "ds"])
    columns = ["AutoETS-lo-80", "AutoETS", "AutoETS-hi-60", "AutoETS-hi-80", "AutoETS-hi-90"]
    return predictions[columns].to_numpy().reshape(len(ids), H, len(QUANTILES))


def _calendar(frame: pd.DataFrame, first: pd.Timestamp, last: pd.Timestamp) -> pd.DataFrame:
    features = event_flags(pd.date_range(first, last, name="ds")).reset_index()
    return frame.merge(features, on="ds", how="left", validate="many_to_one")


class GlobalLightGBM:
    def __init__(self) -> None:
        self.model = None
        self.last_fit = None

    def __call__(self, panel: Panel, i: int, ids: np.ndarray, cohort_only: bool) -> np.ndarray:
        from lightgbm import LGBMRegressor
        from mlforecast import MLForecast

        cutoff = panel.dates[i]
        last = cutoff + pd.Timedelta(days=H)
        # Refit weekly; predictions use only the cohort's most recent observations.
        if self.last_fit is None or (cutoff - self.last_fit).days >= 7:
            train_ids = ids if cohort_only else np.flatnonzero(panel.eligible(i))
            df = training_frame(panel.observed(i, train_ids, GLOBAL_WINDOW), train_ids, cutoff).dropna()
            history = _calendar(df, df["ds"].min(), cutoff)
            self.model = MLForecast(
                models={
                    col: LGBMRegressor(
                        objective="quantile",
                        alpha=q,
                        n_estimators=50,
                        num_leaves=23,
                        min_child_samples=20,
                        n_jobs=1,
                        deterministic=True,
                        force_col_wise=True,
                        verbosity=-1,
                        random_state=20261204,
                    )
                    for col, q in zip(QCOLS, QUANTILES, strict=True)
                },
                freq="D",
                lags=[H, 2 * H, 3 * H],  # No quantile can feed its own prediction back within the horizon.
                date_features=["dayofweek", "month"],
                num_threads=1,
            )
            self.model.fit(history, static_features=[], keep_last_n=3 * H)
            self.last_fit = cutoff
        df = training_frame(panel.observed(i, ids, 3 * H), ids, cutoff)
        history = _calendar(df, df["ds"].min(), cutoff)
        future_dates = pd.date_range(cutoff + pd.Timedelta(days=1), last)
        future = pd.DataFrame({"unique_id": np.repeat(ids, H), "ds": np.tile(future_dates, len(ids))})
        result = self.model.predict(H, new_df=history, X_df=_calendar(future, cutoff + pd.Timedelta(days=1), last))
        return result.sort_values(["unique_id", "ds"])[QCOLS].to_numpy().reshape(len(ids), H, len(QUANTILES))


class LocalFoundation:
    def __init__(self, name: str, checkpoint: Path) -> None:
        import torch

        self.name = name
        torch.set_num_threads(2)
        if name == "chronos-2":
            from chronos import Chronos2Pipeline

            self.model = Chronos2Pipeline.from_pretrained(
                str(checkpoint.resolve(strict=True)), device_map="cpu", local_files_only=True
            )
        else:
            import timesfm

            # A Hugging Face snapshot folder links its files into blobs/; TimesFM must load the folder itself.
            self.model = timesfm.TimesFM_2p5_200M_torch.from_pretrained(
                str(checkpoint), torch_compile=False, local_files_only=True
            )
            self.model.compile(
                timesfm.ForecastConfig(
                    max_context=128,
                    max_horizon=H,
                    normalize_inputs=True,
                    use_continuous_quantile_head=True,
                    fix_quantile_crossing=True,
                    per_core_batch_size=16,
                )
            )

    def __call__(self, values: np.ndarray) -> np.ndarray:
        inputs = [row[np.isfinite(row)] for row in values]
        if self.name == "chronos-2":
            quantiles, _ = self.model.predict_quantiles(
                inputs, prediction_length=H, quantile_levels=list(QUANTILES), batch_size=32, context_length=128
            )
            return np.concatenate([q.numpy() for q in quantiles], axis=0)
        _, preds = self.model.forecast(horizon=H, inputs=inputs)
        # TimesFM emits 0.1 through 0.9 after the point forecast; extrapolation is not a native p95.
        q95 = np.maximum(preds[..., 9], 1.5 * preds[..., 9] - 0.5 * preds[..., 8])
        return np.concatenate([preds[..., [1, 5, 8, 9]], q95[..., None]], axis=-1)


def finalize(predictions: np.ndarray, series: int, source: str) -> np.ndarray:
    if predictions.shape != (series, H, len(QUANTILES)) or not np.isfinite(predictions).all():
        raise ValueError(f"invalid predictions from {source}")
    return np.maximum(0, np.sort(predictions, axis=-1)).astype(np.float32)


class Forecaster:
    def __init__(self, name: str, checkpoint: Path | None) -> None:
        self.name = name
        self.global_model = GlobalLightGBM() if name == "lightgbm" else None
        self.foundation = LocalFoundation(name, checkpoint) if name in FOUNDATION else None

    def predict(self, panel: Panel, i: int, ids: np.ndarray, *, cohort_only: bool) -> np.ndarray:
        date = panel.dates[i]
        if self.global_model:
            predictions = self.global_model(panel, i, ids, cohort_only)
        else:
            values = panel.observed(i, ids)
            if self.foundation:
                predictions = self.foundation(values)
            elif self.name == "autoets":
                predictions = autoets(values, ids, date)
            else:
                predictions = last_week(values, calibrated=self.name == "seasonal-naive")
        return finalize(predictions, len(ids), f"{self.name} at {date.date()}")
