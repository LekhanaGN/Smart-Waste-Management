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


def test_full_multi_vehicle_lifecycle_and_statistics_invariants(client, fake_supabase):
    """Verify full Phase 8 lifecycle across multiple vehicles, history, readings, and stats."""
    _seed_workflow(fake_supabase)

    original_readings = [dict(r) for r in fake_supabase.tables["sensor_readings"]]
    initial_stats = client.get("/api/statistics").get_json()["data"]
    assert initial_stats["bins"]["total"] == 4
    assert initial_stats["bins"]["requiring_collection"] == 2  # BIN_01 (85%), BIN_02 (70%)
    assert initial_stats["collection_workflows"]["collected_bins"] == 0
    assert initial_stats["collection_workflows"]["route_status"] == "PENDING"
    assert initial_stats["collection_workflows"]["route_completed"] is False

    # Initial route_status on collection_routes rows must be "planned"
    assert all(r["status"] == "planned" for r in fake_supabase.tables["collection_routes"])

    # 1. Start VEH_01 -> VEH_01 is in_progress, VEH_02 stays planned, overall route is IN_PROGRESS
    s1 = client.post(
        "/api/collections/start",
        json={"route_key": "route-phase7-test", "vehicle_id": "VEH_01"},
    ).get_json()["data"]
    assert s1["route_status"] == "in_progress"
    assert s1["overall_route_status"] == "IN_PROGRESS"
    assert s1["route_completed"] is False
    cr_map = {r["vehicle_id"]: r["status"] for r in fake_supabase.tables["collection_routes"]}
    assert cr_map == {"VEH_01": "in_progress", "VEH_02": "planned"}

    # 2. Collect BIN_01 (85% -> 0%)
    c1 = client.post(
        "/api/collections/collect",
        json={"route_key": "route-phase7-test", "vehicle_id": "VEH_01", "bin_id": "BIN_01"},
    ).get_json()["data"]
    assert c1["route_status"] == "in_progress"
    assert c1["overall_route_status"] == "IN_PROGRESS"
    assert c1["route_completed"] is False

    stats_1 = client.get("/api/statistics").get_json()["data"]
    assert stats_1["bins"]["total"] == initial_stats["bins"]["total"]
    assert stats_1["bins"]["requiring_collection"] == 1
    assert stats_1["collection_workflows"]["collected_bins"] == 1
    assert stats_1["collection_workflows"]["route_status"] == "IN_PROGRESS"
    assert stats_1["readings"]["total"] == initial_stats["readings"]["total"] + 1
    assert stats_1["bins"]["average_fill_level_pct"] < initial_stats["bins"]["average_fill_level_pct"]
    assert stats_1["bins"]["total_estimated_waste_litres"] < initial_stats["bins"]["total_estimated_waste_litres"]

    # 3. Collect BIN_02 (70% -> 0%) -> VEH_01 completes, overall route STILL IN_PROGRESS (VEH_02 pending)
    c2 = client.post(
        "/api/collections/collect",
        json={"route_key": "route-phase7-test", "vehicle_id": "VEH_01", "bin_id": "BIN_02"},
    ).get_json()["data"]
    assert c2["vehicle_status"] == "COLLECTED"
    assert c2["route_status"] == "completed"
    assert c2["overall_route_status"] == "IN_PROGRESS"
    assert c2["route_completed"] is False
    cr_map = {r["vehicle_id"]: r["status"] for r in fake_supabase.tables["collection_routes"]}
    assert cr_map == {"VEH_01": "completed", "VEH_02": "planned"}

    stats_2 = client.get("/api/statistics").get_json()["data"]
    assert stats_2["bins"]["total"] == initial_stats["bins"]["total"]
    assert stats_2["bins"]["requiring_collection"] == 0
    assert stats_2["collection_workflows"]["collected_bins"] == 2
    assert stats_2["collection_workflows"]["vehicles"]["collected"] == 1
    assert stats_2["collection_workflows"]["vehicles"]["pending"] == 1

    # 4. Start and collect VEH_02 (BIN_03 was 22%, so requiring_collection stays 0) -> route COMPLETED
    s2 = client.post(
        "/api/collections/start",
        json={"route_key": "route-phase7-test", "vehicle_id": "VEH_02"},
    ).get_json()["data"]
    assert s2["route_status"] == "in_progress"
    assert s2["overall_route_status"] == "IN_PROGRESS"

    c3 = client.post(
        "/api/collections/collect",
        json={"route_key": "route-phase7-test", "vehicle_id": "VEH_02", "bin_id": "BIN_03"},
    ).get_json()["data"]
    assert c3["vehicle_status"] == "COLLECTED"
    assert c3["route_status"] == "completed"
    assert c3["overall_route_status"] == "COMPLETED"
    assert c3["route_completed"] is True

    cr_map = {r["vehicle_id"]: r["status"] for r in fake_supabase.tables["collection_routes"]}
    assert cr_map == {"VEH_01": "completed", "VEH_02": "completed"}

    # All route_stops marked collected
    assert all(rs["collected"] is True for rs in fake_supabase.tables["route_stops"])

    # Every original sensor reading must be preserved verbatim (not deleted or mutated)
    current_by_id = {r["id"]: r for r in fake_supabase.tables["sensor_readings"]}
    for orig in original_readings:
        assert orig["id"] in current_by_id
        assert current_by_id[orig["id"]] == orig

    # Exactly 3 new 0.0% readings appended (one per collected bin)
    new_readings = [
        r for r in fake_supabase.tables["sensor_readings"]
        if r["id"] not in {o["id"] for o in original_readings}
    ]
    assert len(new_readings) == 3
    assert {r["bin_id"] for r in new_readings} == {"BIN_01", "BIN_02", "BIN_03"}
    assert all(r["fill_level"] == 0.0 for r in new_readings)

    # GET /api/readings returns the new 0.0 reading first plus all historical readings for BIN_01
    bin1_readings = client.get("/api/readings?bin_id=BIN_01&limit=20").get_json()["data"]
    assert len(bin1_readings) == 6
    assert bin1_readings[0]["fill_level"] == 0.0
    assert sorted(r["fill_level"] for r in bin1_readings[1:]) == [74.0, 76.5, 79.0, 82.0, 85.0]

    # Final statistics check
    final_stats = client.get("/api/statistics").get_json()["data"]
    assert final_stats["bins"]["total"] == 4
    assert final_stats["bins"]["requiring_collection"] == 0
    assert final_stats["readings"]["total"] == initial_stats["readings"]["total"] + 3
    cw = final_stats["collection_workflows"]
    assert cw["route_status"] == "COMPLETED"
    assert cw["route_completed"] is True
    assert cw["collected_bins"] == 3
    assert cw["pending_collections"] == 0
    assert cw["in_progress_collections"] == 0
    assert cw["completion_percentage"] == 100.0
    assert cw["collected_waste_litres"] == cw["total_waste_litres"]
    assert cw["vehicles"]["collected"] == 2

    # GET /api/collections reports COMPLETED route_status and per-vehicle route_status="completed"
    coll = client.get("/api/collections?route_key=route-phase7-test").get_json()["data"]
    assert coll["route_status"] == "COMPLETED"
    assert coll["route_completed"] is True
    assert all(v["route_status"] == "completed" for v in coll["vehicles"])


