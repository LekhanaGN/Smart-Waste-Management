"""Service layer for bins, vehicles, and sensor readings stored in Supabase."""

import logging
import math
from datetime import datetime, timezone
from typing import Any

import pandas as pd

from backend.config import (
    COLLECTION_THRESHOLD,
    DEFAULT_READINGS_LIMIT,
    MAX_READINGS_LIMIT,
    WARNING_FILL_THRESHOLD,
)
from backend.supabase_client import DatabaseError, get_supabase_client

logger = logging.getLogger(__name__)


class ValidationError(ValueError):
    """Raised when request input fails validation."""


class NotFoundError(LookupError):
    """Raised when a requested resource does not exist."""


def classify_fill_level(fill_level: float | None) -> str:
    """Classify fill-level urgency: >=80 CRITICAL, 60-79.99 WARNING, <60 NORMAL."""
    if fill_level is None:
        return "UNKNOWN"
    if fill_level >= COLLECTION_THRESHOLD:
        return "CRITICAL"
    if fill_level >= WARNING_FILL_THRESHOLD:
        return "WARNING"
    return "NORMAL"


def validate_fill_level(value: Any) -> float:
    """Validate that fill_level is a finite numeric value between 0 and 100."""
    if isinstance(value, bool) or value is None:
        raise ValidationError("'fill_level' must be a number between 0 and 100.")
    try:
        numeric = float(value)
    except (TypeError, ValueError) as exc:
        raise ValidationError("'fill_level' must be a valid number.") from exc

    if not math.isfinite(numeric):
        raise ValidationError("'fill_level' must be a finite number.")
    if numeric < 0.0 or numeric > 100.0:
        raise ValidationError("'fill_level' must be between 0 and 100 inclusive.")

    return round(numeric, 2)


def validate_bin_id(value: Any) -> str:
    """Validate that bin_id is a non-empty string."""
    if not isinstance(value, str):
        raise ValidationError("'bin_id' must be a non-empty string.")
    cleaned = value.strip()
    if not cleaned:
        raise ValidationError("'bin_id' must be a non-empty string.")
    if len(cleaned) > 64:
        raise ValidationError("'bin_id' exceeds maximum allowed length (64).")
    return cleaned


def _get_client(client: Any | None = None) -> Any:
    return client if client is not None else get_supabase_client()


def fetch_all_bins(client: Any | None = None) -> list[dict[str, Any]]:
    """Fetch all bin records from Supabase."""
    sb = _get_client(client)
    try:
        response = (
            sb.table("bins")
            .select("id, latitude, longitude, capacity_litres, location_name, is_active, created_at")
            .order("id")
            .execute()
        )
        return list(response.data or [])
    except Exception as exc:
        logger.error("Failed to fetch bins: %s", type(exc).__name__)
        raise DatabaseError("Unable to retrieve bins from the database.") from exc


def fetch_bin_by_id(bin_id: str, client: Any | None = None) -> dict[str, Any] | None:
    """Fetch a single bin by ID, returning None if not found."""
    sb = _get_client(client)
    try:
        response = (
            sb.table("bins")
            .select("id, latitude, longitude, capacity_litres, location_name, is_active, created_at")
            .eq("id", bin_id)
            .limit(1)
            .execute()
        )
        rows = response.data or []
        return rows[0] if rows else None
    except Exception as exc:
        logger.error("Failed to fetch bin '%s': %s", bin_id, type(exc).__name__)
        raise DatabaseError("Unable to verify bin in the database.") from exc


def fetch_all_vehicles(client: Any | None = None) -> list[dict[str, Any]]:
    """Fetch all vehicle records from Supabase."""
    sb = _get_client(client)
    try:
        response = (
            sb.table("vehicles")
            .select("id, vehicle_name, capacity_litres, is_available, created_at")
            .order("id")
            .execute()
        )
        return list(response.data or [])
    except Exception as exc:
        logger.error("Failed to fetch vehicles: %s", type(exc).__name__)
        raise DatabaseError("Unable to retrieve vehicles from the database.") from exc


def fetch_all_readings_df(
    client: Any | None = None,
    bin_id: str | None = None,
    page_size: int = 1000,
) -> pd.DataFrame:
    """Fetch sensor readings across pages into a DataFrame."""
    sb = _get_client(client)
    records: list[dict[str, Any]] = []
    start = 0

    try:
        while True:
            query = (
                sb.table("sensor_readings")
                .select("id, bin_id, fill_level, recorded_at")
                .order("id")
            )
            if bin_id:
                query = query.eq("bin_id", bin_id)

            response = query.range(start, start + page_size - 1).execute()
            batch = response.data or []
            records.extend(batch)

            if len(batch) < page_size:
                break
            start += page_size
    except Exception as exc:
        logger.error("Failed to fetch paginated sensor readings: %s", type(exc).__name__)
        raise DatabaseError("Unable to retrieve sensor readings from the database.") from exc

    df = pd.DataFrame(records)
    if not df.empty and "recorded_at" in df.columns:
        df["recorded_at"] = pd.to_datetime(df["recorded_at"], format="ISO8601", utc=True)
    return df


def fetch_readings(
    client: Any | None = None,
    bin_id: str | None = None,
    limit: int = DEFAULT_READINGS_LIMIT,
) -> list[dict[str, Any]]:
    """Fetch recent sensor readings ordered newest-first."""
    if limit < 1 or limit > MAX_READINGS_LIMIT:
        raise ValidationError(f"'limit' must be between 1 and {MAX_READINGS_LIMIT}.")

    cleaned_bin_id = validate_bin_id(bin_id) if bin_id is not None else None
    sb = _get_client(client)

    try:
        query = (
            sb.table("sensor_readings")
            .select("id, bin_id, fill_level, recorded_at")
            .order("recorded_at", desc=True)
            .order("id", desc=True)
        )
        if cleaned_bin_id:
            query = query.eq("bin_id", cleaned_bin_id)
        response = query.limit(limit).execute()
        return list(response.data or [])
    except Exception as exc:
        logger.error("Failed to fetch sensor readings: %s", type(exc).__name__)
        raise DatabaseError("Unable to retrieve sensor readings from the database.") from exc


