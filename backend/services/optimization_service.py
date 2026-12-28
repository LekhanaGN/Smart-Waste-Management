"""Service layer wrapping the OR-Tools multi-vehicle route optimizer."""

import logging
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import pandas as pd

from backend.config import OPTIMIZED_ROUTES_CSV_PATH, get_simulated_vehicle_start
from backend.optimization.route_optimizer import (
    prepare_bins,
    prepare_vehicles,
    solve_routes,
)
from backend.prediction.time_to_collection import calculate_predictions
from backend.services.bin_service import fetch_all_readings_df
from backend.services.collection_service import (
    get_latest_persisted_route_snapshot,
    persist_optimized_routes,
    reoptimize_active_routes,
)
from backend.supabase_client import WorkflowPersistenceError, get_supabase_client

logger = logging.getLogger(__name__)


def _clean_record_value(val: Any) -> Any:
    if pd.isna(val):
        return None
    if hasattr(val, "item"):
        return val.item()
    return val


def get_latest_routes(
    csv_path: Path | None = None,
    client: Any | None = None,
    prefer_db: bool = True,
) -> dict[str, Any]:
    """Return the latest optimized routes from Supabase workflows (fallback: CSV)."""
    if prefer_db:
        try:
            persisted = get_latest_persisted_route_snapshot(client=client)
            if persisted is not None:
                persisted["source"] = "supabase"
                return persisted
        except WorkflowPersistenceError as exc:
            logger.warning("Falling back to CSV in get_latest_routes: %s", exc)
        except Exception as exc:
            logger.warning(
                "Could not load persisted routes from Supabase (%s); falling back to CSV.",
                type(exc).__name__,
            )

    target = Path(csv_path or OPTIMIZED_ROUTES_CSV_PATH)
    if not target.exists():
        return {
            "status": "not_generated",
            "message": (
                "No optimized routes found yet. Trigger POST /api/routes/optimize "
                "or run backend/optimization/route_optimizer.py."
            ),
            "vehicles": [],
            "route_records": [],
            "summary": {
                "vehicles_used": 0,
                "assigned_bins": 0,
                "total_collected_litres": 0.0,
                "total_distance_km": 0.0,
            },
            "generated_at": None,
            "source_file": str(target),
        }

    df = pd.read_csv(target)
    if df.empty:
        return {
            "status": "empty",
            "message": "The optimized routes file contains no assigned stops.",
            "vehicles": [],
            "route_records": [],
            "summary": {
                "vehicles_used": 0,
                "assigned_bins": 0,
                "total_collected_litres": 0.0,
                "total_distance_km": 0.0,
            },
            "generated_at": datetime.fromtimestamp(
                target.stat().st_mtime, tz=timezone.utc
            ).isoformat(),
            "source_file": str(target),
        }

    records = [
        {k: _clean_record_value(v) for k, v in row.items()}
        for row in df.to_dict(orient="records")
    ]

    vehicles_summary: list[dict[str, Any]] = []
    total_collected = 0.0
    total_distance = 0.0

    for vehicle_id, grp in df.groupby("vehicle_id", sort=True):
        grp_sorted = grp.sort_values("stop_number")
        stops = [
            {k: _clean_record_value(v) for k, v in row.items()}
            for row in grp_sorted.to_dict(orient="records")
        ]
        vehicle_load = float(grp_sorted["waste_litres"].sum())
        vehicle_cap = (
            float(grp_sorted["vehicle_capacity_litres"].iloc[0])
            if "vehicle_capacity_litres" in grp_sorted.columns
            and pd.notna(grp_sorted["vehicle_capacity_litres"].iloc[0])
            else None
        )
        util_pct = (
            float(grp_sorted["vehicle_utilization_pct"].iloc[0])
            if "vehicle_utilization_pct" in grp_sorted.columns
            and pd.notna(grp_sorted["vehicle_utilization_pct"].iloc[0])
            else (
                round((vehicle_load / vehicle_cap) * 100.0, 2)
                if vehicle_cap and vehicle_cap > 0
                else None
            )
        )
        route_distance = (
            float(grp_sorted["cumulative_route_distance_km"].max())
            if "cumulative_route_distance_km" in grp_sorted.columns
            and pd.notna(grp_sorted["cumulative_route_distance_km"].max())
            else None
        )
        total_collected += vehicle_load
        if route_distance is not None:
            total_distance += route_distance

        vehicles_summary.append({
            "vehicle_id": vehicle_id,
            "vehicle_name": str(grp_sorted["vehicle_name"].iloc[0]),
            "assigned_bins": [s["bin_id"] for s in stops],
            "stops": stops,
            "total_load_litres": round(vehicle_load, 2),
            "capacity_litres": round(vehicle_cap, 2) if vehicle_cap is not None else None,
            "capacity_utilization_pct": round(util_pct, 2) if util_pct is not None else None,
            "distance_to_last_stop_km": (
                round(route_distance, 2) if route_distance is not None else None
            ),
        })

    priority_counts = {"CRITICAL": 0, "WARNING": 0, "NORMAL": 0}
    for rec in records:
        key = str(rec.get("priority", "")).upper()
        if key in priority_counts:
            priority_counts[key] += 1

    return {
        "status": "available",
        "vehicles": vehicles_summary,
        "route_records": records,
        "summary": {
            "vehicles_used": len(vehicles_summary),
            "assigned_bins": len(records),
            "total_collected_litres": round(total_collected, 2),
            "distance_to_last_stop_sum_km": round(total_distance, 2),
            "priority_counts": priority_counts,
        },
        "generated_at": datetime.fromtimestamp(
            target.stat().st_mtime, tz=timezone.utc
        ).isoformat(),
        "source_file": str(target),
    }


