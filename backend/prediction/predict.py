
import os
import json
import joblib
import numpy as np
import pandas as pd

from pathlib import Path
from dotenv import load_dotenv
from supabase import create_client

from sklearn.ensemble import RandomForestRegressor
from sklearn.metrics import mean_absolute_error, mean_squared_error, r2_score

# --------------------------------------
# CONFIGURATION
# --------------------------------------

BASE_DIR = Path(__file__).resolve().parents[1]
load_dotenv(BASE_DIR / ".env")

supabase = None


def get_client():
    """Return a lazily initialized Supabase client."""
    global supabase
    if supabase is None:
        url = os.getenv("SUPABASE_URL")
        key = os.getenv("SUPABASE_KEY")
        if not url or not key:
            raise ValueError("Missing SUPABASE_URL or SUPABASE_KEY in backend/.env")
        supabase = create_client(url, key)
    return supabase


FORECAST_STEPS = 2  # 2 readings = 3 hours
MODEL_PATH = Path(__file__).resolve().parent / "fill_level_model.pkl"
METRICS_PATH = Path(__file__).resolve().parent / "model_metrics.json"


# --------------------------------------
# FETCH SENSOR DATA
# --------------------------------------

def fetch_readings():

    client = get_client()
    records = []
    page_size = 1000
    start = 0

    while True:
        response = (
            client.table("sensor_readings")
            .select("id, bin_id, fill_level, recorded_at")
            .order("id")
            .range(start, start + page_size - 1)
            .execute()
        )

        batch = response.data
        records.extend(batch)

        if len(batch) < page_size:
            break

        start += page_size

    return pd.DataFrame(records)


# --------------------------------------
# FEATURE ENGINEERING
# --------------------------------------

def prepare_data(df):

    df["recorded_at"] = pd.to_datetime(
        df["recorded_at"], utc=True
    )

    df = df.sort_values(
        ["bin_id", "recorded_at"]
    ).copy()

    grouped = df.groupby("bin_id")["fill_level"]

    # Previous sensor readings
    df["previous_1"] = grouped.shift(1)
    df["previous_2"] = grouped.shift(2)

    # Rolling average of previous readings only
    df["rolling_mean"] = (
        df.groupby("bin_id")["fill_level"]
        .transform(lambda s: s.shift(1).rolling(4).mean())
    )

    # Recent change in fill level
    df["fill_change"] = (
        df["previous_1"] - df["previous_2"]
    )

    # Time-based features
    df["hour"] = df["recorded_at"].dt.hour
    df["day_of_week"] = df["recorded_at"].dt.dayofweek

    # Target: fill level 3 hours later
    df["target"] = (
        df.groupby("bin_id")["fill_level"]
        .shift(-FORECAST_STEPS)
    )

    # Future target timestamp
    df["target_time"] = (
        df.groupby("bin_id")["recorded_at"]
        .shift(-FORECAST_STEPS)
    )

    df = df.dropna().copy()

    feature_columns = [
        "bin_id",
        "fill_level",
        "previous_1",
        "previous_2",
        "rolling_mean",
        "fill_change",
        "hour",
        "day_of_week"
    ]

    # One-hot encode bin identity
    X = pd.get_dummies(
        df[feature_columns],
        columns=["bin_id"],
        dtype=int
    )

    y = df["target"]

    return df, X, y


# --------------------------------------
# TRAIN AND EVALUATE MODEL
# --------------------------------------

def train_model():

    print("\nFetching sensor readings...")

    df = fetch_readings()

    if df.empty:
        raise ValueError("No sensor readings found.")

    print("Total readings:", len(df))
    print("Total bins:", df["bin_id"].nunique())

    df, X, y = prepare_data(df)

    # Chronological split: earliest 80% for training,
    # latest 20% for testing.
    cutoff = df["target_time"].quantile(0.80)

    train_mask = df["target_time"] <= cutoff
    test_mask = df["target_time"] > cutoff

    X_train = X.loc[train_mask]
    X_test = X.loc[test_mask]

    y_train = y.loc[train_mask]
    y_test = y.loc[test_mask]

    if len(X_train) == 0 or len(X_test) == 0:
        raise ValueError("Insufficient training or testing data.")

    print("\nTraining samples:", len(X_train))
    print("Testing samples:", len(X_test))

    # Random Forest model
    model = RandomForestRegressor(
        n_estimators=200,
        max_depth=12,
        min_samples_leaf=3,
        random_state=42,
        n_jobs=-1
    )

    print("\nTraining Random Forest...")

    model.fit(X_train, y_train)

    predictions = model.predict(X_test)

    # Baseline: assume the fill level stays unchanged
    baseline_predictions = X_test["fill_level"].to_numpy()

    # Evaluation
    mae = mean_absolute_error(y_test, predictions)

    rmse = np.sqrt(
        mean_squared_error(y_test, predictions)
    )

    r2 = r2_score(y_test, predictions)

    baseline_mae = mean_absolute_error(
        y_test, baseline_predictions
    )

    print("\nMODEL PERFORMANCE")
    print("-----------------------------")
    print(f"Random Forest MAE: {mae:.2f}%")
    print(f"Random Forest RMSE: {rmse:.2f}%")
    print(f"Random Forest R2: {r2:.4f}")
    print(f"Baseline MAE: {baseline_mae:.2f}%")

    # Save model and feature names
    artifact = {
        "model": model,
        "feature_columns": list(X.columns),
        "forecast_hours": 3
    }

    joblib.dump(artifact, MODEL_PATH)

    metrics = {
        "mae": float(mae),
        "rmse": float(rmse),
        "r2": float(r2),
        "baseline_mae": float(baseline_mae),
        "training_samples": int(len(X_train)),
        "testing_samples": int(len(X_test)),
        "forecast_hours": 3
    }

    with open(METRICS_PATH, "w") as f:
        json.dump(metrics, f, indent=4)

    print("\nModel saved:", MODEL_PATH)
    print("Metrics saved:", METRICS_PATH)

    # Display example predictions
    results = pd.DataFrame({
        "Actual": y_test.values[:10],
        "Predicted": predictions[:10]
    })

    print("\nSAMPLE PREDICTIONS")
    print(results.round(2).to_string(index=False))

    print("\nMODEL TRAINING COMPLETED!")


if __name__ == "__main__":
    train_model()