def count_readings(client: Any | None = None) -> int:
    """Return total sensor readings count using exact Supabase count header."""
    sb = _get_client(client)
    try:
        response = (
            sb.table("sensor_readings")
            .select("id", count="exact")
            .limit(1)
            .execute()
        )
        if response.count is not None:
            return int(response.count)
        return len(response.data or [])
    except Exception as exc:
        logger.error("Failed to count sensor readings: %s", type(exc).__name__)
        raise DatabaseError("Unable to count sensor readings in the database.") from exc


def fetch_latest_readings_map(
    bin_ids: list[str],
    client: Any | None = None,
) -> dict[str, dict[str, Any]]:
    """Return mapping of bin_id -> latest reading dict.

    Queries a recent window first for efficiency, then fetches individually for
    any bin missing from that window (e.g., an inactive or older bin).
    """
    sb = _get_client(client)
    latest_map: dict[str, dict[str, Any]] = {}

    if not bin_ids:
        return latest_map

    try:
        window_size = max(100, len(bin_ids) * 5)
        recent_resp = (
            sb.table("sensor_readings")
            .select("id, bin_id, fill_level, recorded_at")
            .order("recorded_at", desc=True)
            .order("id", desc=True)
            .limit(window_size)
            .execute()
        )
        for row in recent_resp.data or []:
            bid = row["bin_id"]
            if bid not in latest_map:
                latest_map[bid] = row

        missing_ids = [bid for bid in bin_ids if bid not in latest_map]
        for bid in missing_ids:
            resp = (
                sb.table("sensor_readings")
                .select("id, bin_id, fill_level, recorded_at")
                .eq("bin_id", bid)
                .order("recorded_at", desc=True)
                .order("id", desc=True)
                .limit(1)
                .execute()
            )
            rows = resp.data or []
            if rows:
                latest_map[bid] = rows[0]
    except Exception as exc:
        logger.error("Failed to fetch latest readings: %s", type(exc).__name__)
        raise DatabaseError("Unable to retrieve latest bin fill levels.") from exc

    return latest_map


def get_bins_with_latest_fill(client: Any | None = None) -> list[dict[str, Any]]:
    """Return all bins enriched with their latest sensor fill level and priority."""
    bins = fetch_all_bins(client=client)
    if not bins:
        return []

    bin_ids = [b["id"] for b in bins]
    latest_map = fetch_latest_readings_map(bin_ids, client=client)

    results: list[dict[str, Any]] = []
    for b in bins:
        latest = latest_map.get(b["id"])
        fill_level = float(latest["fill_level"]) if latest and latest.get("fill_level") is not None else None
        capacity = float(b["capacity_litres"]) if b.get("capacity_litres") is not None else None
        waste_volume = (
            round((fill_level / 100.0) * capacity, 2)
            if fill_level is not None and capacity is not None
            else None
        )

        results.append({
            "id": b["id"],
            "location_name": b.get("location_name"),
            "latitude": b.get("latitude"),
            "longitude": b.get("longitude"),
            "capacity_litres": capacity,
            "is_active": b.get("is_active", True),
            "current_fill": round(fill_level, 2) if fill_level is not None else None,
            "waste_volume_litres": waste_volume,
            "priority": classify_fill_level(fill_level),
            "last_recorded_at": latest.get("recorded_at") if latest else None,
        })

    return results


def insert_sensor_reading(
    payload: Any,
    client: Any | None = None,
) -> dict[str, Any]:
    """Validate and insert a new sensor reading into Supabase."""
    if not isinstance(payload, dict):
        raise ValidationError("Request body must be a valid JSON object.")

    if "bin_id" not in payload:
        raise ValidationError("Missing required field: 'bin_id'.")
    if "fill_level" not in payload:
        raise ValidationError("Missing required field: 'fill_level'.")

    bin_id = validate_bin_id(payload["bin_id"])
    fill_level = validate_fill_level(payload["fill_level"])

    # Verify bin exists before inserting; never trust arbitrary client IDs.
    bin_record = fetch_bin_by_id(bin_id, client=client)
    if bin_record is None:
        raise NotFoundError(f"Bin '{bin_id}' does not exist.")

    # Use server-generated UTC timestamp instead of trusting client timestamps.
    recorded_at = datetime.now(timezone.utc).isoformat()
    insert_row = {
        "bin_id": bin_id,
        "fill_level": fill_level,
        "recorded_at": recorded_at,
    }

    sb = _get_client(client)
    try:
        response = sb.table("sensor_readings").insert(insert_row).execute()
        created = (response.data or [insert_row])[0]
        logger.info("Stored sensor reading for %s: %.2f%%", bin_id, fill_level)
        return {
            "id": created.get("id"),
            "bin_id": created.get("bin_id", bin_id),
            "fill_level": float(created.get("fill_level", fill_level)),
            "recorded_at": created.get("recorded_at", recorded_at),
            "priority": classify_fill_level(fill_level),
        }
    except Exception as exc:
        logger.error("Failed to insert sensor reading for '%s': %s", bin_id, type(exc).__name__)
        raise DatabaseError("Unable to store sensor reading in the database.") from exc
