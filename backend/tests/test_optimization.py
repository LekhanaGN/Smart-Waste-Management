"""Tests for OR-Tools route optimizer constraints, validation, and API endpoints."""

import pandas as pd

from backend.optimization.route_optimizer import solve_routes, validate_routes


def _make_bins(rows):
    return pd.DataFrame(rows)


def _make_vehicles(rows):
    return pd.DataFrame(rows)


def test_solve_routes_respects_capacity_and_prevents_duplicates():
    bins = _make_bins([
        {"id": "B1", "latitude": 12.971, "longitude": 77.594, "capacity_litres": 100.0, "current_fill": 90.0},
        {"id": "B2", "latitude": 12.975, "longitude": 77.600, "capacity_litres": 150.0, "current_fill": 80.0},
        {"id": "B3", "latitude": 12.965, "longitude": 77.590, "capacity_litres": 120.0, "current_fill": 85.0},
        {"id": "B4", "latitude": 12.979, "longitude": 77.604, "capacity_litres": 100.0, "current_fill": 75.0},
        {"id": "B5", "latitude": 12.967, "longitude": 77.598, "capacity_litres": 200.0, "current_fill": 70.0},
    ])
    vehicles = _make_vehicles([
        {"id": "V1", "vehicle_name": "Truck 1", "capacity_litres": 250.0, "is_available": True},
        {"id": "V2", "vehicle_name": "Truck 2", "capacity_litres": 300.0, "is_available": True},
        {"id": "V3", "vehicle_name": "Truck 3", "capacity_litres": 350.0, "is_available": True},
    ])

    result = solve_routes(bins, vehicles, save_csv=False)
    assert result["status"] == "completed"
    assert result["validation"]["is_valid"] is True
    assert result["summary"]["assigned_bins"] == 5
    assert result["summary"]["unassigned_bins"] == 0

    assigned_ids = [r["bin_id"] for r in result["route_records"]]
    assert len(assigned_ids) == len(set(assigned_ids))

    for v in result["vehicles"]:
        assert v["total_load_litres"] <= v["capacity_litres"] + 1e-6


def test_solve_routes_reports_unassigned_oversized_critical_bin():
    bins = _make_bins([
        {"id": "B_OK", "latitude": 12.971, "longitude": 77.594, "capacity_litres": 100.0, "current_fill": 85.0},
        {"id": "B_TOO_BIG", "latitude": 12.975, "longitude": 77.600, "capacity_litres": 500.0, "current_fill": 95.0},
    ])
    vehicles = _make_vehicles([
        {"id": "V1", "vehicle_name": "Small Truck", "capacity_litres": 200.0, "is_available": True},
    ])

    result = solve_routes(bins, vehicles, save_csv=False)
    assert result["validation"]["is_valid"] is True
    assert result["summary"]["assigned_bins"] == 1
    assert result["summary"]["unassigned_bins"] == 1

    unassigned = result["unassigned_bins"][0]
    assert unassigned["bin_id"] == "B_TOO_BIG"
    assert unassigned["priority"] == "CRITICAL"
    assert "exceeds largest available vehicle capacity" in unassigned["reason"]


def test_solve_routes_empty_bins_and_no_vehicles():
    empty_bins = pd.DataFrame(columns=["id", "latitude", "longitude", "capacity_litres", "current_fill"])
    vehicles = _make_vehicles([
        {"id": "V1", "vehicle_name": "Truck 1", "capacity_litres": 500.0, "is_available": True},
    ])
    res_empty = solve_routes(empty_bins, vehicles, save_csv=False)
    assert res_empty["status"] == "no_bins_to_collect"
    assert res_empty["summary"]["assigned_bins"] == 0

    bins = _make_bins([
        {"id": "B1", "latitude": 12.971, "longitude": 77.594, "capacity_litres": 100.0, "current_fill": 90.0},
    ])
    empty_vehicles = pd.DataFrame(columns=["id", "vehicle_name", "capacity_litres", "is_available"])
    res_no_veh = solve_routes(bins, empty_vehicles, save_csv=False)
    assert res_no_veh["status"] == "no_available_vehicles"
    assert res_no_veh["summary"]["unassigned_bins"] == 1


def test_validate_routes_catches_duplicates_and_capacity_violations():
    bins = _make_bins([
        {"id": "B1", "waste_litres_exact": 80.0},
        {"id": "B2", "waste_litres_exact": 90.0},
    ])
    vehicles = _make_vehicles([
        {"id": "V1", "capacity_litres": 100.0},
    ])
    bad_records = [
        {"vehicle_id": "V1", "bin_id": "B1"},
        {"vehicle_id": "V1", "bin_id": "B1"},
        {"vehicle_id": "V1", "bin_id": "B2"},
    ]
    is_valid, errors, _ = validate_routes(bins, vehicles, bad_records, [])
    assert is_valid is False
    assert any("Duplicate" in e for e in errors)
    assert any("capacity" in e.lower() for e in errors)


def test_routes_api_endpoints(client, tmp_path, monkeypatch):
    csv_path = tmp_path / "optimized_routes.csv"
    monkeypatch.setattr("backend.services.optimization_service.OPTIMIZED_ROUTES_CSV_PATH", csv_path)

    # Before optimization, CSV does not exist
    get_before = client.get("/api/routes")
    assert get_before.status_code == 200
    assert get_before.get_json()["data"]["status"] == "not_generated"

    # Trigger optimization via POST (uses mocked Supabase fixture!)
    post_resp = client.post("/api/routes/optimize")
    assert post_resp.status_code == 200
    opt_data = post_resp.get_json()["data"]
    assert opt_data["status"] == "completed"
    assert opt_data["validation"]["is_valid"] is True
    assert opt_data["summary"]["assigned_bins"] == 2  # BIN_01 (85%) and BIN_02 (70%)
    assert csv_path.exists()

    # Now GET /api/routes reads the saved CSV
    get_after = client.get("/api/routes")
    assert get_after.status_code == 200
    saved_data = get_after.get_json()["data"]
    assert saved_data["status"] == "available"
    assert saved_data["summary"]["assigned_bins"] == 2


def test_solve_remaining_route_from_position_open_path_and_capacity():
    from backend.optimization.route_optimizer import solve_remaining_route_from_position

    vehicle = {"id": "V1", "vehicle_name": "Truck 1", "capacity_litres": 200.0}
    # Start right next to B_CLOSE (12.9716, 77.5946)
    start_pos = (12.9716, 77.5946)
    remaining = pd.DataFrame([
        {"id": "B_FAR", "latitude": 12.9850, "longitude": 77.6100, "waste_litres": 70.0, "priority": "WARNING"},
        {"id": "B_CLOSE", "latitude": 12.9720, "longitude": 77.5950, "waste_litres": 60.0, "priority": "WARNING"},
        {"id": "B_OVER", "latitude": 12.9722, "longitude": 77.5952, "waste_litres": 100.0, "priority": "NORMAL"},
    ])

    # Already loaded 60 L -> 140 L remaining capacity (fits B_CLOSE + B_FAR = 130 L, drops B_OVER)
    res = solve_remaining_route_from_position(
        vehicle=vehicle,
        start_position=start_pos,
        remaining_bins=remaining,
        already_loaded_litres=60.0,
    )
    assert [s["bin_id"] for s in res["stops"]] == ["B_CLOSE", "B_FAR"]
    assert res["next_stop_bin_id"] == "B_CLOSE"
    assert [u["bin_id"] for u in res["unassigned_bins"]] == ["B_OVER"]
    assert res["total_load_litres"] == 190.0
    assert res["distance_km"] > 0
