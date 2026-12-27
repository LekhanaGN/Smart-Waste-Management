"""Flask application entrypoint for the Smart Waste Management backend."""

import sys
from pathlib import Path

# Support running directly via `python backend/app.py` from any directory.
if __package__ in (None, ""):
    project_root = str(Path(__file__).resolve().parents[1])
    if project_root not in sys.path:
        sys.path.insert(0, project_root)

from flask import Flask, jsonify
from flask_cors import CORS
from werkzeug.exceptions import HTTPException

from backend.config import Config, configure_logging
from backend.routes.bins import bins_bp
from backend.routes.collections import collections_bp
from backend.routes.health import health_bp
from backend.routes.optimization import optimization_bp
from backend.routes.predictions import predictions_bp
from backend.routes.readings import readings_bp
from backend.routes.statistics import statistics_bp


def create_app(config_overrides: dict | None = None) -> Flask:
    """Create and configure the Flask REST API application."""
    app = Flask(__name__)
    app.config.from_object(Config)

    if config_overrides:
        app.config.update(config_overrides)

    logger = configure_logging(app.config.get("LOG_LEVEL"))

    # Configure CORS for frontend integration
    CORS(
        app,
        resources={r"/api/*": {"origins": app.config.get("CORS_ORIGINS", ["*"])}},
    )

    # Register API blueprints
    app.register_blueprint(health_bp)
    app.register_blueprint(bins_bp)
    app.register_blueprint(readings_bp)
    app.register_blueprint(predictions_bp)
    app.register_blueprint(optimization_bp)
    app.register_blueprint(collections_bp)
    app.register_blueprint(statistics_bp)

    @app.get("/")
    def root():
        return jsonify({
            "success": True,
            "service": "Smart Waste Management Backend API",
            "health": "/api/health",
        }), 200

    # Consistent JSON error handlers (never expose tracebacks or secrets)
    @app.errorhandler(HTTPException)
    def handle_http_exception(exc: HTTPException):
        return jsonify({
            "success": False,
            "error": exc.description or exc.name,
        }), exc.code

    @app.errorhandler(Exception)
    def handle_unexpected_exception(exc: Exception):
        logger.exception("Unhandled exception: %s", type(exc).__name__)
        return jsonify({
            "success": False,
            "error": "Internal server error.",
        }), 500

    logger.info("Smart Waste Management Flask app initialized.")
    return app


app = create_app()


if __name__ == "__main__":
    app.run(
        host=app.config["FLASK_HOST"],
        port=app.config["FLASK_PORT"],
        debug=app.config["FLASK_DEBUG"],
    )
