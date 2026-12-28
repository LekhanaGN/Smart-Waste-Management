"""Centralized configuration and logging setup for the Smart Waste Management backend."""

import logging
import os
from pathlib import Path

from dotenv import load_dotenv

# Resolve paths relative to this file so env loading works from any CWD.
BACKEND_DIR = Path(__file__).resolve().parent
PROJECT_ROOT = BACKEND_DIR.parent
ENV_FILE = BACKEND_DIR / ".env"

# Load backend/.env without overriding variables already set in the process environment.
load_dotenv(dotenv_path=ENV_FILE, override=False)

# Data & artifact paths
PREDICTION_DIR = BACKEND_DIR / "prediction"
MODEL_PATH = PREDICTION_DIR / "fill_level_model.pkl"
METRICS_PATH = PREDICTION_DIR / "model_metrics.json"
PREDICTIONS_CSV_PATH = PREDICTION_DIR / "collection_predictions.csv"

OPTIMIZATION_DIR = BACKEND_DIR / "optimization"
OPTIMIZED_ROUTES_CSV_PATH = OPTIMIZATION_DIR / "optimized_routes.csv"

# Collection & prediction constants
COLLECTION_THRESHOLD = 80.0
WARNING_FILL_THRESHOLD = 60.0
MIN_HISTORY_POINTS = 5
DEFAULT_READINGS_LIMIT = 100
MAX_READINGS_LIMIT = 1000

# Clearly labeled SIMULATED depot and vehicle starting coordinates (not real GPS).
# Used only before a vehicle collects its first stop; after each collection,
# the vehicle's tracked position updates to the collected bin's coordinates.
SIMULATED_DEPOT = {
    "id": "DEPOT_BLR_01",
    "name": "Simulated Bengaluru Depot",
    "latitude": 12.9716,
    "longitude": 77.5946,
    "source": "simulated_depot",
}

SIMULATED_VEHICLE_START_LOCATIONS = {
    "VEH_01": {"latitude": 12.9688, "longitude": 77.5912},
    "VEH_02": {"latitude": 12.9744, "longitude": 77.5978},
    "VEH_03": {"latitude": 12.9751, "longitude": 77.5917},
}


def get_simulated_vehicle_start(vehicle_id: str) -> dict:
    """Return the clearly labeled simulated starting position for a vehicle."""
    coords = SIMULATED_VEHICLE_START_LOCATIONS.get(vehicle_id) or {
        "latitude": SIMULATED_DEPOT["latitude"],
        "longitude": SIMULATED_DEPOT["longitude"],
    }
    return {
        "latitude": float(coords["latitude"]),
        "longitude": float(coords["longitude"]),
        "source": "simulated_start",
        "is_simulated": True,
        "last_collected_bin_id": None,
    }


class Config:
    """Flask application configuration loaded from environment variables."""

    # Runtime settings
    FLASK_HOST = os.getenv("FLASK_HOST", "0.0.0.0")
    FLASK_PORT = int(os.getenv("FLASK_PORT", "5000"))
    FLASK_DEBUG = os.getenv("FLASK_DEBUG", "false").lower() in ("1", "true", "yes")
    LOG_LEVEL = os.getenv("LOG_LEVEL", "INFO").upper()

    # CORS settings (comma-separated origins, default allows local dev frontends)
    CORS_ORIGINS = [
        origin.strip()
        for origin in os.getenv("CORS_ORIGINS", "*").split(",")
        if origin.strip()
    ]

    # Supabase credentials (never log or return these values)
    SUPABASE_URL = os.getenv("SUPABASE_URL", "")
    SUPABASE_KEY = os.getenv("SUPABASE_KEY", "")

    # Optional API key protecting POST /api/sensor/readings.
    # If set, clients must provide header: X-API-Key: <SENSOR_API_KEY>.
    SENSOR_API_KEY = os.getenv("SENSOR_API_KEY", "")
    REQUIRE_SENSOR_API_KEY = os.getenv("REQUIRE_SENSOR_API_KEY", "false").lower() in (
        "1",
        "true",
        "yes",
    )

    # Optional API key protecting collection mutation endpoints
    # (POST /api/collections/start, POST /api/collections/collect).
    COLLECTION_API_KEY = os.getenv("COLLECTION_API_KEY", "")
    REQUIRE_COLLECTION_API_KEY = os.getenv(
        "REQUIRE_COLLECTION_API_KEY", "false"
    ).lower() in ("1", "true", "yes")

    # Disable Flask key sorting so structured JSON responses stay readable
    JSON_SORT_KEYS = False


def configure_logging(level_name: str | None = None) -> logging.Logger:
    """Configure root logging once with a clean, consistent format."""
    level_str = (level_name or Config.LOG_LEVEL).upper()
    level = getattr(logging, level_str, logging.INFO)

    root_logger = logging.getLogger()
    if not root_logger.handlers:
        logging.basicConfig(
            level=level,
            format="%(asctime)s | %(levelname)-8s | %(name)s | %(message)s",
        )
    else:
        root_logger.setLevel(level)

    # Keep verbose third-party HTTP logs quiet so application logs stay clear.
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)

    return logging.getLogger("smart_waste_backend")
