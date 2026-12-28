"""Service layer computing aggregate waste-management statistics."""

import logging
from typing import Any

from backend.services.bin_service import (
    count_readings,
    fetch_all_vehicles,
    get_bins_with_latest_fill,
)
from backend.services.collection_service import get_collection_statistics
from backend.services.optimization_service import get_latest_routes
from backend.services.prediction_service import load_model_metrics
from backend.supabase_client import WorkflowPersistenceError

logger = logging.getLogger(__name__)


def get_statistics(client: Any | None = None) -> dict[str, Any]:
    """Aggregate real-time fleet, bin, reading, workflow, prediction, and route metrics."""
    bins = get_bins_with_latest_fill(client=client)
    vehicles = fetch_all_vehicles(client=client)
    total_readings = count_readings(client=client)
    latest_routes = get_latest_routes(client=client)
    model_metrics = load_model_metrics()

    try:
        collection_stats = get_collection_statistics(client=client)
    except WorkflowPersistenceError as exc:
        logger.warning("Collection workflow stats unavailable: %s", exc)
        collection_stats = {
            "route_key": None,
            "route_status": "UNAVAILABLE",
            "route_completed": False,
            "total_assigned_bins": 0,
            "collected_bins": 0,
            "pending_collections": 0,
            "in_progress_collections": 0,
            "total_waste_litres": 0.0,
            "collected_waste_litres": 0.0,
            "completion_percentage": 0.0,
            "vehicle_capacity_utilization_pct": 0.0,
            "vehicles": {
                "total": 0,
                "pending": 0,
                "in_progress": 0,
                "collected": 0,
            },
            "unavailable": True,
        }

    fills = [b["current_fill"] for b in bins if b["current_fill"] is not None]
    capacities = [b["capacity_litres"] for b in bins if b["capacity_litres"] is not None]
    wastes = [
        b["waste_volume_litres"] for b in bins if b["waste_volume_litres"] is not None
    ]

    priority_breakdown = {"CRITICAL": 0, "WARNING": 0, "NORMAL": 0, "UNKNOWN": 0}
    for b in bins:
        p = b.get("priority", "UNKNOWN")
        priority_breakdown[p] = priority_breakdown.get(p, 0) + 1

    bins_requiring_collection = sum(
        1 for b in bins if b["current_fill"] is not None and b["current_fill"] >= 65.0
    )

    available_vehicles = [v for v in vehicles if v.get("is_available") is True]
    total_fleet_cap = sum(
        float(v["capacity_litres"])
        for v in available_vehicles
        if v.get("capacity_litres") is not None
    )

    return {
        "bins": {
            "total": len(bins),
            "active": sum(1 for b in bins if b.get("is_active") is True),
            "with_readings": len(fills),
            "requiring_collection": bins_requiring_collection,
            "average_fill_level_pct": round(sum(fills) / len(fills), 2) if fills else None,
            "max_fill_level_pct": round(max(fills), 2) if fills else None,
            "min_fill_level_pct": round(min(fills), 2) if fills else None,
            "total_capacity_litres": round(sum(capacities), 2),
            "total_estimated_waste_litres": round(sum(wastes), 2),
            "priority_breakdown": priority_breakdown,
        },
        "vehicles": {
            "total": len(vehicles),
            "available": len(available_vehicles),
            "total_available_capacity_litres": round(total_fleet_cap, 2),
            "capacity_utilization_pct": collection_stats.get(
                "vehicle_capacity_utilization_pct", 0.0
            ),
        },
        "readings": {
            "total": total_readings,
        },
        "collection_workflows": collection_stats,
        "latest_optimization": {
            "status": latest_routes.get("status"),
            "route_key": latest_routes.get("route_key"),
            "generated_at": latest_routes.get("generated_at"),
            "vehicles_used": latest_routes.get("summary", {}).get("vehicles_used", 0),
            "assigned_bins": latest_routes.get("summary", {}).get("assigned_bins", 0),
            "total_collected_litres": latest_routes.get("summary", {}).get(
                "total_collected_litres", 0.0
            ),
        },
        "model_metrics": model_metrics,
    }
