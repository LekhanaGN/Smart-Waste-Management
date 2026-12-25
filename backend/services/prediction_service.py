"""Service layer integrating the Random Forest model and time-to-collection logic."""

import json
import logging
from datetime import timedelta
from pathlib import Path
from threading import Lock
from typing import Any

import joblib
import pandas as pd

from backend.config import (
    COLLECTION_THRESHOLD,
    METRICS_PATH,
    MIN_HISTORY_POINTS,
    MODEL_PATH,
)
from backend.prediction.time_to_collection import calculate_predictions
from backend.services.bin_service import (
    NotFoundError,
    classify_fill_level,
    fetch_all_bins,
    fetch_all_readings_df,
    validate_bin_id,
)

logger = logging.getLogger(__name__)

_model_lock = Lock()
_cached_artifact: dict[str, Any] | None = None
_cached_model_path: Path | None = None


class ModelNotFoundError(FileNotFoundError):
    """Raised when the trained Random Forest artifact file is missing."""


class ModelLoadError(RuntimeError):
    """Raised when the trained Random Forest artifact cannot be loaded."""


def load_model_artifact(
    model_path: Path | None = None,
    force_reload: bool = False,
) -> dict[str, Any]:
    """Load and cache the trained Random Forest artifact without retraining."""
    global _cached_artifact, _cached_model_path
    target_path = Path(model_path or MODEL_PATH)

    if (
        not force_reload
        and _cached_artifact is not None
        and _cached_model_path == target_path
    ):
        return _cached_artifact

    with _model_lock:
        if (
            not force_reload
            and _cached_artifact is not None
            and _cached_model_path == target_path
        ):
            return _cached_artifact

        if not target_path.exists():
            raise ModelNotFoundError(
                f"Trained prediction model not found at '{target_path}'. "
                "Train it first by running: python backend/prediction/predict.py"
            )

        try:
            artifact = joblib.load(target_path)
        except Exception as exc:
            logger.error("Failed to load model artifact: %s", type(exc).__name__)
            raise ModelLoadError("Unable to load the trained prediction model.") from exc

        required_keys = {"model", "feature_columns"}
        if not isinstance(artifact, dict) or not required_keys.issubset(artifact.keys()):
            raise ModelLoadError(
                "Model artifact has unexpected format; expected keys: 'model', 'feature_columns'."
            )

        _cached_artifact = artifact
        _cached_model_path = target_path
        logger.info("Loaded Random Forest model artifact from %s", target_path.name)
        return _cached_artifact


def reset_model_cache() -> None:
    """Clear the cached ML model artifact (useful in unit tests)."""
    global _cached_artifact, _cached_model_path
    with _model_lock:
        _cached_artifact = None
        _cached_model_path = None


def load_model_metrics(metrics_path: Path | None = None) -> dict[str, Any] | None:
    """Load saved evaluation metrics JSON if present."""
    target = Path(metrics_path or METRICS_PATH)
    if not target.exists():
        return None
    try:
        with open(target, "r", encoding="utf-8") as fh:
            return json.load(fh)
    except Exception as exc:
        logger.warning("Could not read model metrics file: %s", type(exc).__name__)
        return None


def build_feature_row(
    bin_id: str,
    group_df: pd.DataFrame,
    feature_columns: list[str],
) -> pd.DataFrame | None:
    """Construct the exact single-row feature DataFrame expected by predict.py's model."""
    ordered = group_df.sort_values("recorded_at")
    if len(ordered) < MIN_HISTORY_POINTS:
        return None

    tail = ordered.tail(MIN_HISTORY_POINTS)
    fills = tail["fill_level"].astype(float).to_numpy()
    latest_ts = pd.to_datetime(tail.iloc[-1]["recorded_at"], utc=True)

    current_fill = float(fills[-1])
    previous_1 = float(fills[-2])
    previous_2 = float(fills[-3])
    # Matches `s.shift(1).rolling(4).mean()` at the latest row
    rolling_mean = float(fills[-5:-1].mean())
    fill_change = previous_1 - previous_2

    row: dict[str, Any] = {col: 0 for col in feature_columns}
    row["fill_level"] = current_fill
    row["previous_1"] = previous_1
    row["previous_2"] = previous_2
    row["rolling_mean"] = rolling_mean
    row["fill_change"] = fill_change
    row["hour"] = int(latest_ts.hour)
    row["day_of_week"] = int(latest_ts.day_of_week)

    one_hot_col = f"bin_id_{bin_id}"
    if one_hot_col in row:
        row[one_hot_col] = 1

    return pd.DataFrame([row], columns=feature_columns)