def test_out_of_order_stop_collection_completes_vehicle(client, fake_supabase):
    """Collecting stop 2 before stop 1 still leaves stop 1 IN_PROGRESS until collected."""
    _seed_workflow(fake_supabase)
    client.post(
        "/api/collections/start",
        json={"route_key": "route-phase7-test", "vehicle_id": "VEH_01"},
    )

    c_second = client.post(
        "/api/collections/collect",
        json={"route_key": "route-phase7-test", "vehicle_id": "VEH_01", "bin_id": "BIN_02"},
    )
    assert c_second.status_code == 200
    d2 = c_second.get_json()["data"]
    assert d2["vehicle_status"] == "IN_PROGRESS"
    veh1 = next(v for v in d2["route"]["vehicles"] if v["vehicle_id"] == "VEH_01")
    stops = {s["bin_id"]: s["collection_status"] for s in veh1["stops"]}
    assert stops == {"BIN_01": "IN_PROGRESS", "BIN_02": "COLLECTED"}

    c_first = client.post(
        "/api/collections/collect",
        json={"route_key": "route-phase7-test", "vehicle_id": "VEH_01", "bin_id": "BIN_01"},
    )
    assert c_first.status_code == 200
    assert c_first.get_json()["data"]["vehicle_status"] == "COLLECTED"
    assert c_first.get_json()["data"]["route_status"] == "completed"


