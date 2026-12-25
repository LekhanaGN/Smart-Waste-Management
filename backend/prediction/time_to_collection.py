
import os
from pathlib import Path

import numpy as np
import pandas as pd

from dotenv import load_dotenv
from supabase import create_client

# -----------------------------------
# CONFIGURATION
# -----------------------------------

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


THRESHOLD = 80
HISTORY_POINTS = 5  # Five readings span six hours


# -----------------------------------
# FETCH SENSOR READINGS
# -----------------------------------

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

    df = pd.DataFrame(records)

    if df.empty:
        raise ValueError("No sensor readings found.")

    df["recorded_at"] = pd.to_datetime(
        df["recorded_at"], utc=True
    )

    return df


# -----------------------------------
# ESTIMATE TIME TO 80%
# -----------------------------------

def calculate_predictions(df):

    results = []

    df = df.sort_values(
        ["bin_id", "recorded_at"]
    )

    for bin_id, group in df.groupby("bin_id"):

        group = group.tail(HISTORY_POINTS)

        if len(group) < HISTORY_POINTS:
            continue

        current_fill = float(
            group.iloc[-1]["fill_level"]
        )

        timestamps = group["recorded_at"]

        # Calculate elapsed hours from first reading
        elapsed_hours = (
            timestamps - timestamps.iloc[0]
        ).dt.total_seconds().to_numpy() / 3600

        fill_values = group["fill_level"].to_numpy(
            dtype=float
        )

        # Linear regression slope (% per hour)
        growth_rate = float(
            np.polyfit(elapsed_hours, fill_values, 1)[0]
        )

        if current_fill >= THRESHOLD:

            estimated_hours = 0
            status = "CRITICAL"

        elif growth_rate <= 0:

            estimated_hours = None
            status = "NOT_INCREASING"

        else:

            estimated_hours = (
                THRESHOLD - current_fill
            ) / growth_rate

            if estimated_hours <= 6:
                status = "CRITICAL"

            elif estimated_hours <= 12:
                status = "WARNING"

            else:
                status = "NORMAL"

        results.append({
            "bin_id": bin_id,
            "current_fill": round(current_fill, 2),
            "growth_rate_per_hour": round(
                growth_rate, 3
            ),
            "estimated_hours_to_80": (
                round(estimated_hours, 2)
                if estimated_hours is not None
                else None
            ),
            "status": status
        })

    return pd.DataFrame(results)


# -----------------------------------
# MAIN
# -----------------------------------

def main():

    print("\nFETCHING SENSOR DATA...")

    df = fetch_readings()

    print("Readings retrieved:", len(df))

    predictions = calculate_predictions(df)

    predictions = predictions.sort_values(
        by="estimated_hours_to_80",
        na_position="last"
    )

    print("\nBIN COLLECTION PRIORITY")
    print("=" * 85)

    print(
        predictions.to_string(index=False)
    )

    output_path = (
        Path(__file__).resolve().parent
        / "collection_predictions.csv"
    )

    predictions.to_csv(
        output_path,
        index=False
    )

    print("\nPredictions saved to:", output_path)
    print("\nTIME-TO-COLLECTION ANALYSIS COMPLETED!")


if __name__ == "__main__":
    main()