def get_predictions(
    client: Any | None = None,
    bin_id: str | None = None,
    model_path: Path | None = None,
) -> dict[str, Any]:
    """Generate 3-hour fill-level predictions and time-to-collection estimates."""
    cleaned_bin_id = validate_bin_id(bin_id) if bin_id is not None else None

    artifact = load_model_artifact(model_path=model_path)
    model = artifact["model"]
    feature_columns = list(artifact["feature_columns"])
    forecast_hours = int(artifact.get("forecast_hours", 3))

    bins = fetch_all_bins(client=client)
    bin_ids = [b["id"] for b in bins]

    if cleaned_bin_id is not None:
        if cleaned_bin_id not in bin_ids:
            raise NotFoundError(f"Bin '{cleaned_bin_id}' does not exist.")
        target_bin_ids = [cleaned_bin_id]
        readings_df = fetch_all_readings_df(client=client, bin_id=cleaned_bin_id)
    else:
        target_bin_ids = bin_ids
        readings_df = fetch_all_readings_df(client=client)

    # Compute time-to-collection using the existing project module.
    ttc_map: dict[str, dict[str, Any]] = {}
    if not readings_df.empty:
        ttc_df = calculate_predictions(readings_df)
        for rec in ttc_df.to_dict(orient="records"):
            ttc_map[rec["bin_id"]] = rec

    grouped_readings: dict[str, pd.DataFrame] = {}
    if not readings_df.empty:
        for bid, grp in readings_df.groupby("bin_id"):
            grouped_readings[bid] = grp

    predictions_list: list[dict[str, Any]] = []
    insufficient_count = 0

    for bid in sorted(target_bin_ids):
        group_df = grouped_readings.get(bid)
        if group_df is None or len(group_df) < MIN_HISTORY_POINTS:
            insufficient_count += 1
            last_fill = None
            last_ts = None
            if group_df is not None and not group_df.empty:
                ordered = group_df.sort_values("recorded_at")
                last_fill = round(float(ordered.iloc[-1]["fill_level"]), 2)
                last_ts = pd.to_datetime(ordered.iloc[-1]["recorded_at"], utc=True).isoformat()

            predictions_list.append({
                "bin_id": bid,
                "current_fill": last_fill,
                "predicted_fill": None,
                "forecast_hours": forecast_hours,
                "last_reading_at": last_ts,
                "predicted_for": None,
                "growth_rate_per_hour": None,
                "estimated_hours_to_80": None,
                "status": "INSUFFICIENT_DATA",
                "fill_priority": classify_fill_level(last_fill),
                "readings_available": int(len(group_df)) if group_df is not None else 0,
                "minimum_readings_required": MIN_HISTORY_POINTS,
            })
            continue

        ordered = group_df.sort_values("recorded_at")
        latest_ts = pd.to_datetime(ordered.iloc[-1]["recorded_at"], utc=True)
        predicted_for = (latest_ts + timedelta(hours=forecast_hours)).isoformat()

        feature_row = build_feature_row(bid, ordered, feature_columns)
        if feature_row is None:
            insufficient_count += 1
            continue

        raw_pred = float(model.predict(feature_row)[0])
        predicted_fill = round(max(0.0, min(100.0, raw_pred)), 2)

        ttc_info = ttc_map.get(bid, {})
        current_fill = round(float(ordered.iloc[-1]["fill_level"]), 2)
        est_hours = ttc_info.get("estimated_hours_to_80")
        if est_hours is not None and pd.isna(est_hours):
            est_hours = None

        predictions_list.append({
            "bin_id": bid,
            "current_fill": current_fill,
            "predicted_fill": predicted_fill,
            "forecast_hours": forecast_hours,
            "last_reading_at": latest_ts.isoformat(),
            "predicted_for": predicted_for,
            "growth_rate_per_hour": (
                float(ttc_info["growth_rate_per_hour"])
                if ttc_info.get("growth_rate_per_hour") is not None
                and not pd.isna(ttc_info["growth_rate_per_hour"])
                else None
            ),
            "estimated_hours_to_80": (
                float(est_hours) if est_hours is not None else None
            ),
            "status": ttc_info.get("status", "UNKNOWN"),
            "fill_priority": classify_fill_level(current_fill),
            "readings_available": int(len(ordered)),
            "minimum_readings_required": MIN_HISTORY_POINTS,
        })

    return {
        "forecast_hours": forecast_hours,
        "collection_threshold_pct": COLLECTION_THRESHOLD,
        "total_bins": len(predictions_list),
        "insufficient_data_bins": insufficient_count,
        "model_metrics": load_model_metrics(),
        "predictions": predictions_list,
    }


