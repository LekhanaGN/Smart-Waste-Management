"""Bin endpoints."""

import logging

from flask import Blueprint, jsonify

from backend.services.bin_service import get_bins_with_latest_fill
from backend.supabase_client import DatabaseConfigError, DatabaseError

logger = logging.getLogger(__name__)
bins_bp = Blueprint("bins", __name__)


@bins_bp.get("/api/bins")
def list_bins():
    """Return all bins and their latest fill levels and priority classifications."""
    try:
        bins = get_bins_with_latest_fill()
        return jsonify({
            "success": True,
            "count": len(bins),
            "data": bins,
        }), 200
    except DatabaseConfigError:
        return jsonify({"success": False, "error": "Database is not configured."}), 503
    except DatabaseError:
        return jsonify({"success": False, "error": "Failed to retrieve bins."}), 502
    except Exception:
        logger.exception("Unexpected error in GET /api/bins")
        return jsonify({"success": False, "error": "Internal server error."}), 500
