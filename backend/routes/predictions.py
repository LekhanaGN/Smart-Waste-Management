"""Prediction and collection priority endpoints."""

import logging

from flask import Blueprint, jsonify, request

from backend.services.bin_service import NotFoundError, ValidationError
from backend.services.prediction_service import (
    ModelLoadError,
    ModelNotFoundError,
    get_collection_priority,
    get_predictions,
)
from backend.supabase_client import DatabaseConfigError, DatabaseError

logger = logging.getLogger(__name__)
predictions_bp = Blueprint("predictions", __name__)

ALLOWED_PRIORITY_FILTERS = {
    "CRITICAL",
    "WARNING",
    "NORMAL",
    "NOT_INCREASING",
    "INSUFFICIENT_DATA",
}


@predictions_bp.get("/api/predictions")
def list_predictions():
    """Return 3-hour fill-level predictions for all bins or a specified bin_id."""
    bin_id = request.args.get("bin_id")
    try:
        result = get_predictions(bin_id=bin_id)
        return jsonify({
            "success": True,
            "data": result,
        }), 200
    except ValidationError as exc:
        return jsonify({"success": False, "error": str(exc)}), 400
    except NotFoundError as exc:
        return jsonify({"success": False, "error": str(exc)}), 404
    except ModelNotFoundError as exc:
        return jsonify({"success": False, "error": str(exc)}), 503
    except ModelLoadError:
        return jsonify({
            "success": False,
            "error": "Prediction model could not be loaded.",
        }), 500
    except DatabaseConfigError:
        return jsonify({"success": False, "error": "Database is not configured."}), 503
    except DatabaseError:
        return jsonify({"success": False, "error": "Failed to retrieve prediction data."}), 502
    except Exception:
        logger.exception("Unexpected error in GET /api/predictions")
        return jsonify({"success": False, "error": "Internal server error."}), 500


@predictions_bp.get("/api/collection-priority")
def list_collection_priority():
    """Return bins classified by collection priority using time-to-collection logic."""
    status_filter = request.args.get("status")
    if status_filter is not None and status_filter.strip().upper() not in ALLOWED_PRIORITY_FILTERS:
        return jsonify({
            "success": False,
            "error": (
                "Invalid 'status' filter. Allowed values: "
                + ", ".join(sorted(ALLOWED_PRIORITY_FILTERS))
            ),
        }), 400

    try:
        result = get_collection_priority(status_filter=status_filter)
        return jsonify({
            "success": True,
            "data": result,
        }), 200
    except DatabaseConfigError:
        return jsonify({"success": False, "error": "Database is not configured."}), 503
    except DatabaseError:
        return jsonify({"success": False, "error": "Failed to compute collection priority."}), 502
    except Exception:
        logger.exception("Unexpected error in GET /api/collection-priority")
        return jsonify({"success": False, "error": "Internal server error."}), 500
