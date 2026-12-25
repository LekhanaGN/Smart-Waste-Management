
import os
from pathlib import Path

import pandas as pd
import matplotlib.pyplot as plt
from dotenv import load_dotenv
from supabase import create_client

# Load credentials
load_dotenv(Path(__file__).resolve().parent / ".env")

supabase = create_client(
    os.getenv("SUPABASE_URL"),
    os.getenv("SUPABASE_KEY")
)

# Fetch sensor readings in pages
def fetch_readings():
    records = []
    page_size = 1000
    start = 0

    while True:
        response = (
            supabase.table("sensor_readings")
            .select("bin_id, fill_level, recorded_at")
            .order("id")
            .range(start, start + page_size - 1)
            .execute()
        )

        batch = response.data
        records.extend(batch)

        if len(batch) < page_size:
            break

        start += page_size

    return records


print("Fetching sensor data...")

data = fetch_readings()
df = pd.DataFrame(data)

df["recorded_at"] = pd.to_datetime(
    df["recorded_at"], utc=True
)

df = df.sort_values("recorded_at")

print("\nDATASET OVERVIEW")
print("-----------------------")
print("Total readings:", len(df))
print("Total bins:", df["bin_id"].nunique())
print("Missing values:\n", df.isnull().sum())

print("\nFILL LEVEL STATISTICS")
print(df["fill_level"].describe())

print("\nAVERAGE FILL LEVEL PER BIN")
print(
    df.groupby("bin_id")["fill_level"]
    .mean()
    .round(2)
)

# Plot 1: Fill distribution
plt.figure(figsize=(9, 5))
plt.hist(df["fill_level"], bins=20, edgecolor="black")
plt.xlabel("Fill Level (%)")
plt.ylabel("Number of Readings")
plt.title("Distribution of Waste Bin Fill Levels")
plt.tight_layout()
plt.show()

# Plot 2: Average fill level per bin
avg_fill = df.groupby("bin_id")["fill_level"].mean()

plt.figure(figsize=(12, 5))
avg_fill.plot(kind="bar")
plt.ylabel("Average Fill Level (%)")
plt.title("Average Fill Level by Bin")
plt.xticks(rotation=45)
plt.tight_layout()
plt.show()

# Plot 3: Fill level over time for selected bins
plt.figure(figsize=(12, 5))

for bin_id in ["BIN_01", "BIN_02", "BIN_03"]:
    subset = df[df["bin_id"] == bin_id]
    plt.plot(
        subset["recorded_at"],
        subset["fill_level"],
        label=bin_id
    )

plt.xlabel("Time")
plt.ylabel("Fill Level (%)")
plt.title("Waste Accumulation Over Time")
plt.legend()
plt.tight_layout()
plt.show()

print("\nEDA COMPLETED SUCCESSFULLY")

import matplotlib.pyplot as plt

plt.figure(figsize=(8, 5))
plt.hist(df["fill_level"], bins=20, edgecolor="black")

plt.title("Distribution of Bin Fill Levels")
plt.xlabel("Fill Level (%)")
plt.ylabel("Number of Readings")
plt.grid(axis="y", alpha=0.3)

plt.savefig("fill_level_distribution.png")
plt.show()

average_fill = df.groupby("bin_id")["fill_level"].mean()

plt.figure(figsize=(12, 6))
average_fill.plot(kind="bar")

plt.title("Average Fill Level by Bin")
plt.xlabel("Bin ID")
plt.ylabel("Average Fill Level (%)")
plt.xticks(rotation=45)
plt.tight_layout()

plt.savefig("average_fill_by_bin.png")
plt.show()

df["recorded_at"] = pd.to_datetime(df["recorded_at"])

bin_data = df[df["bin_id"] == "BIN_01"].sort_values("recorded_at")

plt.figure(figsize=(12, 5))
plt.plot(
    bin_data["recorded_at"],
    bin_data["fill_level"]
)

plt.title("Fill Level Trend - BIN_01")
plt.xlabel("Date")
plt.ylabel("Fill Level (%)")
plt.xticks(rotation=45)
plt.grid(True, alpha=0.3)
plt.tight_layout()

plt.savefig("bin_01_fill_trend.png")
plt.show()

