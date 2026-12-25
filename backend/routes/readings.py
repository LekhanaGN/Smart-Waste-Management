"""Sensor readings endpoints (history retrieval and ingestion)."""

import hmac
import logging

from flask import Blueprint, current_app, jsonify, request

from backend.config import DEFAULT_READINGS_LIMIT
from backend.services.bin_service import (
    NotFoundError,
    ValidationError,
    fetch_readings,
    insert_sensor_reading,
)
from backend.supabase_client import DatabaseConfigError, DatabaseError

logger = logging.getLogger(__name__)
readings_bp = Blueprint("readings", __name__)


def _check_sensor_api_key():
    """Validate optional X-API-Key header for sensor ingestion.

    If SENSOR_API_KEY is configured, clients must provide a matching X-API-Key.
    If REQUIRE_SENSOR_API_KEY is true and SENSOR_API_KEY is unset, reject with 503.
    """
    expected_key = (current_app.config.get("SENSOR_API_KEY") or "").strip()
    require_key = bool(current_app.config.get("REQUIRE_SENSOR_API_KEY", False))

    if not expected_key:
        if require_key:
            logger.error("SENSOR_API_KEY is required but not configured.")
            return jsonify({
                "success": False,
                "error": "Sensor ingestion authentication is not configured.",
            }), 503
        logger.warning(
            "POST /api/sensor/readings called without SENSOR_API_KEY configured (dev mode)."
        )
        return None

    provided_key = request.headers.get("X-API-Key", "")
    if not provided_key or not hmac.compare_digest(provided_key, expected_key):
        return jsonify({
            "success": False,
            "error": "Unauthorized: valid X-API-Key header is required.",
        }), 401

    return None


@readings_bp.get("/api/readings")
def list_readings():
    """Return sensor reading history with optional bin_id and limit filters."""
    bin_id = request.args.get("bin_id")
    limit_raw = request.args.get("limit", str(DEFAULT_READINGS_LIMIT))

    try:
        limit = int(limit_raw)
    except (TypeError, ValueError):
        return jsonify({
            "success": False,
            "error": "Query parameter 'limit' must be an integer.",
        }), 400

    try:
        readings = fetch_readings(bin_id=bin_id, limit=limit)
        return jsonify({
            "success": True,
            "count": len(readings),
            "data": readings,
        }), 200
    except ValidationError as exc:
        return jsonify({"success": False, "error": str(exc)}), 400
    except DatabaseConfigError:
        return jsonify({"success": False, "error": "Database is not configured."}), 503
    except DatabaseError:
        return jsonify({"success": False, "error": "Failed to retrieve sensor readings."}), 502
    except Exception:
        logger.exception("Unexpected error in GET /api/readings")
        return jsonify({"success": False, "error": "Internal server error."}), 500


@readings_bp.post("/api/sensor/readings")
def ingest_reading():
    """Validate and store a new sensor reading."""
    auth_error = _check_sensor_api_key()
    if auth_error is not None:
        return auth_error

    payload = request.get_json(silent=True)
    if payload is None:
        return jsonify({
            "success": False,
            "error": "Request body must be valid JSON.",
        }), 400

    try:
        created = insert_sensor_reading(payload)
        return jsonify({
            "success": True,
            "message": "Sensor reading recorded successfully.",
            "data": created,
        }), 201
    except ValidationError as exc:
        return jsonify({"success": False, "error": str(exc)}), 400
    except NotFoundError as exc:
        return jsonify({"success": False, "error": str(exc)}), 404
    except DatabaseConfigError:
        return jsonify({"success": False, "error": "Database is not configured."}), 503
    except DatabaseError:
        return jsonify({"success": False, "error": "Failed to store sensor reading."}), 502
    except Exception:
        logger.exception("Unexpected error in POST /api/sensor/readings")
        return jsonify({"success": False, "error": "Internal server error."}), 500