def test_same_timestamp_tie_breaking_returns_latest_zero_reading(client, fake_supabase):
    """When a reset 0% reading shares recorded_at with an older reading, id tie-breaks to 0%."""
    latest_ts = max(
        r["recorded_at"] for r in fake_supabase.tables["sensor_readings"] if r["bin_id"] == "BIN_01"
    )
    next_id = max(r["id"] for r in fake_supabase.tables["sensor_readings"]) + 1
    fake_supabase.tables["sensor_readings"].append({
        "id": next_id,
        "bin_id": "BIN_01",
        "fill_level": 0.0,
        "recorded_at": latest_ts,
    })

    bins = client.get("/api/bins").get_json()["data"]
    bin1 = next(b for b in bins if b["id"] == "BIN_01")
    assert bin1["current_fill"] == 0.0
    assert bin1["priority"] == "NORMAL"


def test_collection_history_filters_and_validation(client, fake_supabase):
    _seed_workflow(fake_supabase)
    client.post(
        "/api/collections/start",
        json={"route_key": "route-phase7-test", "vehicle_id": "VEH_01"},
    )
    client.post(
        "/api/collections/start",
        json={"route_key": "route-phase7-test", "vehicle_id": "VEH_02"},
    )
    client.post(
        "/api/collections/collect",
        json={"route_key": "route-phase7-test", "vehicle_id": "VEH_01", "bin_id": "BIN_01"},
    )
    client.post(
        "/api/collections/collect",
        json={"route_key": "route-phase7-test", "vehicle_id": "VEH_02", "bin_id": "BIN_03"},
    )

    by_veh = client.get("/api/collections/history?vehicle_id=VEH_02").get_json()["data"]
    assert by_veh["count"] == 1
    assert by_veh["records"][0]["bin_id"] == "BIN_03"

    by_bin = client.get("/api/collections/history?bin_id=BIN_01").get_json()["data"]
    assert by_bin["count"] == 1
    assert by_bin["records"][0]["vehicle_id"] == "VEH_01"

    limited = client.get("/api/collections/history?limit=1").get_json()["data"]
    assert limited["count"] == 1

    assert client.get("/api/collections/history?limit=abc").status_code == 400
    assert client.get("/api/collections/history?limit=0").status_code == 400
    assert client.get("/api/collections/history?limit=501").status_code == 400


def test_collection_endpoints_reject_invalid_payloads(client):
    assert client.post("/api/collections/start", data="bad", content_type="application/json").status_code == 400
    assert client.post("/api/collections/start", json={"route_key": "r1"}).status_code == 400
    assert client.post("/api/collections/start", json={"vehicle_id": "VEH_01"}).status_code == 400

    assert client.post("/api/collections/collect", data="bad", content_type="application/json").status_code == 400
    assert client.post("/api/collections/collect", json={"route_key": "r1", "vehicle_id": "VEH_01"}).status_code == 400
    assert client.post("/api/collections/collect", json={"route_key": "", "vehicle_id": "VEH_01", "bin_id": "BIN_01"}).status_code == 400


