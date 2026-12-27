"""Collection workflow endpoints (Phase 7)."""

import hmac
import logging

from flask import Blueprint, current_app, jsonify, request

from backend.services.bin_service import NotFoundError, ValidationError
from backend.services.collection_service import (
    ConflictError,
    get_collection_history,
    get_collections,
    mark_bin_collected,
    start_vehicle_collection,
)
from backend.supabase_client import (
    DatabaseConfigError,
    DatabaseError,
    WorkflowPersistenceError,
)

logger = logging.getLogger(__name__)
collections_bp = Blueprint("collections", __name__)


def _check_collection_api_key():
    """Validate optional X-API-Key header for mutating collection workflow endpoints."""
    expected_key = (current_app.config.get("COLLECTION_API_KEY") or "").strip()
    require_key = bool(current_app.config.get("REQUIRE_COLLECTION_API_KEY", False))

    if not expected_key:
        if require_key:
            logger.error("COLLECTION_API_KEY is required but not configured.")
            return jsonify({
                "success": False,
                "error": "Collection workflow authentication is not configured.",
            }), 503
        logger.warning(
            "Collection mutation called without COLLECTION_API_KEY configured (dev mode)."
        )
        return None

    provided_key = request.headers.get("X-API-Key", "")
    if not provided_key or not hmac.compare_digest(provided_key, expected_key):
        return jsonify({
            "success": False,
            "error": "Unauthorized: valid X-API-Key header is required.",
        }), 401

    return None


@collections_bp.get("/api/collections")
def list_collections():
    """Return collection workflow assignments, bin statuses, and progress."""
    route_key = request.args.get("route_key")
    vehicle_id = request.args.get("vehicle_id")

    try:
        result = get_collections(route_key=route_key, vehicle_id=vehicle_id)
        return jsonify({
            "success": True,
            "data": result,
        }), 200
    except ValidationError as exc:
        return jsonify({"success": False, "error": str(exc)}), 400
    except DatabaseConfigError:
        return jsonify({"success": False, "error": "Database is not configured."}), 503
    except WorkflowPersistenceError as exc:
        return jsonify({"success": False, "error": str(exc)}), 503
    except DatabaseError:
        return jsonify({"success": False, "error": "Failed to retrieve collection workflows."}), 502
    except Exception:
        logger.exception("Unexpected error in GET /api/collections")
        return jsonify({"success": False, "error": "Internal server error."}), 500


@collections_bp.post("/api/collections/start")
def start_collection():
    """Start collection for an assigned vehicle route."""
    auth_error = _check_collection_api_key()
    if auth_error is not None:
        return auth_error

    payload = request.get_json(silent=True)
    if payload is None:
        return jsonify({
            "success": False,
            "error": "Request body must be valid JSON.",
        }), 400

    try:
        result = start_vehicle_collection(payload)
        return jsonify({
            "success": True,
            "message": f"Collection started for {result['vehicle_id']}.",
            "data": result,
        }), 200
    except ValidationError as exc:
        return jsonify({"success": False, "error": str(exc)}), 400
    except NotFoundError as exc:
        return jsonify({"success": False, "error": str(exc)}), 404
    except ConflictError as exc:
        return jsonify({"success": False, "error": str(exc)}), 409
    except DatabaseConfigError:
        return jsonify({"success": False, "error": "Database is not configured."}), 503
    except WorkflowPersistenceError as exc:
        return jsonify({"success": False, "error": str(exc)}), 503
    except DatabaseError:
        return jsonify({"success": False, "error": "Failed to start collection."}), 502
    except Exception:
        logger.exception("Unexpected error in POST /api/collections/start")
        return jsonify({"success": False, "error": "Internal server error."}), 500


@collections_bp.get("/api/collections/history")
def list_collection_history():
    """Return completed bin collection history from collection_workflows."""
    route_key = request.args.get("route_key")
    vehicle_id = request.args.get("vehicle_id")
    bin_id = request.args.get("bin_id")
    limit_raw = request.args.get("limit", "100")

    try:
        limit = int(limit_raw)
    except (TypeError, ValueError):
        return jsonify({
            "success": False,
            "error": "Query parameter 'limit' must be an integer.",
        }), 400

    try:
        result = get_collection_history(
            route_key=route_key,
            vehicle_id=vehicle_id,
            bin_id=bin_id,
            limit=limit,
        )
        return jsonify({
            "success": True,
            "data": result,
        }), 200
    except ValidationError as exc:
        return jsonify({"success": False, "error": str(exc)}), 400
    except DatabaseConfigError:
        return jsonify({"success": False, "error": "Database is not configured."}), 503
    except WorkflowPersistenceError as exc:
        return jsonify({"success": False, "error": str(exc)}), 503
    except DatabaseError:
        return jsonify({"success": False, "error": "Failed to retrieve collection history."}), 502
    except Exception:
        logger.exception("Unexpected error in GET /api/collections/history")
        return jsonify({"success": False, "error": "Internal server error."}), 500


@collections_bp.post("/api/collections/collect")
def collect_bin():
    """Mark an assigned bin as collected, reset its fill level to 0%, and complete the vehicle if finished."""
    auth_error = _check_collection_api_key()
    if auth_error is not None:
        return auth_error

    payload = request.get_json(silent=True)
    if payload is None:
        return jsonify({
            "success": False,
            "error": "Request body must be valid JSON.",
        }), 400

    try:
        result = mark_bin_collected(payload)
        return jsonify({
            "success": True,
            "message": f"Bin {result['bin_id']} marked collected.",
            "data": result,
        }), 200
    except ValidationError as exc:
        return jsonify({"success": False, "error": str(exc)}), 400
    except NotFoundError as exc:
        return jsonify({"success": False, "error": str(exc)}), 404
    except ConflictError as exc:
        return jsonify({"success": False, "error": str(exc)}), 409
    except DatabaseConfigError:
        return jsonify({"success": False, "error": "Database is not configured."}), 503
    except WorkflowPersistenceError as exc:
        return jsonify({"success": False, "error": str(exc)}), 503
    except DatabaseError:
        return jsonify({"success": False, "error": "Failed to record bin collection."}), 502
    except Exception:
        logger.exception("Unexpected error in POST /api/collections/collect")
        return jsonify({"success": False, "error": "Internal server error."}), 500
