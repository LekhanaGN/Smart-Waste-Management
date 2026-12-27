"""Tests for Phase 7 vehicle assignment and collection workflow APIs and services."""

from backend.app import create_app
from backend.services.collection_service import persist_optimized_routes


def _seed_workflow(fake_supabase, route_key="route-phase7-test"):
    """Seed two assigned vehicles using persist_optimized_routes."""
    opt_result = {
        "status": "completed",
        "depot": {"latitude": 12.9716, "longitude": 77.5946},
        "summary": {
            "vehicles_used": 2,
            "assigned_bins": 3,
            "total_collected_litres": 275.0,
            "total_distance_km": 4.2,
        },
        "route_records": [
            {
                "vehicle_id": "VEH_01",
                "vehicle_name": "Collection Vehicle 1",
                "stop_number": 1,
                "bin_id": "BIN_01",
                "fill_level": 85.0,
                "waste_litres": 85.0,
                "priority": "CRITICAL",
                "latitude": 12.9716,
                "longitude": 77.5946,
            },
            {
                "vehicle_id": "VEH_01",
                "vehicle_name": "Collection Vehicle 1",
                "stop_number": 2,
                "bin_id": "BIN_02",
                "fill_level": 70.0,
                "waste_litres": 105.0,
                "priority": "WARNING",
                "latitude": 12.9750,
                "longitude": 77.6000,
            },
            {
                "vehicle_id": "VEH_02",
                "vehicle_name": "Collection Vehicle 2",
                "stop_number": 1,
                "bin_id": "BIN_03",
                "fill_level": 70.8,
                "waste_litres": 85.0,
                "priority": "WARNING",
                "latitude": 12.9650,
                "longitude": 77.5900,
            },
        ],
        "vehicles": [
            {
                "vehicle_id": "VEH_01",
                "vehicle_name": "Collection Vehicle 1",
                "total_load_litres": 190.0,
                "capacity_litres": 500.0,
                "capacity_utilization_pct": 38.0,
                "distance_km": 2.5,
                "stops": [
                    {
                        "bin_id": "BIN_01",
                        "stop_number": 1,
                        "priority": "CRITICAL",
                        "waste_litres": 85.0,
                        "fill_level": 85.0,
                        "latitude": 12.9716,
                        "longitude": 77.5946,
                    },
                    {
                        "bin_id": "BIN_02",
                        "stop_number": 2,
                        "priority": "WARNING",
                        "waste_litres": 105.0,
                        "fill_level": 70.0,
                        "latitude": 12.9750,
                        "longitude": 77.6000,
                    },
                ],
            },
            {
                "vehicle_id": "VEH_02",
                "vehicle_name": "Collection Vehicle 2",
                "total_load_litres": 85.0,
                "capacity_litres": 750.0,
                "capacity_utilization_pct": 11.33,
                "distance_km": 1.7,
                "stops": [
                    {
                        "bin_id": "BIN_03",
                        "stop_number": 1,
                        "priority": "WARNING",
                        "waste_litres": 85.0,
                        "fill_level": 70.8,
                        "latitude": 12.9650,
                        "longitude": 77.5900,
                    },
                ],
            },
        ],
    }
    return persist_optimized_routes(opt_result, route_key=route_key, client=fake_supabase)


def test_fetch_collection_workflows_and_empty_state(client, fake_supabase):
    empty = client.get("/api/collections")
    assert empty.status_code == 200
    assert empty.get_json()["data"]["status"] == "not_generated"

    meta = _seed_workflow(fake_supabase)
    assert meta["persisted"] is True
    assert meta["collection_routes_saved"] == 2
    assert meta["route_stops_saved"] == 3
    assert meta["collection_workflows_saved"] == 3

    # Duplicate persist for same route_key must be skipped
    meta_dup = _seed_workflow(fake_supabase)
    assert meta_dup["already_existed"] is True
    assert len(fake_supabase.tables["collection_routes"]) == 2
    assert len(fake_supabase.tables["route_stops"]) == 3
    assert len(fake_supabase.tables["collection_workflows"]) == 3

    resp = client.get("/api/collections?route_key=route-phase7-test")
    assert resp.status_code == 200
    data = resp.get_json()["data"]
    assert data["status"] == "available"
    assert data["route_key"] == "route-phase7-test"
    assert len(data["vehicles"]) == 2
    assert data["progress"]["total_bins"] == 3
    assert data["progress"]["pending_bins"] == 3

    filtered = client.get("/api/collections?route_key=route-phase7-test&vehicle_id=VEH_01")
    assert filtered.status_code == 200
    assert len(filtered.get_json()["data"]["vehicles"]) == 1
    assert filtered.get_json()["data"]["vehicles"][0]["vehicle_id"] == "VEH_01"