def test_reoptimize_after_collection_excludes_emptied_bins(client, fake_supabase, tmp_path, monkeypatch):
    """After collecting an assigned bin (reset to 0%), re-optimization excludes it."""
    csv_path = tmp_path / "optimized_routes.csv"
    monkeypatch.setattr("backend.services.optimization_service.OPTIMIZED_ROUTES_CSV_PATH", csv_path)

    opt1 = client.post("/api/routes/optimize").get_json()["data"]
    route_key = opt1["route_key"]
    assigned_1 = {r["bin_id"] for r in opt1["route_records"]}
    assert assigned_1 == {"BIN_01", "BIN_02"}

    # Start and collect every vehicle assigned in opt1
    for veh in opt1["vehicles"]:
        if not veh.get("stops"):
            continue
        vid = veh["vehicle_id"]
        assert client.post(
            "/api/collections/start",
            json={"route_key": route_key, "vehicle_id": vid},
        ).status_code == 200
        for stop in veh["stops"]:
            assert client.post(
                "/api/collections/collect",
                json={"route_key": route_key, "vehicle_id": vid, "bin_id": stop["bin_id"]},
            ).status_code == 200

    # Collection priority endpoint must also handle mixed ISO8601 timestamps after 0% reset
    prio_resp = client.get("/api/collection-priority")
    assert prio_resp.status_code == 200
    prio_map = {b["bin_id"]: b for b in prio_resp.get_json()["data"]["bins"]}
    assert prio_map["BIN_01"]["current_fill"] == 0.0
    assert prio_map["BIN_01"]["status"] == "NOT_INCREASING"

    # Re-optimize: emptied bins (0%, non-increasing) should no longer be selected
    opt2_resp = client.post("/api/routes/optimize")
    assert opt2_resp.status_code == 200
    opt2 = opt2_resp.get_json()["data"]
    assert opt2["status"] == "no_bins_to_collect"
    assert opt2["summary"]["assigned_bins"] == 0
    assert len(fake_supabase.tables["bins"]) == 4


