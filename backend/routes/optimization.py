"""Route optimization endpoints."""

import logging

from flask import Blueprint, jsonify, request

from backend.services.optimization_service import (
    get_latest_routes,
    run_route_optimization,
)
from backend.supabase_client import (
    DatabaseConfigError,
    DatabaseError,
    WorkflowPersistenceError,
)

logger = logging.getLogger(__name__)
optimization_bp = Blueprint("optimization", __name__)


@optimization_bp.get("/api/routes")
def get_routes():
    """Return the latest saved optimized vehicle routes."""
    try:
        result = get_latest_routes()
        return jsonify({
            "success": True,
            "data": result,
        }), 200
    except Exception:
        logger.exception("Unexpected error in GET /api/routes")
        return jsonify({
            "success": False,
            "error": "Failed to read optimized routes.",
        }), 500


@optimization_bp.post("/api/routes/optimize")
def optimize_routes_endpoint():
    """Run OR-Tools multi-vehicle route optimization (or re-optimize active route in place)."""
    payload = request.get_json(silent=True) or {}
    raw_force = payload.get("force_new", request.args.get("force_new", False))
    force_new = str(raw_force).lower() in ("1", "true", "yes") if isinstance(raw_force, str) else bool(raw_force)
    try:
        result = run_route_optimization(save_csv=True, force_new=force_new)
        if result.get("status") == "validation_failed":
            return jsonify({
                "success": False,
                "error": "Route validation failed.",
                "data": result,
            }), 500
        return jsonify({
            "success": True,
            "data": result,
        }), 200
    except DatabaseConfigError:
        return jsonify({"success": False, "error": "Database is not configured."}), 503
    except WorkflowPersistenceError as exc:
        return jsonify({"success": False, "error": str(exc)}), 503
    except DatabaseError:
        return jsonify({"success": False, "error": "Failed to load data for optimization."}), 502
    except ValueError as exc:
        return jsonify({"success": False, "error": str(exc)}), 400
    except Exception:
        logger.exception("Unexpected error in POST /api/routes/optimize")
        return jsonify({
            "success": False,
            "error": "Route optimization failed unexpectedly.",
        }), 500