def test_start_collection_collect_bins_and_vehicle_completion(client, fake_supabase):
    _seed_workflow(fake_supabase)

    # Cannot collect before starting
    too_early = client.post(
        "/api/collections/collect",
        json={"route_key": "route-phase7-test", "vehicle_id": "VEH_01", "bin_id": "BIN_01"},
    )
    assert too_early.status_code == 409

    # Start VEH_01
    start_resp = client.post(
        "/api/collections/start",
        json={"route_key": "route-phase7-test", "vehicle_id": "VEH_01"},
    )
    assert start_resp.status_code == 200
    start_data = start_resp.get_json()["data"]
    assert start_data["vehicle_status"] == "IN_PROGRESS"
    assert start_data["started_at"] is not None

    veh1 = next(v for v in start_data["route"]["vehicles"] if v["vehicle_id"] == "VEH_01")
    assert veh1["vehicle_status"] == "IN_PROGRESS"
    assert veh1["stops"][0]["collection_status"] == "IN_PROGRESS"
    assert veh1["stops"][1]["collection_status"] == "PENDING"

    # Duplicate start rejected
    dup_start = client.post(
        "/api/collections/start",
        json={"route_key": "route-phase7-test", "vehicle_id": "VEH_01"},
    )
    assert dup_start.status_code == 409

    # Collect BIN_01 (first stop) -> records new 0.0% sensor reading & preserves old readings
    readings_before = len(fake_supabase.tables["sensor_readings"])
    stats_before = client.get("/api/statistics").get_json()["data"]

    c1 = client.post(
        "/api/collections/collect",
        json={"route_key": "route-phase7-test", "vehicle_id": "VEH_01", "bin_id": "BIN_01"},
    )
    assert c1.status_code == 200
    c1_data = c1.get_json()["data"]
    assert c1_data["collection_status"] == "COLLECTED"
    assert c1_data["vehicle_status"] == "IN_PROGRESS"
    assert c1_data["fill_level_reset"] == 0.0
    assert c1_data["reset_reading"]["fill_level"] == 0.0
    assert c1_data["collected_at"] is not None

    # Historical readings must NEVER be deleted — exactly 1 new 0% reading inserted
    assert len(fake_supabase.tables["sensor_readings"]) == readings_before + 1
    newest_bin1 = sorted(
        [r for r in fake_supabase.tables["sensor_readings"] if r["bin_id"] == "BIN_01"],
        key=lambda r: r["recorded_at"],
    )[-1]
    assert newest_bin1["fill_level"] == 0.0

    # Bins API immediately reports 0% fill and NORMAL priority while keeping total bin count unchanged
    bins_after = client.get("/api/bins").get_json()["data"]
    assert len(bins_after) == 4
    bin1_after = next(b for b in bins_after if b["id"] == "BIN_01")
    assert bin1_after["current_fill"] == 0.0
    assert bin1_after["priority"] == "NORMAL"

    # Stats: total physical bins unchanged, requiring_collection decreased, collected_bins increased
    stats_after = client.get("/api/statistics").get_json()["data"]
    assert stats_after["bins"]["total"] == stats_before["bins"]["total"]
    assert stats_after["bins"]["requiring_collection"] == stats_before["bins"]["requiring_collection"] - 1
    assert stats_after["collection_workflows"]["collected_bins"] == 1

    # Collection history API reports the completed record
    hist_resp = client.get("/api/collections/history?route_key=route-phase7-test")
    assert hist_resp.status_code == 200
    hist_data = hist_resp.get_json()["data"]
    assert hist_data["count"] == 1
    assert hist_data["records"][0]["bin_id"] == "BIN_01"
    assert hist_data["records"][0]["vehicle_id"] == "VEH_01"
    assert hist_data["records"][0]["collection_status"] == "COLLECTED"
    assert hist_data["records"][0]["waste_litres"] == 85.0

    # route_stops synced
    rs1 = next(r for r in fake_supabase.tables["route_stops"] if r["bin_id"] == "BIN_01")
    assert rs1["collected"] is True

    # Duplicate collection rejected
    dup_c1 = client.post(
        "/api/collections/collect",
        json={"route_key": "route-phase7-test", "vehicle_id": "VEH_01", "bin_id": "BIN_01"},
    )
    assert dup_c1.status_code == 409

    # Collect BIN_02 (last stop) -> vehicle completes automatically
    c2 = client.post(
        "/api/collections/collect",
        json={"route_key": "route-phase7-test", "vehicle_id": "VEH_01", "bin_id": "BIN_02"},
    )
    assert c2.status_code == 200
    c2_data = c2.get_json()["data"]
    assert c2_data["vehicle_status"] == "COLLECTED"

    # collection_routes status synced to completed
    cr1 = next(r for r in fake_supabase.tables["collection_routes"] if r["vehicle_id"] == "VEH_01")
    assert cr1["status"] == "completed"

    # Starting a completed vehicle is rejected
    restart = client.post(
        "/api/collections/start",
        json={"route_key": "route-phase7-test", "vehicle_id": "VEH_01"},
    )
    assert restart.status_code == 409