def run_route_optimization(
    client: Any | None = None,
    save_csv: bool = True,
    csv_path: Path | None = None,
    force_new: bool = False,
) -> dict[str, Any]:
    """Run OR-Tools optimization using live Supabase fill levels and capacities.

    If an active route (IN_PROGRESS or partially collected) already exists and
    `force_new` is False, preserves collected stops/history and re-optimizes each
    available vehicle's remaining uncollected stops from its current tracked position.
    """
    sb = client if client is not None else get_supabase_client()
    target_csv = Path(csv_path or OPTIMIZED_ROUTES_CSV_PATH)

    if not force_new:
        try:
            reoptimized = reoptimize_active_routes(client=sb)
            if reoptimized is not None:
                logger.info(
                    "Active route re-optimized in place: route_key=%s remaining=%s",
                    reoptimized.get("route_key"),
                    reoptimized.get("progress", {}).get("total_bins", 0)
                    - reoptimized.get("progress", {}).get("collected_bins", 0),
                )
                return reoptimized
        except WorkflowPersistenceError:
            raise
        except Exception as exc:
            logger.warning(
                "Could not check active route for re-optimization (%s); proceeding with fresh solve.",
                type(exc).__name__,
            )

    # Compute fresh time-to-collection predictions from live sensor readings
    readings_df = fetch_all_readings_df(client=sb)
    predictions_df = (
        calculate_predictions(readings_df)
        if not readings_df.empty
        else pd.DataFrame(
            columns=[
                "bin_id",
                "current_fill",
                "growth_rate_per_hour",
                "estimated_hours_to_80",
                "status",
            ]
        )
    )

    if predictions_df.empty:
        return {
            "status": "no_bins_to_collect",
            "message": "Insufficient live sensor readings to select bins for collection.",
            "depot": None,
            "vehicles": [],
            "route_records": [],
            "unassigned_bins": [],
            "summary": {
                "total_bins_in_db": 0,
                "selected_bins": 0,
                "assigned_bins": 0,
                "unassigned_bins": 0,
                "available_vehicles": 0,
                "vehicles_used": 0,
                "total_demand_litres": 0.0,
                "total_collected_litres": 0.0,
                "total_fleet_capacity_litres": 0.0,
                "fleet_utilization_pct": 0.0,
                "total_distance_km": 0.0,
                "priority_counts": {"CRITICAL": 0, "WARNING": 0, "NORMAL": 0},
            },
            "validation": {
                "is_valid": True,
                "errors": [],
                "checks": [],
            },
            "output_file": None,
        }

    bins_df, total_bins_in_db, pre_rejected = prepare_bins(
        sb, predictions_df=predictions_df
    )
    vehicles_df = prepare_vehicles(sb)

    start_positions_map = {
        str(vid): get_simulated_vehicle_start(str(vid))
        for vid in vehicles_df["id"].tolist()
    } if not vehicles_df.empty else {}
    vehicle_coords = {
        vid: (pos["latitude"], pos["longitude"])
        for vid, pos in start_positions_map.items()
    }

    result = solve_routes(
        bins=bins_df,
        vehicles=vehicles_df,
        total_bins_in_db=total_bins_in_db,
        pre_rejected=pre_rejected,
        save_csv=save_csv,
        output_file=target_csv,
        vehicle_positions=vehicle_coords or None,
        open_route=bool(vehicle_coords),
    )
    result["optimized_at"] = datetime.now(timezone.utc).isoformat()

    for vehicle in result.get("vehicles", []):
        vid = str(vehicle["vehicle_id"])
        start_pos = start_positions_map.get(vid) or get_simulated_vehicle_start(vid)
        vehicle["starting_position"] = start_pos
        vehicle["current_position"] = dict(start_pos)
        vehicle["position_history"] = []
        vehicle["next_stop_bin_id"] = (
            vehicle["stops"][0]["bin_id"] if vehicle.get("stops") else None
        )
        vehicle["remaining_stop_count"] = len(vehicle.get("stops") or [])
        vehicle["remaining_distance_km"] = vehicle.get("distance_km", 0.0)

    if result.get("status") == "completed" and result.get("validation", {}).get("is_valid"):
        persistence = persist_optimized_routes(result, client=sb)
        result["persistence"] = persistence
        route_key = persistence.get("route_key")
        result["route_key"] = route_key

        # Enrich vehicles/stops with initial workflow status fields for frontend compatibility
        for vehicle in result.get("vehicles", []):
            has_stops = bool(vehicle.get("stops"))
            vehicle["vehicle_status"] = "PENDING" if has_stops else "UNUSED"
            vehicle["distance_to_last_stop_km"] = vehicle.get("distance_km")
            for stop in vehicle.get("stops", []):
                stop["route_key"] = route_key
                stop["vehicle_status"] = "PENDING"
                stop["collection_status"] = "PENDING"
                stop["started_at"] = None
                stop["collected_at"] = None
    else:
        result["route_key"] = None
        result["persistence"] = {
            "persisted": False,
            "route_key": None,
            "collection_routes_saved": 0,
            "route_stops_saved": 0,
            "collection_workflows_saved": 0,
        }

    logger.info(
        "Route optimization finished: status=%s route_key=%s assigned=%s unassigned=%s vehicles_used=%s",
        result["status"],
        result.get("route_key"),
        result["summary"]["assigned_bins"],
        result["summary"]["unassigned_bins"],
        result["summary"]["vehicles_used"],
    )
    return result
