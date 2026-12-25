"""Service layer computing aggregate waste-management statistics."""

from typing import Any

from backend.services.bin_service import (
    count_readings,
    fetch_all_vehicles,
    get_bins_with_latest_fill,
)
from backend.services.optimization_service import get_latest_routes
from backend.services.prediction_service import load_model_metrics


def get_statistics(client: Any | None = None) -> dict[str, Any]:
    """Aggregate real-time fleet, bin, reading, prediction, and route metrics."""
    bins = get_bins_with_latest_fill(client=client)
    vehicles = fetch_all_vehicles(client=client)
    total_readings = count_readings(client=client)
    latest_routes = get_latest_routes()
    model_metrics = load_model_metrics()

    fills = [b["current_fill"] for b in bins if b["current_fill"] is not None]
    capacities = [b["capacity_litres"] for b in bins if b["capacity_litres"] is not None]
    wastes = [
        b["waste_volume_litres"] for b in bins if b["waste_volume_litres"] is not None
    ]

    priority_breakdown = {"CRITICAL": 0, "WARNING": 0, "NORMAL": 0, "UNKNOWN": 0}
    for b in bins:
        p = b.get("priority", "UNKNOWN")
        priority_breakdown[p] = priority_breakdown.get(p, 0) + 1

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
        },
        "readings": {
            "total": total_readings,
        },
        "latest_optimization": {
            "status": latest_routes.get("status"),
            "generated_at": latest_routes.get("generated_at"),
            "vehicles_used": latest_routes.get("summary", {}).get("vehicles_used", 0),
            "assigned_bins": latest_routes.get("summary", {}).get("assigned_bins", 0),
            "total_collected_litres": latest_routes.get("summary", {}).get(
                "total_collected_litres", 0.0
            ),
        },
        "model_metrics": model_metrics,
    }