def test_invalid_vehicle_and_bin_ids(client, fake_supabase):
    _seed_workflow(fake_supabase)

    # Unknown vehicle
    bad_veh = client.post(
        "/api/collections/start",
        json={"route_key": "route-phase7-test", "vehicle_id": "VEH_999"},
    )
    assert bad_veh.status_code == 404

    # Existing vehicle with NO assigned route
    unassigned_veh = client.post(
        "/api/collections/start",
        json={"route_key": "route-phase7-test", "vehicle_id": "VEH_03"},
    )
    assert unassigned_veh.status_code == 404

    # Unknown route_key
    bad_route = client.post(
        "/api/collections/start",
        json={"route_key": "route-does-not-exist", "vehicle_id": "VEH_01"},
    )
    assert bad_route.status_code == 404

    # Start VEH_01 then try collecting a bin assigned to VEH_02 or nonexistent bin
    assert client.post(
        "/api/collections/start",
        json={"route_key": "route-phase7-test", "vehicle_id": "VEH_01"},
    ).status_code == 200

    wrong_vehicle_bin = client.post(
        "/api/collections/collect",
        json={"route_key": "route-phase7-test", "vehicle_id": "VEH_01", "bin_id": "BIN_03"},
    )
    assert wrong_vehicle_bin.status_code == 404

    unknown_bin = client.post(
        "/api/collections/collect",
        json={"route_key": "route-phase7-test", "vehicle_id": "VEH_01", "bin_id": "BIN_999"},
    )
    assert unknown_bin.status_code == 404


def test_collection_statistics_integration(client, fake_supabase):
    _seed_workflow(fake_supabase)
    client.post(
        "/api/collections/start",
        json={"route_key": "route-phase7-test", "vehicle_id": "VEH_01"},
    )
    client.post(
        "/api/collections/collect",
        json={"route_key": "route-phase7-test", "vehicle_id": "VEH_01", "bin_id": "BIN_01"},
    )

    resp = client.get("/api/statistics")
    assert resp.status_code == 200
    data = resp.get_json()["data"]
    cw = data["collection_workflows"]

    assert cw["route_key"] == "route-phase7-test"
    assert cw["total_assigned_bins"] == 3
    assert cw["collected_bins"] == 1
    assert cw["in_progress_collections"] == 1
    assert cw["pending_collections"] == 1
    assert cw["collected_waste_litres"] == 85.0
    assert cw["total_waste_litres"] == 275.0
    assert cw["completion_percentage"] == 33.33
    assert cw["vehicles"]["in_progress"] == 1
    assert cw["vehicles"]["pending"] == 1
    # After BIN_01 is emptied to 0%, only BIN_02 (70%) still requires collection
    assert data["bins"]["total"] == 4
    assert data["bins"]["requiring_collection"] == 1


