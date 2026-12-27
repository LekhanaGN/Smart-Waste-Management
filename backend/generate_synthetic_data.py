
import os
import random
from datetime import datetime, timedelta, timezone
from pathlib import Path

from dotenv import load_dotenv
from supabase import create_client

# -----------------------------------------
# CONFIGURATION
# -----------------------------------------

BASE_DIR = Path(__file__).resolve().parent
load_dotenv(BASE_DIR / ".env")

SUPABASE_URL = os.getenv("SUPABASE_URL")
SUPABASE_KEY = os.getenv("SUPABASE_KEY")

if not SUPABASE_URL or not SUPABASE_KEY:
    raise ValueError("Missing Supabase credentials in .env")

supabase = create_client(SUPABASE_URL, SUPABASE_KEY)

random.seed(42)

NUM_BINS = 30
NUM_VEHICLES = 3
DAYS = 30
INTERVAL_HOURS = 1.5

READINGS_PER_BIN = int(DAYS * 24 / INTERVAL_HOURS)

# Approximate Bengaluru demonstration coordinates.
# These are synthetic locations, not verified collection sites.
ZONES = [
    (12.9716, 77.5946),
    (12.9750, 77.6000),
    (12.9650, 77.5900)
]

# -----------------------------------------
# GENERATE BIN DATA
# -----------------------------------------

def generate_bins():
    bins = []

    for i in range(1, NUM_BINS + 1):
        zone_index = (i - 1) // 10
        center_lat, center_lon = ZONES[zone_index]

        bins.append({
            "id": f"BIN_{i:02d}",
            "latitude": round(
                center_lat + random.uniform(-0.008, 0.008), 6
            ),
            "longitude": round(
                center_lon + random.uniform(-0.008, 0.008), 6
            ),
            "capacity_litres": random.choice([100, 120, 150, 200]),
            "location_name": f"Simulated Zone {zone_index + 1}",
            "is_active": True
        })

    return bins


# -----------------------------------------
# GENERATE VEHICLE DATA
# -----------------------------------------

def generate_vehicles():
    vehicles = []

    capacities = [500, 750, 1000]

    for i in range(NUM_VEHICLES):
        vehicles.append({
            "id": f"VEH_{i + 1:02d}",
            "vehicle_name": f"Collection Vehicle {i + 1}",
            "capacity_litres": capacities[i],
            "is_available": True
        })

    return vehicles


# -----------------------------------------
# GENERATE REALISTIC SENSOR READINGS
# -----------------------------------------

def generate_readings(bins):
    readings = []

    end_time = datetime.now(timezone.utc)
    start_time = end_time - timedelta(days=DAYS)

    for bin_info in bins:

        bin_id = bin_info["id"]

        # Each bin has a different waste generation rate.
        daily_growth = random.uniform(8, 30)

        # Initial fill percentage.
        current_fill = random.uniform(10, 35)

        for step in range(READINGS_PER_BIN):

            recorded_at = start_time + timedelta(
                hours=step * INTERVAL_HOURS
            )

            # Simulate waste accumulation.
            growth = daily_growth * INTERVAL_HOURS / 24
            growth *= random.uniform(0.75, 1.25)

            current_fill += growth

            # Simulate municipal waste collection.
            if current_fill >= 90:
                current_fill -= random.uniform(65, 85)

            current_fill = max(0, min(100, current_fill))

            # Small ultrasonic sensor variation.
            measured_fill = current_fill + random.gauss(0, 1.0)
            measured_fill = max(0, min(100, measured_fill))

            readings.append({
                "bin_id": bin_id,
                "fill_level": round(measured_fill, 2),
                "recorded_at": recorded_at.isoformat()
            })

    return readings


# -----------------------------------------
# INSERT DATA INTO SUPABASE
# -----------------------------------------

def insert_in_batches(table_name, records, batch_size=500):

    total = len(records)

    for start in range(0, total, batch_size):

        batch = records[start:start + batch_size]

        supabase.table(table_name).insert(batch).execute()

        print(
            f"{table_name}: inserted "
            f"{min(start + batch_size, total)}/{total}"
        )


# -----------------------------------------
# MAIN EXECUTION
# -----------------------------------------

def main():

    print("\nSMART WASTE MANAGEMENT")
    print("Synthetic Data Generator")
    print("--------------------------------")

    bins = generate_bins()
    vehicles = generate_vehicles()
    readings = generate_readings(bins)

    print(f"Bins generated: {len(bins)}")
    print(f"Vehicles generated: {len(vehicles)}")
    print(f"Sensor readings generated: {len(readings)}")

    print("\nUploading bins...")

    supabase.table("bins").upsert(
        bins,
        on_conflict="id"
    ).execute()

    print("Bins uploaded successfully.")

    print("\nUploading vehicles...")

    supabase.table("vehicles").upsert(
        vehicles,
        on_conflict="id"
    ).execute()

    print("Vehicles uploaded successfully.")

    print("\nUploading sensor readings...")

    insert_in_batches(
        "sensor_readings",
        readings
    )

    print("\n--------------------------------")
    print("SYNTHETIC DATA GENERATION COMPLETE")
    print("--------------------------------")
    print(f"Total bins: {len(bins)}")
    print(f"Total vehicles: {len(vehicles)}")
    print(f"Total readings: {len(readings)}")


if __name__ == "__main__":
    main()
