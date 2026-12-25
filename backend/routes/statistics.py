"""Statistics endpoint."""

import logging

from flask import Blueprint, jsonify

from backend.services.statistics_service import get_statistics
from backend.supabase_client import DatabaseConfigError, DatabaseError

logger = logging.getLogger(__name__)
statistics_bp = Blueprint("statistics", __name__)


@statistics_bp.get("/api/statistics")
def statistics():
    """Return aggregate waste-management statistics."""
    try:
        data = get_statistics()
        return jsonify({
            "success": True,
            "data": data,
        }), 200
    except DatabaseConfigError:
        return jsonify({"success": False, "error": "Database is not configured."}), 503
    except DatabaseError:
        return jsonify({"success": False, "error": "Failed to compute statistics."}), 502
    except Exception:
        logger.exception("Unexpected error in GET /api/statistics")
        return jsonify({"success": False, "error": "Internal server error."}), 500
