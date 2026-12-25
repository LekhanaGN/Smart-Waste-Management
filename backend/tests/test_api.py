"""Tests for Flask startup, health, bins, readings, validation, auth, and statistics."""

import pytest

from backend.app import create_app


def test_app_startup_and_root(client):
    resp = client.get("/")
    assert resp.status_code == 200
    data = resp.get_json()
    assert data["success"] is True
    assert data["health"] == "/api/health"


def test_health_endpoint_ok(client):
    resp = client.get("/api/health")
    assert resp.status_code == 200
    data = resp.get_json()
    assert data["success"] is True
    assert data["status"] == "healthy"
    assert data["database"] == "connected"


def test_health_endpoint_database_failure(failing_supabase, monkeypatch):
    monkeypatch.setattr(
        "backend.supabase_client.get_supabase_client",
        lambda force_refresh=False: failing_supabase,
    )
    app = create_app({"TESTING": True})
    resp = app.test_client().get("/api/health")
    assert resp.status_code == 503
    data = resp.get_json()
    assert data["success"] is False
    assert data["status"] == "degraded"
    assert data["database"] == "unreachable"


def test_get_bins_returns_latest_fill_and_priority(client):
    resp = client.get("/api/bins")
    assert resp.status_code == 200
    payload = resp.get_json()
    assert payload["success"] is True
    assert payload["count"] == 4

    by_id = {b["id"]: b for b in payload["data"]}
    assert by_id["BIN_01"]["current_fill"] == 85.0
    assert by_id["BIN_01"]["priority"] == "CRITICAL"
    assert by_id["BIN_01"]["waste_volume_litres"] == 85.0
    assert by_id["BIN_02"]["current_fill"] == 70.0
    assert by_id["BIN_02"]["priority"] == "WARNING"
    assert by_id["BIN_03"]["current_fill"] == 22.0
    assert by_id["BIN_03"]["priority"] == "NORMAL"


def test_get_readings_filter_and_limit(client):
    resp = client.get("/api/readings?bin_id=BIN_01&limit=3")
    assert resp.status_code == 200
    payload = resp.get_json()
    assert payload["success"] is True
    assert payload["count"] == 3
    assert all(r["bin_id"] == "BIN_01" for r in payload["data"])


def test_get_readings_invalid_limit(client):
    resp = client.get("/api/readings?limit=abc")
    assert resp.status_code == 400
    assert resp.get_json()["success"] is False

    resp2 = client.get("/api/readings?limit=5000")
    assert resp2.status_code == 400
    assert resp2.get_json()["success"] is False


def test_post_sensor_reading_valid(client, fake_supabase):
    initial_count = len(fake_supabase.tables["sensor_readings"])
    resp = client.post(
        "/api/sensor/readings",
        json={"bin_id": "BIN_01", "fill_level": 88.5},
    )
    assert resp.status_code == 201
    data = resp.get_json()
    assert data["success"] is True
    assert data["data"]["bin_id"] == "BIN_01"
    assert data["data"]["fill_level"] == 88.5
    assert data["data"]["priority"] == "CRITICAL"
    assert len(fake_supabase.tables["sensor_readings"]) == initial_count + 1


def test_post_sensor_reading_unknown_bin(client):
    resp = client.post(
        "/api/sensor/readings",
        json={"bin_id": "BIN_999", "fill_level": 50.0},
    )
    assert resp.status_code == 404
    assert resp.get_json()["success"] is False


@pytest.mark.parametrize("bad_fill", [-0.1, -50, 100.1, 150, "high", True, None, "nan", "inf"])
def test_post_sensor_reading_invalid_fill_level(client, bad_fill):
    resp = client.post(
        "/api/sensor/readings",
        json={"bin_id": "BIN_01", "fill_level": bad_fill},
    )
    assert resp.status_code == 400
    assert resp.get_json()["success"] is False


def test_post_sensor_reading_missing_fields_and_invalid_json(client):
    assert client.post("/api/sensor/readings", json={"bin_id": "BIN_01"}).status_code == 400
    assert client.post("/api/sensor/readings", json={"fill_level": 40}).status_code == 400
    assert client.post(
        "/api/sensor/readings",
        data="not-json",
        content_type="application/json",
    ).status_code == 400


def test_post_sensor_reading_api_key_protection(fake_supabase, monkeypatch):
    monkeypatch.setattr(
        "backend.services.bin_service.get_supabase_client",
        lambda force_refresh=False: fake_supabase,
    )
    app = create_app({
        "TESTING": True,
        "SENSOR_API_KEY": "test-secret-key",
        "REQUIRE_SENSOR_API_KEY": True,
    })
    tc = app.test_client()

    unauth = tc.post("/api/sensor/readings", json={"bin_id": "BIN_01", "fill_level": 55})
    assert unauth.status_code == 401

    wrong = tc.post(
        "/api/sensor/readings",
        json={"bin_id": "BIN_01", "fill_level": 55},
        headers={"X-API-Key": "wrong-key"},
    )
    assert wrong.status_code == 401

    ok = tc.post(
        "/api/sensor/readings",
        json={"bin_id": "BIN_01", "fill_level": 55},
        headers={"X-API-Key": "test-secret-key"},
    )
    assert ok.status_code == 201


def test_database_error_returns_safe_502(failing_supabase, monkeypatch):
    monkeypatch.setattr(
        "backend.services.bin_service.get_supabase_client",
        lambda force_refresh=False: failing_supabase,
    )
    app = create_app({"TESTING": True})
    tc = app.test_client()

    resp = tc.get("/api/bins")
    assert resp.status_code == 502
    body = resp.get_json()
    assert body["success"] is False
    # Internal exception details must not leak to clients
    assert "simulated DB failure" not in body["error"]

    resp_stats = tc.get("/api/statistics")
    assert resp_stats.status_code == 502


def test_statistics_endpoint(client):
    resp = client.get("/api/statistics")
    assert resp.status_code == 200
    payload = resp.get_json()
    assert payload["success"] is True

    data = payload["data"]
    assert data["bins"]["total"] == 4
    assert data["bins"]["active"] == 4
    assert data["bins"]["priority_breakdown"]["CRITICAL"] == 1
    assert data["bins"]["priority_breakdown"]["WARNING"] == 1
    assert data["bins"]["priority_breakdown"]["NORMAL"] == 2
    assert data["vehicles"]["available"] == 3
    assert data["vehicles"]["total_available_capacity_litres"] == 2250.0
    assert data["readings"]["total"] == 17


def test_not_found_and_method_not_allowed(client):
    assert client.get("/api/does-not-exist").status_code == 404
    resp = client.delete("/api/bins")
    assert resp.status_code == 405
    assert resp.get_json()["success"] is False
