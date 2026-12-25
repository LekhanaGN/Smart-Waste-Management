"""Health check endpoint."""

from datetime import datetime, timezone

from flask import Blueprint, jsonify

from backend.supabase_client import check_database_health

health_bp = Blueprint("health", __name__)


@health_bp.get("/api/health")
def health_check():
    """Report backend service health and Supabase database connectivity."""
    db_ok, db_status = check_database_health()
    payload = {
        "success": db_ok,
        "status": "healthy" if db_ok else "degraded",
        "service": "smart-waste-management-backend",
        "database": db_status,
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }
    return jsonify(payload), (200 if db_ok else 503)