def test_supabase_failure_returns_503_for_collections(failing_supabase, monkeypatch):
    monkeypatch.setattr(
        "backend.services.collection_service.get_supabase_client",
        lambda force_refresh=False: failing_supabase,
    )
    monkeypatch.setattr(
        "backend.services.bin_service.get_supabase_client",
        lambda force_refresh=False: failing_supabase,
    )
    app = create_app({"TESTING": True})
    tc = app.test_client()

    resp = tc.get("/api/collections")
    assert resp.status_code == 503
    body = resp.get_json()
    assert body["success"] is False
    assert "simulated DB failure" not in body["error"]

    # When vehicles lookup fails on DB outage, safe 502 is returned without leaking details
    resp_start = tc.post(
        "/api/collections/start",
        json={"route_key": "r1", "vehicle_id": "VEH_01"},
    )
    assert resp_start.status_code in (502, 503)
    assert "simulated DB failure" not in resp_start.get_json()["error"]

    # When vehicles exist but collection_workflows persistence fails (e.g., PGRST205), 503 is returned
    monkeypatch.setattr(
        "backend.services.collection_service.fetch_all_vehicles",
        lambda client=None: [{"id": "VEH_01", "vehicle_name": "Truck 1", "capacity_litres": 500}],
    )
    resp_missing = tc.post(
        "/api/collections/start",
        json={"route_key": "r1", "vehicle_id": "VEH_01"},
    )
    assert resp_missing.status_code == 503
    assert "unavailable" in resp_missing.get_json()["error"].lower()


def test_collection_api_key_protection(fake_supabase, monkeypatch):
    _seed_workflow(fake_supabase)
    monkeypatch.setattr(
        "backend.services.collection_service.get_supabase_client",
        lambda force_refresh=False: fake_supabase,
    )
    monkeypatch.setattr(
        "backend.services.bin_service.get_supabase_client",
        lambda force_refresh=False: fake_supabase,
    )
    app = create_app({
        "TESTING": True,
        "COLLECTION_API_KEY": "ops-secret",
        "REQUIRE_COLLECTION_API_KEY": True,
    })
    tc = app.test_client()

    unauth = tc.post(
        "/api/collections/start",
        json={"route_key": "route-phase7-test", "vehicle_id": "VEH_01"},
    )
    assert unauth.status_code == 401

    ok = tc.post(
        "/api/collections/start",
        json={"route_key": "route-phase7-test", "vehicle_id": "VEH_01"},
        headers={"X-API-Key": "ops-secret"},
    )
    assert ok.status_code == 200


def test_optimize_persists_to_all_three_workflow_tables(client, fake_supabase, tmp_path, monkeypatch):
    csv_path = tmp_path / "optimized_routes.csv"
    monkeypatch.setattr("backend.services.optimization_service.OPTIMIZED_ROUTES_CSV_PATH", csv_path)

    resp = client.post("/api/routes/optimize")
    assert resp.status_code == 200
    data = resp.get_json()["data"]
    assert data["route_key"] is not None
    assert data["persistence"]["persisted"] is True
    assert csv_path.exists()
    assert len(fake_supabase.tables["collection_routes"]) >= 1
    assert len(fake_supabase.tables["route_stops"]) == data["summary"]["assigned_bins"]
    assert len(fake_supabase.tables["collection_workflows"]) == data["summary"]["assigned_bins"]

    # GET /api/routes now reads persisted Supabase state with route_key
    get_resp = client.get("/api/routes")
    assert get_resp.status_code == 200
    get_data = get_resp.get_json()["data"]
    assert get_data["source"] == "supabase"
    assert get_data["route_key"] == data["route_key"]


def test_collect_rolls_back_workflow_if_sensor_reading_insert_fails(client, fake_supabase):
    _seed_workflow(fake_supabase)
    client.post(
        "/api/collections/start",
        json={"route_key": "route-phase7-test", "vehicle_id": "VEH_01"},
    )

    original_table = fake_supabase.table

    def failing_sensor_table(table_name):
        q = original_table(table_name)
        if table_name == "sensor_readings":
            def fail_insert(payload):
                raise RuntimeError("sensor insert failed")
            q.insert = fail_insert
        return q

    fake_supabase.table = failing_sensor_table

    resp = client.post(
        "/api/collections/collect",
        json={"route_key": "route-phase7-test", "vehicle_id": "VEH_01", "bin_id": "BIN_01"},
    )
    assert resp.status_code == 503
    assert "sensor insert failed" not in resp.get_json()["error"]

    # Workflow row must be rolled back to its previous status (IN_PROGRESS)
    fake_supabase.table = original_table
    wf_row = next(
        r for r in fake_supabase.tables["collection_workflows"]
        if r["route_key"] == "route-phase7-test" and r["bin_id"] == "BIN_01"
    )
    assert wf_row["collection_status"] == "IN_PROGRESS"
    assert wf_row["collected_at"] is None