def test_dynamic_vehicle_tracking_and_reoptimization_from_collected_bin(client, fake_supabase):
    """Tests 1–6: Vehicle moves to each collected bin, re-optimizes remaining stops
    using open-path OR-Tools from current position, excludes collected bins,
    and persists state across GET /api/routes & GET /api/collections refreshes."""
    from backend.config import get_simulated_vehicle_start

    # Add BIN_05 very close to BIN_01 (12.9718, 77.5948) and keep BIN_02 farther north (12.9750, 77.6000)
    fake_supabase.tables["bins"].append({
        "id": "BIN_05",
        "latitude": 12.9718,
        "longitude": 77.5948,
        "capacity_litres": 100,
        "location_name": "Zone 1 East",
        "is_active": True,
        "created_at": "2026-12-01T00:00:00+00:00",
    })
    start_pos = get_simulated_vehicle_start("VEH_01")

    opt_result = {
        "status": "completed",
        "depot": {"latitude": 12.9716, "longitude": 77.5946},
        "summary": {
            "vehicles_used": 1,
            "assigned_bins": 3,
            "total_collected_litres": 270.0,
            "total_distance_km": 3.5,
        },
        "route_records": [
            {"vehicle_id": "VEH_01", "vehicle_name": "Collection Vehicle 1", "stop_number": 1, "bin_id": "BIN_01", "fill_level": 85.0, "waste_litres": 85.0, "priority": "CRITICAL", "latitude": 12.9716, "longitude": 77.5946},
            # Intentionally place farther BIN_02 before closer BIN_05 in the initial plan
            {"vehicle_id": "VEH_01", "vehicle_name": "Collection Vehicle 1", "stop_number": 2, "bin_id": "BIN_02", "fill_level": 70.0, "waste_litres": 105.0, "priority": "WARNING", "latitude": 12.9750, "longitude": 77.6000},
            {"vehicle_id": "VEH_01", "vehicle_name": "Collection Vehicle 1", "stop_number": 3, "bin_id": "BIN_05", "fill_level": 80.0, "waste_litres": 80.0, "priority": "CRITICAL", "latitude": 12.9718, "longitude": 77.5948},
        ],
        "vehicles": [
            {
                "vehicle_id": "VEH_01",
                "vehicle_name": "Collection Vehicle 1",
                "total_load_litres": 270.0,
                "capacity_litres": 500.0,
                "capacity_utilization_pct": 54.0,
                "distance_km": 3.5,
                "starting_position": start_pos,
                "current_position": dict(start_pos),
                "stops": [
                    {"bin_id": "BIN_01", "stop_number": 1, "priority": "CRITICAL", "waste_litres": 85.0, "fill_level": 85.0, "latitude": 12.9716, "longitude": 77.5946},
                    {"bin_id": "BIN_02", "stop_number": 2, "priority": "WARNING", "waste_litres": 105.0, "fill_level": 70.0, "latitude": 12.9750, "longitude": 77.6000},
                    {"bin_id": "BIN_05", "stop_number": 3, "priority": "CRITICAL", "waste_litres": 80.0, "fill_level": 80.0, "latitude": 12.9718, "longitude": 77.5948},
                ],
            },
        ],
    }
    persist_optimized_routes(opt_result, route_key="route-dyn-track", client=fake_supabase)

    # Test 1: Initial route starts at simulated starting location
    initial = client.get("/api/routes").get_json()["data"]
    veh_init = initial["vehicles"][0]
    assert veh_init["current_position"]["latitude"] == start_pos["latitude"]
    assert veh_init["current_position"]["longitude"] == start_pos["longitude"]
    assert veh_init["current_position"]["source"] == "simulated_start"
    assert veh_init["current_position"]["is_simulated"] is True
    assert veh_init["next_stop_bin_id"] == "BIN_01"

    # Start VEH_01 and collect BIN_01
    assert client.post(
        "/api/collections/start",
        json={"route_key": "route-dyn-track", "vehicle_id": "VEH_01"},
    ).status_code == 200

    c1 = client.post(
        "/api/collections/collect",
        json={"route_key": "route-dyn-track", "vehicle_id": "VEH_01", "bin_id": "BIN_01"},
    )
    assert c1.status_code == 200
    d1 = c1.get_json()["data"]

    # Test 2: Vehicle moved to BIN_01's coordinates (not original simulated start)
    assert d1["current_position"]["latitude"] == 12.9716
    assert d1["current_position"]["longitude"] == 77.5946
    assert d1["current_position"]["source"] == "simulated_stop_tracking"
    assert d1["current_position"]["is_simulated"] is True
    assert d1["current_position"]["last_collected_bin_id"] == "BIN_01"
    assert len(d1["position_history"]) == 1

    # Test 3 & 4: Re-optimized from BIN_01 picks closer BIN_05 BEFORE farther BIN_02, excludes BIN_01
    assert d1["reoptimized"] is True
    assert d1["next_stop_bin_id"] == "BIN_05"
    veh_after_1 = d1["route"]["vehicles"][0]
    remaining_ids = [s["bin_id"] for s in veh_after_1["remaining_stops"]]
    assert "BIN_01" not in remaining_ids
    assert remaining_ids == ["BIN_05", "BIN_02"]
    assert veh_after_1["remaining_stop_count"] == 2
    assert veh_after_1["remaining_distance_km"] > 0

    # Test 5: Simulate page refresh -> GET /api/routes and GET /api/collections preserve position & order
    refreshed = client.get("/api/routes").get_json()["data"]["vehicles"][0]
    assert refreshed["current_position"]["latitude"] == 12.9716
    assert refreshed["current_position"]["longitude"] == 77.5946
    assert refreshed["current_position"]["last_collected_bin_id"] == "BIN_01"
    assert [s["bin_id"] for s in refreshed["remaining_stops"]] == ["BIN_05", "BIN_02"]
    assert refreshed["next_stop_bin_id"] == "BIN_05"
    assert len(refreshed["position_history"]) == 1

    # Test 6: Collect BIN_05 -> vehicle moves to BIN_05, remaining is [BIN_02]
    d2 = client.post(
        "/api/collections/collect",
        json={"route_key": "route-dyn-track", "vehicle_id": "VEH_01", "bin_id": "BIN_05"},
    ).get_json()["data"]
    assert d2["current_position"]["latitude"] == 12.9718
    assert d2["current_position"]["longitude"] == 77.5948
    assert d2["current_position"]["last_collected_bin_id"] == "BIN_05"
    assert [s["bin_id"] for s in d2["route"]["vehicles"][0]["remaining_stops"]] == ["BIN_02"]
    assert len(d2["position_history"]) == 2

    # Collect final bin BIN_02 -> vehicle completes at BIN_02 with 0 remaining distance
    d3 = client.post(
        "/api/collections/collect",
        json={"route_key": "route-dyn-track", "vehicle_id": "VEH_01", "bin_id": "BIN_02"},
    ).get_json()["data"]
    assert d3["vehicle_status"] == "COLLECTED"
    assert d3["route_status"] == "completed"
    assert d3["current_position"]["latitude"] == 12.9750
    assert d3["current_position"]["longitude"] == 77.6000
    assert d3["remaining_stop_count"] == 0
    assert d3["remaining_distance_km"] == 0.0
    assert d3["next_stop_bin_id"] is None
    assert len(d3["position_history"]) == 3