def get_collection_priority(
    client: Any | None = None,
    status_filter: str | None = None,
) -> dict[str, Any]:
    """Classify all bins by collection priority using existing time-to-collection logic."""
    bins = fetch_all_bins(client=client)
    readings_df = fetch_all_readings_df(client=client)

    ttc_map: dict[str, dict[str, Any]] = {}
    if not readings_df.empty:
        ttc_df = calculate_predictions(readings_df)
        for rec in ttc_df.to_dict(orient="records"):
            ttc_map[rec["bin_id"]] = rec

    grouped_counts: dict[str, int] = {}
    latest_fills: dict[str, float] = {}
    if not readings_df.empty:
        ordered_all = readings_df.sort_values(["bin_id", "recorded_at"])
        for bid, grp in ordered_all.groupby("bin_id"):
            grouped_counts[bid] = len(grp)
            latest_fills[bid] = round(float(grp.iloc[-1]["fill_level"]), 2)

    items: list[dict[str, Any]] = []
    summary = {
        "CRITICAL": 0,
        "WARNING": 0,
        "NORMAL": 0,
        "NOT_INCREASING": 0,
        "INSUFFICIENT_DATA": 0,
    }

    for b in sorted(bins, key=lambda row: row["id"]):
        bid = b["id"]
        ttc = ttc_map.get(bid)
        if ttc is None:
            status = "INSUFFICIENT_DATA"
            current_fill = latest_fills.get(bid)
            growth_rate = None
            est_hours = None
        else:
            status = str(ttc["status"])
            current_fill = round(float(ttc["current_fill"]), 2)
            growth_rate = (
                float(ttc["growth_rate_per_hour"])
                if pd.notna(ttc["growth_rate_per_hour"])
                else None
            )
            est_hours = (
                float(ttc["estimated_hours_to_80"])
                if pd.notna(ttc["estimated_hours_to_80"])
                else None
            )

        summary[status] = summary.get(status, 0) + 1

        entry = {
            "bin_id": bid,
            "location_name": b.get("location_name"),
            "current_fill": current_fill,
            "capacity_litres": float(b["capacity_litres"]) if b.get("capacity_litres") is not None else None,
            "growth_rate_per_hour": growth_rate,
            "estimated_hours_to_80": est_hours,
            "status": status,
            "fill_priority": classify_fill_level(current_fill),
            "readings_available": grouped_counts.get(bid, 0),
        }
        items.append(entry)

    # Order most urgent first: CRITICAL -> WARNING -> NORMAL -> NOT_INCREASING -> INSUFFICIENT_DATA
    rank = {
        "CRITICAL": 0,
        "WARNING": 1,
        "NORMAL": 2,
        "NOT_INCREASING": 3,
        "INSUFFICIENT_DATA": 4,
    }
    items.sort(
        key=lambda x: (
            rank.get(x["status"], 99),
            x["estimated_hours_to_80"] if x["estimated_hours_to_80"] is not None else float("inf"),
            x["bin_id"],
        )
    )

    if status_filter:
        normalized = status_filter.strip().upper()
        items = [item for item in items if item["status"] == normalized]

    return {
        "collection_threshold_pct": COLLECTION_THRESHOLD,
        "total_bins": len(items),
        "summary": summary,
        "bins": items,
    }
