"""Shared pytest fixtures with mocked Supabase client and sample data."""

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from typing import Any

import pytest

from backend.app import create_app
from backend.services.prediction_service import reset_model_cache
from backend.supabase_client import reset_supabase_client


class FakeQuery:
    """Minimal in-memory mock of Supabase's query builder."""

    def __init__(
        self,
        tables: dict[str, list[dict[str, Any]]],
        table_name: str,
        fail_error: Exception | None = None,
    ):
        self._tables = tables
        self._table_name = table_name
        self._fail_error = fail_error
        self._filters: list[tuple[str, Any]] = []
        self._order_col: str | None = None
        self._order_desc: bool = False
        self._limit: int | None = None
        self._range: tuple[int, int] | None = None
        self._count: str | None = None
        self._insert_payload: dict[str, Any] | list[dict[str, Any]] | None = None
        self._update_payload: dict[str, Any] | None = None
        self._is_delete: bool = False

    def select(self, columns: str = "*", count: str | None = None):
        self._count = count
        return self

    def eq(self, column: str, value: Any):
        self._filters.append((column, value))
        return self

    def order(self, column: str, desc: bool = False):
        self._order_col = column
        self._order_desc = desc
        return self

    def limit(self, n: int):
        self._limit = n
        return self

    def range(self, start: int, end: int):
        self._range = (start, end)
        return self

    def insert(self, payload: dict[str, Any] | list[dict[str, Any]]):
        self._insert_payload = payload
        return self

    def update(self, payload: dict[str, Any]):
        self._update_payload = payload
        return self

    def delete(self):
        self._is_delete = True
        return self

    def _matches(self, row: dict[str, Any]) -> bool:
        return all(row.get(col) == val for col, val in self._filters)

    def execute(self):
        if self._fail_error is not None:
            raise self._fail_error

        rows = self._tables.setdefault(self._table_name, [])

        if self._insert_payload is not None:
            items = (
                self._insert_payload
                if isinstance(self._insert_payload, list)
                else [self._insert_payload]
            )
            inserted = []
            for item in items:
                record = dict(item)
                if "id" not in record:
                    existing_ids = [
                        r["id"] for r in rows if isinstance(r.get("id"), int)
                    ]
                    record["id"] = (max(existing_ids) + 1) if existing_ids else (len(rows) + 1)
                rows.append(record)
                inserted.append(dict(record))
            return SimpleNamespace(data=inserted, count=len(inserted))

        if self._update_payload is not None:
            updated = []
            for row in rows:
                if self._matches(row):
                    row.update(self._update_payload)
                    updated.append(dict(row))
            return SimpleNamespace(data=updated, count=len(updated))

        if self._is_delete:
            kept = []
            deleted = []
            for row in rows:
                if self._matches(row):
                    deleted.append(dict(row))
                else:
                    kept.append(row)
            self._tables[self._table_name] = kept
            return SimpleNamespace(data=deleted, count=len(deleted))

        filtered = [dict(r) for r in rows if self._matches(r)]
        total_count = len(filtered)

        if self._order_col:
            filtered.sort(
                key=lambda r: (r.get(self._order_col) is None, r.get(self._order_col)),
                reverse=self._order_desc,
            )

        if self._range is not None:
            start, end = self._range
            filtered = filtered[start : end + 1]
        elif self._limit is not None:
            filtered = filtered[: self._limit]

        return SimpleNamespace(
            data=filtered,
            count=total_count if self._count == "exact" else None,
        )


class FakeSupabaseClient:
    """In-memory mock replacement for the Supabase Python client."""

    def __init__(self, tables: dict[str, list[dict[str, Any]]], fail_error: Exception | None = None):
        self.tables = tables
        self.fail_error = fail_error

    def table(self, table_name: str) -> FakeQuery:
        return FakeQuery(self.tables, table_name, fail_error=self.fail_error)