def test_active_route_reoptimization_handles_unavailable_vehicle_and_preserves_history(client, fake_supabase):
    """Test 7: Calling POST /api/routes/optimize on an active route preserves collected
    history and reassigns remaining bins from a vehicle that became unavailable."""
    _seed_workflow(fake_supabase, route_key="route-unavail-test")
    # Start both vehicles and collect BIN_01 on VEH_01
    assert client.post("/api/collections/start", json={"route_key": "route-unavail-test", "vehicle_id": "VEH_01"}).status_code == 200
    assert client.post("/api/collections/start", json={"route_key": "route-unavail-test", "vehicle_id": "VEH_02"}).status_code == 200
    assert client.post(
        "/api/collections/collect",
        json={"route_key": "route-unavail-test", "vehicle_id": "VEH_01", "bin_id": "BIN_01"},
    ).status_code == 200

    # Mark VEH_02 unavailable before re-optimization
    for v in fake_supabase.tables["vehicles"]:
        if v["id"] == "VEH_02":
            v["is_available"] = False

    reopt_resp = client.post("/api/routes/optimize")
    assert reopt_resp.status_code == 200
    reopt = reopt_resp.get_json()["data"]
    assert reopt["reoptimized"] is True
    assert reopt["route_key"] == "route-unavail-test"

    # Collected history for BIN_01 must remain intact
    hist = client.get("/api/collections/history?route_key=route-unavail-test").get_json()["data"]
    assert hist["count"] == 1
    assert hist["records"][0]["bin_id"] == "BIN_01"

    # BIN_03 (formerly on unavailable VEH_02) must be reassigned to an available vehicle
    assigned_map = {
        s["bin_id"]: v["vehicle_id"]
        for v in reopt["vehicles"]
        for s in v["stops"]
    }
    assert assigned_map["BIN_01"] == "VEH_01"
    assert assigned_map["BIN_03"] in ("VEH_01", "VEH_03")
    assert assigned_map["BIN_03"] != "VEH_02"


def test_legacy_route_without_persisted_position_recovers_from_collected_stop(client, fake_supabase):
    """Legacy rows lacking route_data.current_position resolve position from latest collected bin."""
    _seed_workflow(fake_supabase, route_key="route-legacy-pos")
    client.post("/api/collections/start", json={"route_key": "route-legacy-pos", "vehicle_id": "VEH_01"})
    client.post("/api/collections/collect", json={"route_key": "route-legacy-pos", "vehicle_id": "VEH_01", "bin_id": "BIN_01"})

    # Simulate legacy row by removing current_position & position_history from route_data
    for cr in fake_supabase.tables["collection_routes"]:
        if cr["vehicle_id"] == "VEH_01":
            cr["route_data"].pop("current_position", None)
            cr["route_data"].pop("position_history", None)

    veh1 = next(
        v for v in client.get("/api/routes").get_json()["data"]["vehicles"]
        if v["vehicle_id"] == "VEH_01"
    )
    assert veh1["current_position"]["latitude"] == 12.9716
    assert veh1["current_position"]["longitude"] == 77.5946
    assert veh1["current_position"]["source"] == "simulated_stop_tracking"
    assert veh1["current_position"]["last_collected_bin_id"] == "BIN_01"
