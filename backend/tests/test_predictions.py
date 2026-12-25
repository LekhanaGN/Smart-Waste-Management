"""Tests for ML prediction service, time-to-collection classifications, and endpoints."""

import numpy as np
import pandas as pd
import pytest

from backend.prediction.time_to_collection import calculate_predictions
from backend.services.prediction_service import (
    ModelNotFoundError,
    build_feature_row,
    load_model_artifact,
    reset_model_cache,
)


class DummyModel:
    """Simple deterministic model stub matching scikit-learn's .predict() interface."""

    def __init__(self, constant_value: float = 88.25):
        self.constant_value = constant_value

    def predict(self, X):
        return np.full(len(X), self.constant_value)


def _dummy_artifact():
    return {
        "model": DummyModel(88.25),
        "feature_columns": [
            "fill_level",
            "previous_1",
            "previous_2",
            "rolling_mean",
            "fill_change",
            "hour",
            "day_of_week",
            "bin_id_BIN_01",
            "bin_id_BIN_02",
            "bin_id_BIN_03",
        ],
        "forecast_hours": 3,
    }


def test_build_feature_row_matches_expected_features():
    ts = pd.date_range("2026-12-25 00:00", periods=5, freq="90min", tz="UTC")
    df = pd.DataFrame({
        "bin_id": ["BIN_01"] * 5,
        "fill_level": [50.0, 52.0, 55.0, 58.0, 62.0],
        "recorded_at": ts,
    })
    cols = _dummy_artifact()["feature_columns"]
    row = build_feature_row("BIN_01", df, cols)
    assert row is not None
    assert list(row.columns) == cols
    assert row.iloc[0]["fill_level"] == 62.0
    assert row.iloc[0]["previous_1"] == 58.0
    assert row.iloc[0]["previous_2"] == 55.0
    assert row.iloc[0]["rolling_mean"] == pytest.approx((50.0 + 52.0 + 55.0 + 58.0) / 4.0)
    assert row.iloc[0]["fill_change"] == pytest.approx(3.0)
    assert row.iloc[0]["bin_id_BIN_01"] == 1
    assert row.iloc[0]["bin_id_BIN_02"] == 0


def test_build_feature_row_insufficient_history():
    ts = pd.date_range("2026-12-25 00:00", periods=3, freq="90min", tz="UTC")
    df = pd.DataFrame({
        "bin_id": ["BIN_04"] * 3,
        "fill_level": [10.0, 12.0, 14.0],
        "recorded_at": ts,
    })
    assert build_feature_row("BIN_04", df, _dummy_artifact()["feature_columns"]) is None


def test_time_to_collection_classifications():
    ts = pd.date_range("2026-12-25 00:00", periods=5, freq="90min", tz="UTC")
    df = pd.DataFrame({
        "bin_id": (
            ["B_CRIT"] * 5
            + ["B_WARN"] * 5
            + ["B_NORM"] * 5
            + ["B_DROP"] * 5
            + ["B_SHORT"] * 2
        ),
        "fill_level": (
            [76.0, 77.5, 79.0, 80.5, 82.0]   # >= 80 -> CRITICAL
            + [60.0, 62.5, 65.0, 67.5, 70.0] # +1.67%/hr, 6 hrs to 80 -> CRITICAL/WARNING
            + [20.0, 20.5, 21.0, 21.5, 22.0] # slow -> NORMAL
            + [70.0, 60.0, 45.0, 30.0, 20.0] # negative slope -> NOT_INCREASING
            + [40.0, 42.0]                   # < 5 points -> skipped by calculate_predictions
        ),
        "recorded_at": list(ts) * 4 + list(ts[:2]),
    })
    result = calculate_predictions(df).set_index("bin_id")
    assert result.loc["B_CRIT", "status"] == "CRITICAL"
    assert result.loc["B_CRIT", "estimated_hours_to_80"] == 0
    assert result.loc["B_WARN", "status"] in ("CRITICAL", "WARNING")
    assert result.loc["B_NORM", "status"] == "NORMAL"
    assert result.loc["B_DROP", "status"] == "NOT_INCREASING"
    assert "B_SHORT" not in result.index


def test_predictions_endpoint_structure_and_insufficient_data(client, monkeypatch):
    monkeypatch.setattr(
        "backend.services.prediction_service.load_model_artifact",
        lambda model_path=None, force_reload=False: _dummy_artifact(),
    )
    resp = client.get("/api/predictions")
    assert resp.status_code == 200
    payload = resp.get_json()
    assert payload["success"] is True

    data = payload["data"]
    assert data["forecast_hours"] == 3
    assert data["total_bins"] == 4
    assert data["insufficient_data_bins"] == 1

    by_id = {p["bin_id"]: p for p in data["predictions"]}
    assert by_id["BIN_01"]["predicted_fill"] == 88.25
    assert by_id["BIN_01"]["predicted_for"] is not None
    assert by_id["BIN_01"]["status"] == "CRITICAL"
    assert by_id["BIN_04"]["predicted_fill"] is None
    assert by_id["BIN_04"]["status"] == "INSUFFICIENT_DATA"


def test_predictions_endpoint_single_bin_and_unknown_bin(client, monkeypatch):
    monkeypatch.setattr(
        "backend.services.prediction_service.load_model_artifact",
        lambda model_path=None, force_reload=False: _dummy_artifact(),
    )
    resp = client.get("/api/predictions?bin_id=BIN_01")
    assert resp.status_code == 200
    assert resp.get_json()["data"]["total_bins"] == 1

    resp_missing = client.get("/api/predictions?bin_id=BIN_999")
    assert resp_missing.status_code == 404
    assert resp_missing.get_json()["success"] is False


def test_missing_model_returns_503(client, tmp_path, monkeypatch):
    reset_model_cache()
    missing_path = tmp_path / "missing_model.pkl"
    with pytest.raises(ModelNotFoundError):
        load_model_artifact(model_path=missing_path, force_reload=True)

    monkeypatch.setattr(
        "backend.services.prediction_service.load_model_artifact",
        lambda model_path=None, force_reload=False: (_ for _ in ()).throw(
            ModelNotFoundError("Trained prediction model not found.")
        ),
    )
    resp = client.get("/api/predictions")
    assert resp.status_code == 503
    assert resp.get_json()["success"] is False


def test_collection_priority_endpoint_and_filter(client):
    resp = client.get("/api/collection-priority")
    assert resp.status_code == 200
    payload = resp.get_json()
    assert payload["success"] is True

    data = payload["data"]
    assert data["summary"]["CRITICAL"] >= 1
    assert data["summary"]["INSUFFICIENT_DATA"] == 1
    statuses = {b["bin_id"]: b["status"] for b in data["bins"]}
    assert statuses["BIN_01"] == "CRITICAL"
    assert statuses["BIN_03"] == "NORMAL"
    assert statuses["BIN_04"] == "INSUFFICIENT_DATA"

    filtered = client.get("/api/collection-priority?status=CRITICAL")
    assert filtered.status_code == 200
    assert all(b["status"] == "CRITICAL" for b in filtered.get_json()["data"]["bins"])

    bad_filter = client.get("/api/collection-priority?status=INVALID")
    assert bad_filter.status_code == 400
