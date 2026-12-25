"""Lazy Supabase client management for the Smart Waste Management backend."""

import logging
import os
from pathlib import Path
from threading import Lock
from typing import Any

from dotenv import load_dotenv
from supabase import Client, create_client

logger = logging.getLogger(__name__)

_ENV_PATH = Path(__file__).resolve().parent / ".env"
load_dotenv(dotenv_path=_ENV_PATH, override=False)

_client_lock = Lock()
_supabase_client: Client | None = None


class DatabaseConfigError(RuntimeError):
    """Raised when Supabase environment configuration is missing or invalid."""


class DatabaseError(RuntimeError):
    """Raised when a Supabase query fails."""


def get_supabase_client(force_refresh: bool = False) -> Client:
    """Return a cached Supabase client created from environment variables.

    Raises DatabaseConfigError if SUPABASE_URL or SUPABASE_KEY is not configured.
    Never logs or exposes credential values.
    """
    global _supabase_client

    if _supabase_client is not None and not force_refresh:
        return _supabase_client

    with _client_lock:
        if _supabase_client is not None and not force_refresh:
            return _supabase_client

        supabase_url = os.getenv("SUPABASE_URL", "").strip()
        supabase_key = os.getenv("SUPABASE_KEY", "").strip()

        if not supabase_url or not supabase_key:
            raise DatabaseConfigError(
                "Missing SUPABASE_URL or SUPABASE_KEY in backend/.env."
            )

        _supabase_client = create_client(supabase_url, supabase_key)
        logger.info("Supabase client initialized successfully.")
        return _supabase_client


def reset_supabase_client() -> None:
    """Clear the cached Supabase client (useful in unit tests)."""
    global _supabase_client
    with _client_lock:
        _supabase_client = None


def check_database_health(client: Any | None = None) -> tuple[bool, str]:
    """Verify database connectivity with a lightweight read query."""
    try:
        sb = client if client is not None else get_supabase_client()
        sb.table("bins").select("id").limit(1).execute()
        return True, "connected"
    except DatabaseConfigError as exc:
        logger.error("Database configuration error: %s", exc)
        return False, "misconfigured"
    except Exception as exc:  # pragma: no cover - defensive logging
        logger.error("Database health check failed: %s", type(exc).__name__)
        return False, "unreachable"