def build_sample_tables() -> dict[str, list[dict[str, Any]]]:
    """Create realistic in-memory bins, vehicles, readings, and workflow tables."""
    bins = [
        {
            "id": "BIN_01",
            "latitude": 12.9716,
            "longitude": 77.5946,
            "capacity_litres": 100,
            "location_name": "Zone 1",
            "is_active": True,
            "created_at": "2026-12-01T00:00:00+00:00",
        },
        {
            "id": "BIN_02",
            "latitude": 12.9750,
            "longitude": 77.6000,
            "capacity_litres": 150,
            "location_name": "Zone 2",
            "is_active": True,
            "created_at": "2026-12-01T00:00:00+00:00",
        },
        {
            "id": "BIN_03",
            "latitude": 12.9650,
            "longitude": 77.5900,
            "capacity_litres": 120,
            "location_name": "Zone 3",
            "is_active": True,
            "created_at": "2026-12-01T00:00:00+00:00",
        },
        {
            "id": "BIN_04",
            "latitude": 12.9690,
            "longitude": 77.5980,
            "capacity_litres": 100,
            "location_name": "Zone 1",
            "is_active": True,
            "created_at": "2026-12-01T00:00:00+00:00",
        },
    ]

    vehicles = [
        {
            "id": "VEH_01",
            "vehicle_name": "Collection Vehicle 1",
            "capacity_litres": 500,
            "is_available": True,
            "created_at": "2026-12-01T00:00:00+00:00",
        },
        {
            "id": "VEH_02",
            "vehicle_name": "Collection Vehicle 2",
            "capacity_litres": 750,
            "is_available": True,
            "created_at": "2026-12-01T00:00:00+00:00",
        },
        {
            "id": "VEH_03",
            "vehicle_name": "Collection Vehicle 3",
            "capacity_litres": 1000,
            "is_available": True,
            "created_at": "2026-12-01T00:00:00+00:00",
        },
    ]

    base_time = datetime(2026, 12, 25, 0, 0, tzinfo=timezone.utc)
    readings: list[dict[str, Any]] = []
    rid = 1

    # BIN_01: CRITICAL (>= 80%)
    for step, fill in enumerate([74.0, 76.5, 79.0, 82.0, 85.0]):
        readings.append({
            "id": rid,
            "bin_id": "BIN_01",
            "fill_level": fill,
            "recorded_at": (base_time + timedelta(hours=step * 1.5)).isoformat(),
        })
        rid += 1

    # BIN_02: WARNING (rising fast, reaches 80% within ~8 hours)
    for step, fill in enumerate([60.0, 62.5, 65.0, 67.5, 70.0]):
        readings.append({
            "id": rid,
            "bin_id": "BIN_02",
            "fill_level": fill,
            "recorded_at": (base_time + timedelta(hours=step * 1.5)).isoformat(),
        })
        rid += 1

    # BIN_03: NORMAL (low fill, slow growth)
    for step, fill in enumerate([20.0, 20.5, 21.0, 21.5, 22.0]):
        readings.append({
            "id": rid,
            "bin_id": "BIN_03",
            "fill_level": fill,
            "recorded_at": (base_time + timedelta(hours=step * 1.5)).isoformat(),
        })
        rid += 1

    # BIN_04: INSUFFICIENT_DATA (only 2 readings < 5)
    for step, fill in enumerate([40.0, 42.0]):
        readings.append({
            "id": rid,
            "bin_id": "BIN_04",
            "fill_level": fill,
            "recorded_at": (base_time + timedelta(hours=step * 1.5)).isoformat(),
        })
        rid += 1

    return {
        "bins": bins,
        "vehicles": vehicles,
        "sensor_readings": readings,
        "collection_routes": [],
        "route_stops": [],
        "collection_workflows": [],
    }


@pytest.fixture
def fake_supabase():
    return FakeSupabaseClient(build_sample_tables())


@pytest.fixture
def failing_supabase():
    return FakeSupabaseClient({}, fail_error=RuntimeError("simulated DB failure"))


@pytest.fixture
def app(fake_supabase, monkeypatch):
    reset_supabase_client()
    reset_model_cache()
    monkeypatch.setattr("backend.supabase_client.get_supabase_client", lambda force_refresh=False: fake_supabase)
    monkeypatch.setattr("backend.services.bin_service.get_supabase_client", lambda force_refresh=False: fake_supabase)
    monkeypatch.setattr("backend.services.collection_service.get_supabase_client", lambda force_refresh=False: fake_supabase)
    monkeypatch.setattr("backend.services.optimization_service.get_supabase_client", lambda force_refresh=False: fake_supabase)

    flask_app = create_app({
        "TESTING": True,
        "SENSOR_API_KEY": "",
        "REQUIRE_SENSOR_API_KEY": False,
        "COLLECTION_API_KEY": "",
        "REQUIRE_COLLECTION_API_KEY": False,
    })
    yield flask_app
    reset_supabase_client()
    reset_model_cache()


@pytest.fixture
def client(app):
    return app.test_client()
