"""Service layer for Phase 7 vehicle assignment and collection workflow persistence."""

import hashlib
import logging
import math
from datetime import datetime, timezone
from typing import Any

from backend.config import get_simulated_vehicle_start
from backend.optimization.route_optimizer import (
    haversine,
    solve_remaining_route_from_position,
)
from backend.services.bin_service import (
    NotFoundError,
    ValidationError,
    fetch_all_bins,
    fetch_all_vehicles,
)
from backend.supabase_client import (
    WorkflowPersistenceError,
    get_supabase_client,
    is_missing_table_error,
)

logger = logging.getLogger(__name__)

VALID_VEHICLE_STATUSES = ("PENDING", "IN_PROGRESS", "COLLECTED")
VALID_COLLECTION_STATUSES = ("PENDING", "IN_PROGRESS", "COLLECTED")
VALID_PRIORITIES = ("CRITICAL", "WARNING", "NORMAL")

_VEHICLE_TO_ROUTE_STATUS = {
    "PENDING": "planned",
    "IN_PROGRESS": "in_progress",
    "COLLECTED": "completed",
}

# Average urban waste-collection travel speed (km/h) and service time per stop (min)
AVG_TRUCK_SPEED_KMH = 20.0
STOP_SERVICE_MINUTES = 3.0


class ConflictError(ValueError):
    """Raised when a workflow action conflicts with current state (HTTP 409)."""


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _get_client(client: Any | None = None) -> Any:
    return client if client is not None else get_supabase_client()


def _validate_identifier(value: Any, field_name: str, max_len: int = 128) -> str:
    if not isinstance(value, str):
        raise ValidationError(f"'{field_name}' must be a non-empty string.")
    cleaned = value.strip()
    if not cleaned:
        raise ValidationError(f"'{field_name}' must be a non-empty string.")
    if len(cleaned) > max_len:
        raise ValidationError(
            f"'{field_name}' exceeds maximum allowed length ({max_len})."
        )
    return cleaned


def _handle_workflow_db_error(action: str, exc: Exception) -> WorkflowPersistenceError:
    if is_missing_table_error(exc):
        logger.error("Collection workflow table missing while attempting to %s.", action)
        return WorkflowPersistenceError(
            "Collection workflow persistence is unavailable: required table is missing."
        )
    logger.error("Database error while attempting to %s: %s", action, type(exc).__name__)
    return WorkflowPersistenceError(
        "Collection workflow persistence is unavailable."
    )


def generate_route_key(route_records: list[dict[str, Any]]) -> str:
    """Generate a unique route_key for an optimization run."""
    timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    signature = "|".join(
        sorted(
            f"{r.get('vehicle_id')}:{r.get('stop_number')}:{r.get('bin_id')}"
            for r in route_records
        )
    )
    digest = hashlib.sha256(f"{timestamp}:{signature}".encode("utf-8")).hexdigest()[:8]
    return f"route-{timestamp}-{digest}"


def _estimate_route_minutes(distance_km: float, stop_count: int) -> float:
    travel_minutes = (float(distance_km) / AVG_TRUCK_SPEED_KMH) * 60.0 if distance_km > 0 else 0.0
    return round(travel_minutes + stop_count * STOP_SERVICE_MINUTES, 2)


def _is_valid_coord(value: Any) -> bool:
    if isinstance(value, bool) or value is None or value == "":
        return False
    try:
        num = float(value)
    except (TypeError, ValueError):
        return False
    return math.isfinite(num)


def _extract_valid_position(pos: Any, default_source: str = "simulated_stop_tracking") -> dict[str, Any] | None:
    if not isinstance(pos, dict):
        return None
    lat = pos.get("latitude")
    lon = pos.get("longitude")
    if not (_is_valid_coord(lat) and _is_valid_coord(lon)):
        return None
    source = str(pos.get("source") or default_source)
    return {
        "latitude": float(lat),
        "longitude": float(lon),
        "source": source,
        "is_simulated": bool(pos.get("is_simulated", True)),
        "last_collected_bin_id": pos.get("last_collected_bin_id"),
        "updated_at": pos.get("updated_at"),
    }


def _resolve_vehicle_position(
    vehicle_id: str,
    meta_data: dict[str, Any],
    v_rows: list[dict[str, Any]],
    bin_lookup: dict[str, dict[str, Any]],
) -> tuple[dict[str, Any], dict[str, Any], list[dict[str, Any]]]:
    """Return (current_position, starting_position, position_history) for a vehicle.

    Never claims simulated positions are real GPS. Priority order for current_position:
    1. Persisted `route_data.current_position`.
    2. Latest COLLECTED stop's bin coordinates from `collection_workflows`.
    3. Clearly labeled simulated starting coordinates.
    """
    starting_pos = _extract_valid_position(
        meta_data.get("starting_position"), default_source="simulated_start"
    ) or get_simulated_vehicle_start(vehicle_id)

    raw_history = meta_data.get("position_history")
    position_history = list(raw_history) if isinstance(raw_history, list) else []

    persisted_current = _extract_valid_position(meta_data.get("current_position"))
    if persisted_current is not None:
        return persisted_current, starting_pos, position_history

    # Fallback: derive current position from most recently collected stop
    collected_rows = [
        r for r in v_rows
        if str(r.get("collection_status", "")).upper() == "COLLECTED"
    ]
    if collected_rows:
        collected_rows.sort(
            key=lambda r: (str(r.get("collected_at") or ""), int(r.get("stop_number", 0)))
        )
        for row in reversed(collected_rows):
            bid = str(row.get("bin_id") or "")
            b_info = bin_lookup.get(bid, {})
            if _is_valid_coord(b_info.get("latitude")) and _is_valid_coord(b_info.get("longitude")):
                return (
                    {
                        "latitude": float(b_info["latitude"]),
                        "longitude": float(b_info["longitude"]),
                        "source": "simulated_stop_tracking",
                        "is_simulated": True,
                        "last_collected_bin_id": bid,
                        "updated_at": row.get("collected_at") or row.get("updated_at"),
                    },
                    starting_pos,
                    position_history,
                )

    return dict(starting_pos), starting_pos, position_history


def _compute_remaining_distance_km(
    current_pos: dict[str, Any],
    remaining_stops: list[dict[str, Any]],
) -> float:
    """Compute open-path distance (km) from current position through remaining stops."""
    if not remaining_stops:
        return 0.0
    total_km = 0.0
    prev_lat = float(current_pos["latitude"])
    prev_lon = float(current_pos["longitude"])
    for stop in remaining_stops:
        lat = stop.get("latitude")
        lon = stop.get("longitude")
        if _is_valid_coord(lat) and _is_valid_coord(lon):
            total_km += haversine(prev_lat, prev_lon, float(lat), float(lon))
            prev_lat = float(lat)
            prev_lon = float(lon)
    return round(total_km, 2)


def _persist_route_update(
    client: Any,
    route_row: dict[str, Any],
    route_data: dict[str, Any],
    total_distance_km: float,
    estimated_time_minutes: float,
    status: str | None = None,
) -> None:
    """Persist updated route_data, distance, ETA, and optional status to collection_routes."""
    update_payload: dict[str, Any] = {
        "route_data": route_data,
        "total_distance_km": round(float(total_distance_km), 2),
        "estimated_time_minutes": round(float(estimated_time_minutes), 2),
    }
    if status is not None:
        update_payload["status"] = status
    try:
        (
            client.table("collection_routes")
            .update(update_payload)
            .eq("id", route_row["id"])
            .execute()
        )
    except Exception as exc:
        raise _handle_workflow_db_error("update collection_routes state", exc) from exc


def _derive_vehicle_status(rows: list[dict[str, Any]]) -> str:
    statuses = {str(r.get("vehicle_status", "PENDING")).upper() for r in rows}
    stop_statuses = {str(r.get("collection_status", "PENDING")).upper() for r in rows}

    if stop_statuses and stop_statuses == {"COLLECTED"}:
        return "COLLECTED"
    if "COLLECTED" in statuses and len(statuses) == 1:
        return "COLLECTED"
    if "IN_PROGRESS" in statuses or "IN_PROGRESS" in stop_statuses or "COLLECTED" in stop_statuses:
        return "IN_PROGRESS"
    return "PENDING"


def _derive_route_status(vehicle_statuses: list[str]) -> str:
    """Derive overall route lifecycle status from its vehicles' workflow statuses."""
    if not vehicle_statuses:
        return "NOT_GENERATED"
    normalized = {str(s).upper() for s in vehicle_statuses}
    if normalized == {"COLLECTED"}:
        return "COMPLETED"
    if "IN_PROGRESS" in normalized or "COLLECTED" in normalized:
        return "IN_PROGRESS"
    return "PENDING"


def _compute_progress(rows: list[dict[str, Any]]) -> dict[str, Any]:
    total_bins = len(rows)
    collected_bins = sum(
        1 for r in rows if str(r.get("collection_status", "")).upper() == "COLLECTED"
    )
    in_progress_bins = sum(
        1 for r in rows if str(r.get("collection_status", "")).upper() == "IN_PROGRESS"
    )
    pending_bins = total_bins - collected_bins - in_progress_bins

    total_waste = sum(float(r.get("waste_litres") or 0.0) for r in rows)
    collected_waste = sum(
        float(r.get("waste_litres") or 0.0)
        for r in rows
        if str(r.get("collection_status", "")).upper() == "COLLECTED"
    )

    completion_pct = (
        round((collected_bins / total_bins) * 100.0, 2) if total_bins > 0 else 0.0
    )

    by_vehicle: dict[str, list[dict[str, Any]]] = {}
    for r in rows:
        by_vehicle.setdefault(str(r.get("vehicle_id", "")), []).append(r)

    vehicles_pending = 0
    vehicles_in_progress = 0
    vehicles_collected = 0
    vehicle_statuses: list[str] = []
    for v_rows in by_vehicle.values():
        vs = _derive_vehicle_status(v_rows)
        vehicle_statuses.append(vs)
        if vs == "COLLECTED":
            vehicles_collected += 1
        elif vs == "IN_PROGRESS":
            vehicles_in_progress += 1
        else:
            vehicles_pending += 1

    route_status = _derive_route_status(vehicle_statuses)

    return {
        "route_status": route_status,
        "route_completed": route_status == "COMPLETED",
        "total_bins": total_bins,
        "collected_bins": collected_bins,
        "in_progress_bins": in_progress_bins,
        "pending_bins": pending_bins,
        "total_waste_litres": round(total_waste, 2),
        "collected_waste_litres": round(collected_waste, 2),
        "completion_percentage": completion_pct,
        "vehicles_total": len(by_vehicle),
        "vehicles_pending": vehicles_pending,
        "vehicles_in_progress": vehicles_in_progress,
        "vehicles_collected": vehicles_collected,
    }


def _find_latest_route_key(client: Any) -> str | None:
    try:
        response = (
            client.table("collection_workflows")
            .select("route_key, created_at, id")
            .order("created_at", desc=True)
            .limit(1)
            .execute()
        )
        rows = response.data or []
        return rows[0].get("route_key") if rows else None
    except Exception as exc:
        raise _handle_workflow_db_error("find latest route_key", exc) from exc


def _fetch_workflow_rows(
    client: Any,
    route_key: str | None = None,
    vehicle_id: str | None = None,
) -> list[dict[str, Any]]:
    try:
        query = (
            client.table("collection_workflows")
            .select(
                "id, route_key, vehicle_id, bin_id, stop_number, priority, "
                "waste_litres, vehicle_status, collection_status, "
                "started_at, collected_at, created_at, updated_at"
            )
            .order("stop_number")
        )
        if route_key:
            query = query.eq("route_key", route_key)
        if vehicle_id:
            query = query.eq("vehicle_id", vehicle_id)
        response = query.execute()
        return list(response.data or [])
    except Exception as exc:
        raise _handle_workflow_db_error("fetch collection workflows", exc) from exc


def _fetch_route_metadata_map(
    client: Any,
    route_key: str,
) -> dict[str, dict[str, Any]]:
    """Return vehicle_id -> route record from collection_routes matching route_key."""
    try:
        response = (
            client.table("collection_routes")
            .select(
                "id, vehicle_id, route_data, total_distance_km, "
                "estimated_time_minutes, status, created_at"
            )
            .order("id", desc=True)
            .limit(100)
            .execute()
        )
        mapping: dict[str, dict[str, Any]] = {}
        for row in response.data or []:
            rdata = row.get("route_data") or {}
            if isinstance(rdata, dict) and rdata.get("route_key") == route_key:
                vid = str(row.get("vehicle_id") or "")
                if vid and vid not in mapping:
                    mapping[vid] = row
        return mapping
    except Exception as exc:
        logger.warning(
            "Unable to fetch collection_routes metadata for %s: %s",
            route_key,
            type(exc).__name__,
        )
        return {}


def _build_route_snapshot(
    client: Any,
    route_key: str,
    rows: list[dict[str, Any]],
) -> dict[str, Any]:
    """Build a frontend-compatible route object backed by live Supabase workflow rows."""
    vehicle_lookup = {
        v["id"]: v for v in fetch_all_vehicles(client=client)
    }
    bin_lookup = {
        b["id"]: b for b in fetch_all_bins(client=client)
    }
    route_meta = _fetch_route_metadata_map(client, route_key)

    grouped: dict[str, list[dict[str, Any]]] = {}
    for row in rows:
        grouped.setdefault(str(row["vehicle_id"]), []).append(row)

    vehicles_out: list[dict[str, Any]] = []
    total_distance = 0.0
    total_fleet_capacity = 0.0
    total_load_all = 0.0
    all_route_records: list[dict[str, Any]] = []

    for vehicle_id in sorted(grouped.keys()):
        v_rows = sorted(grouped[vehicle_id], key=lambda r: int(r.get("stop_number", 0)))
        v_info = vehicle_lookup.get(vehicle_id, {})
        meta_row = route_meta.get(vehicle_id, {})
        meta_data = meta_row.get("route_data") if isinstance(meta_row.get("route_data"), dict) else {}
        meta_stops_map = {
            s.get("bin_id"): s
            for s in (meta_data.get("stops") or [])
            if isinstance(s, dict)
        }

        vehicle_cap = (
            float(v_info["capacity_litres"])
            if v_info.get("capacity_litres") is not None
            else (
                float(meta_data["capacity_litres"])
                if meta_data.get("capacity_litres") is not None
                else None
            )
        )
        vehicle_load = round(sum(float(r.get("waste_litres") or 0.0) for r in v_rows), 2)
        util_pct = (
            round((vehicle_load / vehicle_cap) * 100.0, 2)
            if vehicle_cap and vehicle_cap > 0
            else None
        )
        distance_km = (
            round(float(meta_row["total_distance_km"]), 2)
            if meta_row.get("total_distance_km") is not None
            else None
        )
        est_minutes = (
            round(float(meta_row["estimated_time_minutes"]), 2)
            if meta_row.get("estimated_time_minutes") is not None
            else None
        )

        if distance_km is not None:
            total_distance += distance_km
        if vehicle_cap is not None:
            total_fleet_capacity += vehicle_cap
        total_load_all += vehicle_load

        vehicle_status = _derive_vehicle_status(v_rows)
        current_pos, starting_pos, position_history = _resolve_vehicle_position(
            vehicle_id, meta_data, v_rows, bin_lookup
        )
        stops_out: list[dict[str, Any]] = []

        for r in v_rows:
            bid = str(r["bin_id"])
            b_info = bin_lookup.get(bid, {})
            meta_stop = meta_stops_map.get(bid, {})
            lat = b_info.get("latitude") if _is_valid_coord(b_info.get("latitude")) else meta_stop.get("latitude")
            lon = b_info.get("longitude") if _is_valid_coord(b_info.get("longitude")) else meta_stop.get("longitude")
            stop_obj = {
                "id": r.get("id"),
                "route_key": r.get("route_key"),
                "vehicle_id": vehicle_id,
                "vehicle_name": v_info.get("vehicle_name") or meta_data.get("vehicle_name") or vehicle_id,
                "bin_id": bid,
                "stop_number": int(r.get("stop_number", 0)),
                "priority": str(r.get("priority", "NORMAL")).upper(),
                "waste_litres": round(float(r.get("waste_litres") or 0.0), 2),
                "fill_level": meta_stop.get("fill_level"),
                "latitude": lat,
                "longitude": lon,
                "distance_from_prev_km": meta_stop.get("distance_from_prev_km"),
                "cumulative_route_distance_km": meta_stop.get("cumulative_route_distance_km"),
                "vehicle_status": vehicle_status,
                "collection_status": str(r.get("collection_status", "PENDING")).upper(),
                "started_at": r.get("started_at"),
                "collected_at": r.get("collected_at"),
                "updated_at": r.get("updated_at"),
            }
            stops_out.append(stop_obj)
            all_route_records.append(stop_obj)

        remaining_stops = [
            s for s in stops_out if s["collection_status"] != "COLLECTED"
        ]
        collected_stops = [
            s for s in stops_out if s["collection_status"] == "COLLECTED"
        ]
        next_stop = next(
            (s for s in remaining_stops if s["collection_status"] == "IN_PROGRESS"),
            remaining_stops[0] if remaining_stops else None,
        )
        next_stop_bin_id = next_stop["bin_id"] if next_stop else None
        for s in stops_out:
            s["is_next_stop"] = s["bin_id"] == next_stop_bin_id

        # Keep remaining distance consistent with current position and remaining stops
        if vehicle_status == "COLLECTED" or not remaining_stops:
            effective_distance_km = 0.0
            effective_est_minutes = 0.0
        elif distance_km is not None:
            effective_distance_km = distance_km
            effective_est_minutes = (
                est_minutes
                if est_minutes is not None
                else _estimate_route_minutes(effective_distance_km, len(remaining_stops))
            )
        else:
            effective_distance_km = _compute_remaining_distance_km(current_pos, remaining_stops)
            effective_est_minutes = _estimate_route_minutes(effective_distance_km, len(remaining_stops))

        # Recompute total_distance cleanly using effective_distance_km
        if distance_km is not None:
            total_distance = total_distance - distance_km + effective_distance_km
        else:
            total_distance += effective_distance_km

        started_values = [r.get("started_at") for r in v_rows if r.get("started_at")]
        collected_values = [r.get("collected_at") for r in v_rows if r.get("collected_at")]
        v_progress = _compute_progress(v_rows)
        route_table_status = str(
            meta_row.get("status") or _VEHICLE_TO_ROUTE_STATUS.get(vehicle_status, "planned")
        ).lower()

        vehicles_out.append({
            "vehicle_id": vehicle_id,
            "vehicle_name": v_info.get("vehicle_name") or meta_data.get("vehicle_name") or vehicle_id,
            "route_id": meta_row.get("id"),
            "route_status": route_table_status,
            "vehicle_status": vehicle_status,
            "starting_position": starting_pos,
            "current_position": current_pos,
            "position_history": position_history,
            "assigned_bins": [s["bin_id"] for s in stops_out],
            "stops": stops_out,
            "remaining_stops": remaining_stops,
            "remaining_stop_count": len(remaining_stops),
            "collected_stop_count": len(collected_stops),
            "next_stop_bin_id": next_stop_bin_id,
            "total_load_litres": vehicle_load,
            "capacity_litres": round(vehicle_cap, 2) if vehicle_cap is not None else None,
            "capacity_utilization_pct": util_pct,
            "distance_km": effective_distance_km,
            "remaining_distance_km": effective_distance_km,
            "distance_to_last_stop_km": effective_distance_km,
            "estimated_time_minutes": effective_est_minutes,
            "started_at": min(started_values) if started_values else None,
            "completed_at": max(collected_values) if vehicle_status == "COLLECTED" and collected_values else None,
            "progress": v_progress,
        })

    progress = _compute_progress(rows)
    priority_counts = {"CRITICAL": 0, "WARNING": 0, "NORMAL": 0}
    for r in rows:
        p = str(r.get("priority", "")).upper()
        if p in priority_counts:
            priority_counts[p] += 1

    created_values = [r.get("created_at") for r in rows if r.get("created_at")]
    updated_values = [r.get("updated_at") for r in rows if r.get("updated_at")]
    fleet_util_pct = (
        round((total_load_all / total_fleet_capacity) * 100.0, 2)
        if total_fleet_capacity > 0
        else 0.0
    )

    return {
        "status": "available",
        "route_status": progress["route_status"],
        "route_completed": progress["route_completed"],
        "route_key": route_key,
        "generated_at": max(updated_values) if updated_values else (min(created_values) if created_values else None),
        "vehicles": vehicles_out,
        "route_records": all_route_records,
        "progress": progress,
        "summary": {
            "vehicles_used": len(vehicles_out),
            "available_vehicles": len(vehicle_lookup),
            "assigned_bins": progress["total_bins"],
            "selected_bins": progress["total_bins"],
            "total_collected_litres": progress["total_waste_litres"],
            "collected_waste_litres": progress["collected_waste_litres"],
            "total_demand_litres": progress["total_waste_litres"],
            "total_distance_km": round(total_distance, 2),
            "total_fleet_capacity_litres": round(total_fleet_capacity, 2),
            "fleet_utilization_pct": fleet_util_pct,
            "collected_bins": progress["collected_bins"],
            "pending_collections": progress["pending_bins"],
            "in_progress_collections": progress["in_progress_bins"],
            "completion_percentage": progress["completion_percentage"],
            "priority_counts": priority_counts,
        },
    }


def _cleanup_partial_persistence(
    client: Any,
    route_key: str,
    inserted_route_ids: list[Any],
) -> None:
    """Best-effort cleanup if multi-table persistence fails mid-way."""
    try:
        client.table("collection_workflows").delete().eq("route_key", route_key).execute()
    except Exception:
        logger.warning("Cleanup warning: could not roll back collection_workflows for %s", route_key)

    for rid in inserted_route_ids:
        try:
            client.table("route_stops").delete().eq("route_id", rid).execute()
        except Exception:
            logger.warning("Cleanup warning: could not roll back route_stops for route_id=%s", rid)
        try:
            client.table("collection_routes").delete().eq("id", rid).execute()
        except Exception:
            logger.warning("Cleanup warning: could not roll back collection_routes id=%s", rid)


def persist_optimized_routes(
    optimization_result: dict[str, Any],
    route_key: str | None = None,
    client: Any | None = None,
) -> dict[str, Any]:
    """Persist validated optimization results into collection_routes, route_stops, and collection_workflows.

    Preserves stop ordering, links all tables via route_key / route_id, and
    prevents duplicate route records or duplicate bin assignments for the same route_key.
    """
    sb = _get_client(client)
    route_records = optimization_result.get("route_records") or []
    vehicles = [v for v in (optimization_result.get("vehicles") or []) if v.get("stops")]

    if not route_records or not vehicles:
        return {
            "persisted": False,
            "route_key": None,
            "collection_routes_saved": 0,
            "route_stops_saved": 0,
            "collection_workflows_saved": 0,
        }

    key = _validate_identifier(
        route_key or generate_route_key(route_records),
        "route_key",
    )

    # Guard against duplicate writes for the same route_key
    existing_workflows = _fetch_workflow_rows(sb, route_key=key)
    if existing_workflows:
        logger.info("Route key %s already persisted (%d rows); skipping duplicate insert.", key, len(existing_workflows))
        return {
            "persisted": True,
            "already_existed": True,
            "route_key": key,
            "collection_routes_saved": 0,
            "route_stops_saved": 0,
            "collection_workflows_saved": len(existing_workflows),
        }

    # Sanity check against duplicate bin assignments inside the payload itself
    seen_bins: set[str] = set()
    for rec in route_records:
        bid = str(rec.get("bin_id", ""))
        if bid in seen_bins:
            raise ValidationError(f"Duplicate bin assignment detected for '{bid}'.")
        seen_bins.add(bid)

    now_iso = _utc_now_iso()
    inserted_route_ids: list[Any] = []
    stops_saved = 0
    workflow_rows_to_insert: list[dict[str, Any]] = []

    try:
        for vehicle in vehicles:
            vid = str(vehicle["vehicle_id"])
            stops = sorted(vehicle["stops"], key=lambda s: int(s.get("stop_number", 0)))
            distance_km = float(vehicle.get("distance_km") or 0.0)
            est_minutes = _estimate_route_minutes(distance_km, len(stops))

            start_pos = _extract_valid_position(
                vehicle.get("starting_position"), default_source="simulated_start"
            ) or get_simulated_vehicle_start(vid)
            current_pos = _extract_valid_position(
                vehicle.get("current_position"), default_source=start_pos["source"]
            ) or dict(start_pos)

            route_data_payload = {
                "route_key": key,
                "vehicle_name": vehicle.get("vehicle_name"),
                "assigned_bins": [s["bin_id"] for s in stops],
                "stops": stops,
                "starting_position": start_pos,
                "current_position": current_pos,
                "position_history": [],
                "remaining_stop_count": len(stops),
                "remaining_distance_km": round(distance_km, 2),
                "next_stop_bin_id": stops[0]["bin_id"] if stops else None,
                "total_load_litres": vehicle.get("total_load_litres"),
                "capacity_litres": vehicle.get("capacity_litres"),
                "capacity_utilization_pct": vehicle.get("capacity_utilization_pct"),
                "depot": optimization_result.get("depot"),
                "summary": optimization_result.get("summary"),
            }

            route_resp = (
                sb.table("collection_routes")
                .insert({
                    "vehicle_id": vid,
                    "route_data": route_data_payload,
                    "total_distance_km": round(distance_km, 2),
                    "estimated_time_minutes": est_minutes,
                    "status": "planned",
                    "created_at": now_iso,
                })
                .execute()
            )
            created_route = (route_resp.data or [{}])[0]
            route_id = created_route.get("id")
            if route_id is None:
                raise WorkflowPersistenceError("Database did not return an ID for collection_routes.")
            inserted_route_ids.append(route_id)

            route_stops_batch = [
                {
                    "route_id": route_id,
                    "bin_id": str(stop["bin_id"]),
                    "stop_order": int(stop["stop_number"]),
                    "collected": False,
                    "created_at": now_iso,
                }
                for stop in stops
            ]
            sb.table("route_stops").insert(route_stops_batch).execute()
            stops_saved += len(route_stops_batch)

            for stop in stops:
                raw_priority = str(stop.get("priority", "NORMAL")).upper()
                priority = raw_priority if raw_priority in VALID_PRIORITIES else "NORMAL"
                workflow_rows_to_insert.append({
                    "route_key": key,
                    "vehicle_id": vid,
                    "bin_id": str(stop["bin_id"]),
                    "stop_number": int(stop["stop_number"]),
                    "priority": priority,
                    "waste_litres": round(float(stop.get("waste_litres") or 0.0), 2),
                    "vehicle_status": "PENDING",
                    "collection_status": "PENDING",
                    "started_at": None,
                    "collected_at": None,
                    "created_at": now_iso,
                    "updated_at": now_iso,
                })

        sb.table("collection_workflows").insert(workflow_rows_to_insert).execute()
    except WorkflowPersistenceError:
        _cleanup_partial_persistence(sb, key, inserted_route_ids)
        raise
    except Exception as exc:
        _cleanup_partial_persistence(sb, key, inserted_route_ids)
        raise _handle_workflow_db_error("persist optimized routes", exc) from exc

    logger.info(
        "Persisted route_key=%s: %d routes, %d stops, %d workflow rows",
        key,
        len(inserted_route_ids),
        stops_saved,
        len(workflow_rows_to_insert),
    )
    return {
        "persisted": True,
        "already_existed": False,
        "route_key": key,
        "collection_routes_saved": len(inserted_route_ids),
        "route_stops_saved": stops_saved,
        "collection_workflows_saved": len(workflow_rows_to_insert),
    }


def get_collections(
    route_key: str | None = None,
    vehicle_id: str | None = None,
    client: Any | None = None,
) -> dict[str, Any]:
    """Fetch collection workflow assignments, statuses, and progress from Supabase."""
    sb = _get_client(client)
    cleaned_route_key = (
        _validate_identifier(route_key, "route_key") if route_key is not None and route_key != "" else None
    )
    cleaned_vehicle_id = (
        _validate_identifier(vehicle_id, "vehicle_id", max_len=64)
        if vehicle_id is not None and vehicle_id != ""
        else None
    )

    if cleaned_route_key is None:
        cleaned_route_key = _find_latest_route_key(sb)

    if cleaned_route_key is None:
        return {
            "status": "not_generated",
            "route_status": "NOT_GENERATED",
            "route_completed": False,
            "message": "No collection workflows exist yet. Run POST /api/routes/optimize first.",
            "route_key": None,
            "vehicles": [],
            "records": [],
            "progress": _compute_progress([]),
        }

    rows = _fetch_workflow_rows(sb, route_key=cleaned_route_key, vehicle_id=cleaned_vehicle_id)
    if not rows:
        return {
            "status": "not_found",
            "route_status": "NOT_FOUND",
            "route_completed": False,
            "message": "No collection workflow records found for the requested filter.",
            "route_key": cleaned_route_key,
            "vehicles": [],
            "records": [],
            "progress": _compute_progress([]),
        }

    snapshot = _build_route_snapshot(sb, cleaned_route_key, rows)
    return {
        "status": "available",
        "route_status": snapshot["route_status"],
        "route_completed": snapshot["route_completed"],
        "route_key": cleaned_route_key,
        "vehicles": snapshot["vehicles"],
        "records": rows,
        "progress": snapshot["progress"],
        "route": snapshot,
    }


def get_latest_persisted_route_snapshot(client: Any | None = None) -> dict[str, Any] | None:
    """Return the latest route snapshot from Supabase workflows, or None if empty."""
    sb = _get_client(client)
    latest_key = _find_latest_route_key(sb)
    if not latest_key:
        return None
    rows = _fetch_workflow_rows(sb, route_key=latest_key)
    if not rows:
        return None
    return _build_route_snapshot(sb, latest_key, rows)


def _update_collection_route_status(
    client: Any,
    route_key: str,
    vehicle_id: str,
    new_status: str,
) -> dict[str, Any] | None:
    """Update matching collection_routes.status row if present."""
    route_meta = _fetch_route_metadata_map(client, route_key)
    route_row = route_meta.get(vehicle_id)
    if not route_row or route_row.get("id") is None:
        return None
    try:
        (
            client.table("collection_routes")
            .update({"status": new_status})
            .eq("id", route_row["id"])
            .execute()
        )
        return route_row
    except Exception as exc:
        logger.warning(
            "Failed to sync collection_routes.status for route_id=%s: %s",
            route_row.get("id"),
            type(exc).__name__,
        )
        return route_row


def start_vehicle_collection(
    payload: Any,
    client: Any | None = None,
) -> dict[str, Any]:
    """Transition an assigned vehicle's workflow from PENDING to IN_PROGRESS."""
    if not isinstance(payload, dict):
        raise ValidationError("Request body must be a valid JSON object.")

    route_key = _validate_identifier(payload.get("route_key"), "route_key")
    vehicle_id = _validate_identifier(payload.get("vehicle_id"), "vehicle_id", max_len=64)
    sb = _get_client(client)

    # Confirm vehicle exists in Supabase
    vehicles = fetch_all_vehicles(client=sb)
    if not any(v["id"] == vehicle_id for v in vehicles):
        raise NotFoundError(f"Vehicle '{vehicle_id}' does not exist.")

    # Confirm route exists and vehicle has assigned stops
    route_rows = _fetch_workflow_rows(sb, route_key=route_key)
    if not route_rows:
        raise NotFoundError(f"Route '{route_key}' does not exist.")

    vehicle_rows = [r for r in route_rows if r.get("vehicle_id") == vehicle_id]
    if not vehicle_rows:
        raise NotFoundError(
            f"Vehicle '{vehicle_id}' has no assigned bins for route '{route_key}'."
        )

    current_status = _derive_vehicle_status(vehicle_rows)
    if current_status == "IN_PROGRESS":
        raise ConflictError(f"Collection is already in progress for vehicle '{vehicle_id}'.")
    if current_status == "COLLECTED":
        raise ConflictError(f"Collection is already completed for vehicle '{vehicle_id}'.")

    now_iso = _utc_now_iso()
    ordered_rows = sorted(vehicle_rows, key=lambda r: int(r.get("stop_number", 0)))
    first_stop = ordered_rows[0]

    try:
        (
            sb.table("collection_workflows")
            .update({
                "vehicle_status": "IN_PROGRESS",
                "started_at": now_iso,
                "updated_at": now_iso,
            })
            .eq("route_key", route_key)
            .eq("vehicle_id", vehicle_id)
            .execute()
        )
        # Mark the first stop IN_PROGRESS to guide operator sequence
        (
            sb.table("collection_workflows")
            .update({
                "collection_status": "IN_PROGRESS",
                "updated_at": now_iso,
            })
            .eq("route_key", route_key)
            .eq("vehicle_id", vehicle_id)
            .eq("bin_id", first_stop["bin_id"])
            .execute()
        )
    except Exception as exc:
        raise _handle_workflow_db_error("start vehicle collection", exc) from exc

    _update_collection_route_status(sb, route_key, vehicle_id, "in_progress")

    refreshed_rows = _fetch_workflow_rows(sb, route_key=route_key)
    snapshot = _build_route_snapshot(sb, route_key, refreshed_rows)
    logger.info("Started collection for vehicle=%s route_key=%s", vehicle_id, route_key)

    return {
        "route_key": route_key,
        "vehicle_id": vehicle_id,
        "vehicle_status": "IN_PROGRESS",
        "route_status": "in_progress",
        "overall_route_status": snapshot["route_status"],
        "route_completed": snapshot["route_completed"],
        "started_at": now_iso,
        "route": snapshot,
    }


def mark_bin_collected(
    payload: Any,
    client: Any | None = None,
) -> dict[str, Any]:
    """Mark an assigned bin stop as COLLECTED and complete the vehicle if all stops are done."""
    if not isinstance(payload, dict):
        raise ValidationError("Request body must be a valid JSON object.")

    route_key = _validate_identifier(payload.get("route_key"), "route_key")
    vehicle_id = _validate_identifier(payload.get("vehicle_id"), "vehicle_id", max_len=64)
    bin_id = _validate_identifier(payload.get("bin_id"), "bin_id", max_len=64)
    sb = _get_client(client)

    route_rows = _fetch_workflow_rows(sb, route_key=route_key)
    if not route_rows:
        raise NotFoundError(f"Route '{route_key}' does not exist.")

    vehicle_rows = [r for r in route_rows if r.get("vehicle_id") == vehicle_id]
    if not vehicle_rows:
        raise NotFoundError(
            f"Vehicle '{vehicle_id}' has no assigned bins for route '{route_key}'."
        )

    target_row = next((r for r in vehicle_rows if r.get("bin_id") == bin_id), None)
    if target_row is None:
        raise NotFoundError(
            f"Bin '{bin_id}' is not assigned to vehicle '{vehicle_id}' on route '{route_key}'."
        )

    vehicle_status = _derive_vehicle_status(vehicle_rows)
    if vehicle_status == "PENDING":
        raise ConflictError(
            f"Cannot collect bin '{bin_id}' before starting collection for vehicle '{vehicle_id}'."
        )
    if vehicle_status == "COLLECTED":
        raise ConflictError(
            f"All bins for vehicle '{vehicle_id}' are already collected."
        )

    stop_status = str(target_row.get("collection_status", "PENDING")).upper()
    if stop_status == "COLLECTED":
        raise ConflictError(
            f"Bin '{bin_id}' has already been collected by vehicle '{vehicle_id}'."
        )

    now_iso = _utc_now_iso()
    prev_stop_status = target_row.get("collection_status", "PENDING")
    prev_collected_at = target_row.get("collected_at")
    prev_updated_at = target_row.get("updated_at")
    collected_waste_litres = round(float(target_row.get("waste_litres") or 0.0), 2)

    try:
        (
            sb.table("collection_workflows")
            .update({
                "collection_status": "COLLECTED",
                "collected_at": now_iso,
                "updated_at": now_iso,
            })
            .eq("route_key", route_key)
            .eq("vehicle_id", vehicle_id)
            .eq("bin_id", bin_id)
            .execute()
        )
    except Exception as exc:
        raise _handle_workflow_db_error("mark bin collected", exc) from exc

    # Insert a new 0% fill reading to record the emptied bin without deleting history.
    # If this fails, roll back collection_workflows to avoid inconsistent state.
    reset_reading_row = {
        "bin_id": bin_id,
        "fill_level": 0.0,
        "recorded_at": now_iso,
    }
    try:
        reading_resp = sb.table("sensor_readings").insert(reset_reading_row).execute()
        created_reading = (reading_resp.data or [reset_reading_row])[0]
    except Exception as exc:
        logger.error(
            "Failed to record 0%% fill reset reading for bin=%s (%s); rolling back workflow status.",
            bin_id,
            type(exc).__name__,
        )
        try:
            (
                sb.table("collection_workflows")
                .update({
                    "collection_status": prev_stop_status,
                    "collected_at": prev_collected_at,
                    "updated_at": prev_updated_at or now_iso,
                })
                .eq("route_key", route_key)
                .eq("vehicle_id", vehicle_id)
                .eq("bin_id", bin_id)
                .execute()
            )
        except Exception:
            logger.warning(
                "Rollback warning: could not restore collection_workflows for bin=%s route_key=%s",
                bin_id,
                route_key,
            )
        raise _handle_workflow_db_error("reset bin fill level after collection", exc) from exc

    # Sync route_stops.collected = True if a matching collection_routes row exists
    route_meta = _fetch_route_metadata_map(sb, route_key)
    route_row = route_meta.get(vehicle_id)
    meta_data = (
        dict(route_row.get("route_data"))
        if route_row and isinstance(route_row.get("route_data"), dict)
        else {}
    )
    meta_stops_map = {
        str(s.get("bin_id")): dict(s)
        for s in (meta_data.get("stops") or [])
        if isinstance(s, dict) and s.get("bin_id")
    }
    if route_row and route_row.get("id") is not None:
        try:
            (
                sb.table("route_stops")
                .update({"collected": True})
                .eq("route_id", route_row["id"])
                .eq("bin_id", bin_id)
                .execute()
            )
        except Exception as exc:
            logger.warning(
                "Failed to sync route_stops.collected for route_id=%s bin=%s: %s",
                route_row.get("id"),
                bin_id,
                type(exc).__name__,
            )

    # Resolve collected bin coordinates and update tracked vehicle position
    bin_lookup = {b["id"]: b for b in fetch_all_bins(client=sb)}
    vehicle_lookup = {v["id"]: v for v in fetch_all_vehicles(client=sb)}
    collected_bin_info = bin_lookup.get(bin_id, {})
    collected_meta_stop = meta_stops_map.get(bin_id, {})
    _, starting_pos, position_history = _resolve_vehicle_position(
        vehicle_id, meta_data, vehicle_rows, bin_lookup
    )
    collected_lat = (
        float(collected_bin_info["latitude"])
        if _is_valid_coord(collected_bin_info.get("latitude"))
        else (
            float(collected_meta_stop["latitude"])
            if _is_valid_coord(collected_meta_stop.get("latitude"))
            else None
        )
    )
    collected_lon = (
        float(collected_bin_info["longitude"])
        if _is_valid_coord(collected_bin_info.get("longitude"))
        else (
            float(collected_meta_stop["longitude"])
            if _is_valid_coord(collected_meta_stop.get("longitude"))
            else None
        )
    )

    if collected_lat is not None and collected_lon is not None:
        new_position: dict[str, Any] = {
            "latitude": collected_lat,
            "longitude": collected_lon,
            "source": "simulated_stop_tracking",
            "is_simulated": True,
            "last_collected_bin_id": bin_id,
            "updated_at": now_iso,
        }
        position_history = list(position_history) + [{
            "latitude": collected_lat,
            "longitude": collected_lon,
            "bin_id": bin_id,
            "source": "simulated_stop_tracking",
            "recorded_at": now_iso,
        }]
    else:
        new_position, _, position_history = _resolve_vehicle_position(
            vehicle_id, meta_data, vehicle_rows, bin_lookup
        )

    # Determine collected & remaining stops (strictly excluding collected bins)
    collected_rows = [
        r
        for r in vehicle_rows
        if r.get("bin_id") == bin_id
        or str(r.get("collection_status", "PENDING")).upper() == "COLLECTED"
    ]
    remaining = [
        r
        for r in sorted(vehicle_rows, key=lambda x: int(x.get("stop_number", 0)))
        if r.get("bin_id") != bin_id
        and str(r.get("collection_status", "PENDING")).upper() != "COLLECTED"
    ]

    new_vehicle_status = "IN_PROGRESS"
    reoptimized = False
    remaining_distance_km = 0.0
    next_stop_bin_id: str | None = None
    remaining_est_minutes = 0.0

    if not remaining:
        new_vehicle_status = "COLLECTED"
        try:
            (
                sb.table("collection_workflows")
                .update({
                    "vehicle_status": "COLLECTED",
                    "updated_at": now_iso,
                })
                .eq("route_key", route_key)
                .eq("vehicle_id", vehicle_id)
                .execute()
            )
        except Exception as exc:
            raise _handle_workflow_db_error("complete vehicle collection", exc) from exc

        if route_row and route_row.get("id") is not None:
            updated_route_data = dict(meta_data)
            updated_route_data.update({
                "starting_position": starting_pos,
                "current_position": new_position,
                "position_history": position_history,
                "remaining_stop_count": 0,
                "remaining_distance_km": 0.0,
                "next_stop_bin_id": None,
                "last_reoptimized_at": now_iso,
            })
            _persist_route_update(
                sb,
                route_row,
                updated_route_data,
                total_distance_km=0.0,
                estimated_time_minutes=0.0,
                status="completed",
            )
        else:
            _update_collection_route_status(sb, route_key, vehicle_id, "completed")
    else:
        # Dynamically re-optimize remaining uncollected stops from the vehicle's new position
        already_loaded = sum(float(r.get("waste_litres") or 0.0) for r in collected_rows)
        v_info = vehicle_lookup.get(vehicle_id) or {
            "id": vehicle_id,
            "vehicle_name": meta_data.get("vehicle_name") or vehicle_id,
            "capacity_litres": meta_data.get("capacity_litres") or (already_loaded + sum(float(r.get("waste_litres") or 0.0) for r in remaining)),
        }

        remaining_items = []
        for r in remaining:
            rbid = str(r["bin_id"])
            b_info = bin_lookup.get(rbid, {})
            m_stop = meta_stops_map.get(rbid, {})
            lat = b_info.get("latitude") if _is_valid_coord(b_info.get("latitude")) else m_stop.get("latitude")
            lon = b_info.get("longitude") if _is_valid_coord(b_info.get("longitude")) else m_stop.get("longitude")
            remaining_items.append({
                "id": rbid,
                "latitude": lat,
                "longitude": lon,
                "waste_litres": float(r.get("waste_litres") or 0.0),
                "priority": str(r.get("priority", "NORMAL")).upper(),
                "fill_level": m_stop.get("fill_level"),
                "bin_capacity_litres": b_info.get("capacity_litres", m_stop.get("bin_capacity_litres")),
                "prediction_status": m_stop.get("prediction_status"),
                "estimated_hours_to_80": m_stop.get("estimated_hours_to_80"),
            })

        reopt_result = None
        if _is_valid_coord(new_position.get("latitude")) and _is_valid_coord(new_position.get("longitude")):
            try:
                reopt_result = solve_remaining_route_from_position(
                    vehicle=v_info,
                    start_position=(new_position["latitude"], new_position["longitude"]),
                    remaining_bins=remaining_items,
                    already_loaded_litres=already_loaded,
                )
            except Exception as exc:
                logger.warning(
                    "Remaining route re-optimization failed for vehicle=%s: %s",
                    vehicle_id,
                    type(exc).__name__,
                )

        if reopt_result and reopt_result.get("stops"):
            reoptimized = True
            ordered_remaining_stops = reopt_result["stops"]
            unassigned_ids = {u["bin_id"] for u in reopt_result.get("unassigned_bins", [])}
            # Preserve any stop that exceeded capacity in the stop list order so no row is lost
            if unassigned_ids:
                for item in remaining_items:
                    if item["id"] in unassigned_ids:
                        ordered_remaining_stops.append({
                            "bin_id": item["id"],
                            "vehicle_id": vehicle_id,
                            "vehicle_name": v_info.get("vehicle_name") or vehicle_id,
                            "priority": item["priority"],
                            "fill_level": item["fill_level"],
                            "bin_capacity_litres": item["bin_capacity_litres"],
                            "waste_litres": item["waste_litres"],
                            "latitude": item["latitude"],
                            "longitude": item["longitude"],
                            "distance_from_prev_km": None,
                            "cumulative_route_distance_km": None,
                        })

            next_stop_num = max(
                (int(r.get("stop_number", 0)) for r in collected_rows),
                default=0,
            ) + 1
            remaining_distance_km = float(reopt_result["distance_km"])
            remaining_est_minutes = _estimate_route_minutes(
                remaining_distance_km, len(ordered_remaining_stops)
            )
            next_stop_bin_id = ordered_remaining_stops[0]["bin_id"]

            updated_meta_stops_map = dict(meta_stops_map)
            for idx, r_stop in enumerate(ordered_remaining_stops):
                rbid = r_stop["bin_id"]
                new_stop_no = next_stop_num + idx
                new_stop_status = "IN_PROGRESS" if idx == 0 else "PENDING"
                try:
                    (
                        sb.table("collection_workflows")
                        .update({
                            "stop_number": new_stop_no,
                            "collection_status": new_stop_status,
                            "updated_at": now_iso,
                        })
                        .eq("route_key", route_key)
                        .eq("vehicle_id", vehicle_id)
                        .eq("bin_id", rbid)
                        .execute()
                    )
                except Exception as exc:
                    raise _handle_workflow_db_error("update re-optimized stop sequence", exc) from exc

                if route_row and route_row.get("id") is not None:
                    try:
                        (
                            sb.table("route_stops")
                            .update({"stop_order": new_stop_no})
                            .eq("route_id", route_row["id"])
                            .eq("bin_id", rbid)
                            .execute()
                        )
                    except Exception as exc:
                        logger.warning(
                            "Failed to sync route_stops.stop_order for route_id=%s bin=%s: %s",
                            route_row.get("id"),
                            rbid,
                            type(exc).__name__,
                        )

                existing_meta = dict(updated_meta_stops_map.get(rbid) or {})
                existing_meta.update({
                    "bin_id": rbid,
                    "stop_number": new_stop_no,
                    "latitude": r_stop.get("latitude"),
                    "longitude": r_stop.get("longitude"),
                    "distance_from_prev_km": r_stop.get("distance_from_prev_km"),
                    "cumulative_route_distance_km": r_stop.get("cumulative_route_distance_km"),
                })
                updated_meta_stops_map[rbid] = existing_meta

            if route_row and route_row.get("id") is not None:
                merged_stops = sorted(
                    updated_meta_stops_map.values(),
                    key=lambda s: int(s.get("stop_number", 0)),
                )
                updated_route_data = dict(meta_data)
                updated_route_data.update({
                    "starting_position": starting_pos,
                    "current_position": new_position,
                    "position_history": position_history,
                    "stops": merged_stops,
                    "assigned_bins": [s["bin_id"] for s in merged_stops],
                    "remaining_stop_count": len(ordered_remaining_stops),
                    "remaining_distance_km": round(remaining_distance_km, 2),
                    "next_stop_bin_id": next_stop_bin_id,
                    "last_reoptimized_at": now_iso,
                })
                _persist_route_update(
                    sb,
                    route_row,
                    updated_route_data,
                    total_distance_km=remaining_distance_km,
                    estimated_time_minutes=remaining_est_minutes,
                    status="in_progress",
                )
        else:
            # Fallback: advance next PENDING stop to IN_PROGRESS and still persist position
            next_stop = remaining[0]
            next_stop_bin_id = str(next_stop["bin_id"])
            has_in_progress = any(
                str(r.get("collection_status", "")).upper() == "IN_PROGRESS"
                for r in remaining
            )
            if not has_in_progress:
                try:
                    (
                        sb.table("collection_workflows")
                        .update({
                            "collection_status": "IN_PROGRESS",
                            "updated_at": now_iso,
                        })
                        .eq("route_key", route_key)
                        .eq("vehicle_id", vehicle_id)
                        .eq("bin_id", next_stop["bin_id"])
                        .execute()
                    )
                except Exception as exc:
                    logger.warning(
                        "Could not advance next stop %s to IN_PROGRESS: %s",
                        next_stop.get("bin_id"),
                        type(exc).__name__,
                    )
            remaining_distance_km = _compute_remaining_distance_km(new_position, remaining_items)
            remaining_est_minutes = _estimate_route_minutes(remaining_distance_km, len(remaining))
            if route_row and route_row.get("id") is not None:
                updated_route_data = dict(meta_data)
                updated_route_data.update({
                    "starting_position": starting_pos,
                    "current_position": new_position,
                    "position_history": position_history,
                    "remaining_stop_count": len(remaining),
                    "remaining_distance_km": remaining_distance_km,
                    "next_stop_bin_id": next_stop_bin_id,
                })
                _persist_route_update(
                    sb,
                    route_row,
                    updated_route_data,
                    total_distance_km=remaining_distance_km,
                    estimated_time_minutes=remaining_est_minutes,
                    status="in_progress",
                )

    refreshed_rows = _fetch_workflow_rows(sb, route_key=route_key)
    snapshot = _build_route_snapshot(sb, route_key, refreshed_rows)
    logger.info(
        "Collected bin=%s vehicle=%s route_key=%s vehicle_status=%s reoptimized=%s next_stop=%s",
        bin_id,
        vehicle_id,
        route_key,
        new_vehicle_status,
        reoptimized,
        next_stop_bin_id,
    )

    return {
        "route_key": route_key,
        "vehicle_id": vehicle_id,
        "bin_id": bin_id,
        "collection_status": "COLLECTED",
        "vehicle_status": new_vehicle_status,
        "route_status": "completed" if new_vehicle_status == "COLLECTED" else "in_progress",
        "overall_route_status": snapshot["route_status"],
        "route_completed": snapshot["route_completed"],
        "collected_waste_litres": collected_waste_litres,
        "fill_level_reset": 0.0,
        "current_position": new_position,
        "starting_position": starting_pos,
        "position_history": position_history,
        "reoptimized": reoptimized,
        "next_stop_bin_id": next_stop_bin_id,
        "remaining_stop_count": len(remaining),
        "remaining_distance_km": round(remaining_distance_km, 2),
        "reset_reading": {
            "id": created_reading.get("id"),
            "bin_id": created_reading.get("bin_id", bin_id),
            "fill_level": float(created_reading.get("fill_level", 0.0)),
            "recorded_at": created_reading.get("recorded_at", now_iso),
        },
        "collected_at": now_iso,
        "route": snapshot,
    }


def reoptimize_active_routes(
    client: Any | None = None,
    route_key: str | None = None,
) -> dict[str, Any] | None:
    """Re-optimize remaining uncollected stops for an active route using each vehicle's current position.

    Returns None when no active route exists (caller should run fresh optimization).
    Preserves all COLLECTED stops, timestamps, and collection history verbatim.
    Handles unavailable vehicles by reassigning their uncollected stops to available
    vehicles when capacity permits, or reporting them in unassigned_bins.
    """
    sb = _get_client(client)
    active_key = route_key or _find_latest_route_key(sb)
    if not active_key:
        return None

    route_rows = _fetch_workflow_rows(sb, route_key=active_key)
    if not route_rows:
        return None

    has_collected = any(
        str(r.get("collection_status", "")).upper() == "COLLECTED" for r in route_rows
    )
    has_in_progress = any(
        str(r.get("vehicle_status", "")).upper() == "IN_PROGRESS"
        or str(r.get("collection_status", "")).upper() == "IN_PROGRESS"
        for r in route_rows
    )
    has_remaining = any(
        str(r.get("collection_status", "")).upper() != "COLLECTED" for r in route_rows
    )

    if not has_remaining or (not has_collected and not has_in_progress):
        return None

    now_iso = _utc_now_iso()
    bin_lookup = {b["id"]: b for b in fetch_all_bins(client=sb)}
    all_vehicles = fetch_all_vehicles(client=sb)
    vehicle_lookup = {v["id"]: v for v in all_vehicles}
    available_vehicle_ids = {
        v["id"] for v in all_vehicles if v.get("is_available") is True
    }
    route_meta = _fetch_route_metadata_map(sb, active_key)

    grouped: dict[str, list[dict[str, Any]]] = {}
    for row in route_rows:
        grouped.setdefault(str(row["vehicle_id"]), []).append(row)

    unassigned_bins: list[dict[str, Any]] = []
    reassign_pool: list[dict[str, Any]] = []
    vehicle_state: dict[str, dict[str, Any]] = {}

    for vid in sorted(grouped.keys()):
        v_rows = sorted(grouped[vid], key=lambda r: int(r.get("stop_number", 0)))
        route_row = route_meta.get(vid)
        meta_data = (
            dict(route_row.get("route_data"))
            if route_row and isinstance(route_row.get("route_data"), dict)
            else {}
        )
        meta_stops_map = {
            str(s.get("bin_id")): dict(s)
            for s in (meta_data.get("stops") or [])
            if isinstance(s, dict) and s.get("bin_id")
        }
        current_pos, starting_pos, position_history = _resolve_vehicle_position(
            vid, meta_data, v_rows, bin_lookup
        )
        collected_rows = [
            r for r in v_rows if str(r.get("collection_status", "")).upper() == "COLLECTED"
        ]
        remaining_rows = [
            r for r in v_rows if str(r.get("collection_status", "")).upper() != "COLLECTED"
        ]
        already_loaded = sum(float(r.get("waste_litres") or 0.0) for r in collected_rows)
        is_avail = vid in available_vehicle_ids

        vehicle_state[vid] = {
            "route_row": route_row,
            "meta_data": meta_data,
            "meta_stops_map": meta_stops_map,
            "current_pos": current_pos,
            "starting_pos": starting_pos,
            "position_history": position_history,
            "collected_rows": collected_rows,
            "remaining_rows": remaining_rows,
            "already_loaded": already_loaded,
            "is_available": is_avail,
            "was_in_progress": _derive_vehicle_status(v_rows) == "IN_PROGRESS",
        }

        if not is_avail and remaining_rows:
            # Remove uncollected stops from the now-unavailable vehicle and queue for reassignment
            for r in remaining_rows:
                rbid = str(r["bin_id"])
                b_info = bin_lookup.get(rbid, {})
                m_stop = meta_stops_map.get(rbid, {})
                lat = b_info.get("latitude") if _is_valid_coord(b_info.get("latitude")) else m_stop.get("latitude")
                lon = b_info.get("longitude") if _is_valid_coord(b_info.get("longitude")) else m_stop.get("longitude")
                reassign_pool.append({
                    "id": rbid,
                    "original_vehicle_id": vid,
                    "latitude": lat,
                    "longitude": lon,
                    "waste_litres": float(r.get("waste_litres") or 0.0),
                    "priority": str(r.get("priority", "NORMAL")).upper(),
                    "fill_level": m_stop.get("fill_level"),
                    "bin_capacity_litres": b_info.get("capacity_litres", m_stop.get("bin_capacity_litres")),
                    "prediction_status": m_stop.get("prediction_status"),
                    "estimated_hours_to_80": m_stop.get("estimated_hours_to_80"),
                })
                try:
                    (
                        sb.table("collection_workflows")
                        .delete()
                        .eq("route_key", active_key)
                        .eq("vehicle_id", vid)
                        .eq("bin_id", rbid)
                        .execute()
                    )
                except Exception as exc:
                    raise _handle_workflow_db_error("remove uncollected stop from unavailable vehicle", exc) from exc
                if route_row and route_row.get("id") is not None:
                    try:
                        (
                            sb.table("route_stops")
                            .delete()
                            .eq("route_id", route_row["id"])
                            .eq("bin_id", rbid)
                            .execute()
                        )
                    except Exception:
                        pass
            vehicle_state[vid]["remaining_rows"] = []
            # If the unavailable vehicle already collected some stops, mark it completed
            if collected_rows:
                try:
                    (
                        sb.table("collection_workflows")
                        .update({"vehicle_status": "COLLECTED", "updated_at": now_iso})
                        .eq("route_key", active_key)
                        .eq("vehicle_id", vid)
                        .execute()
                    )
                except Exception:
                    pass
                if route_row and route_row.get("id") is not None:
                    updated_meta = dict(meta_data)
                    updated_meta.update({
                        "starting_position": starting_pos,
                        "current_position": current_pos,
                        "position_history": position_history,
                        "remaining_stop_count": 0,
                        "remaining_distance_km": 0.0,
                        "next_stop_bin_id": None,
                        "last_reoptimized_at": now_iso,
                    })
                    _persist_route_update(
                        sb, route_row, updated_meta, 0.0, 0.0, status="completed"
                    )

    # First pass: independently re-optimize each available vehicle from its OWN current position
    for vid, state in vehicle_state.items():
        if not state["is_available"]:
            continue
        remaining_rows = state["remaining_rows"]
        collected_rows = state["collected_rows"]
        route_row = state["route_row"]
        meta_data = state["meta_data"]
        meta_stops_map = state["meta_stops_map"]
        current_pos = state["current_pos"]
        starting_pos = state["starting_pos"]
        position_history = state["position_history"]
        already_loaded = state["already_loaded"]

        if not remaining_rows:
            if route_row and route_row.get("id") is not None:
                updated_meta = dict(meta_data)
                updated_meta.update({
                    "starting_position": starting_pos,
                    "current_position": current_pos,
                    "position_history": position_history,
                    "remaining_stop_count": 0,
                    "remaining_distance_km": 0.0,
                    "next_stop_bin_id": None,
                    "last_reoptimized_at": now_iso,
                })
                _persist_route_update(
                    sb, route_row, updated_meta, 0.0, 0.0,
                    status="completed" if collected_rows else "planned",
                )
            continue

        v_info = vehicle_lookup[vid]
        remaining_items = []
        for r in remaining_rows:
            rbid = str(r["bin_id"])
            b_info = bin_lookup.get(rbid, {})
            m_stop = meta_stops_map.get(rbid, {})
            lat = b_info.get("latitude") if _is_valid_coord(b_info.get("latitude")) else m_stop.get("latitude")
            lon = b_info.get("longitude") if _is_valid_coord(b_info.get("longitude")) else m_stop.get("longitude")
            remaining_items.append({
                "id": rbid,
                "latitude": lat,
                "longitude": lon,
                "waste_litres": float(r.get("waste_litres") or 0.0),
                "priority": str(r.get("priority", "NORMAL")).upper(),
                "fill_level": m_stop.get("fill_level"),
                "bin_capacity_litres": b_info.get("capacity_litres", m_stop.get("bin_capacity_litres")),
                "prediction_status": m_stop.get("prediction_status"),
                "estimated_hours_to_80": m_stop.get("estimated_hours_to_80"),
            })

        reopt = solve_remaining_route_from_position(
            vehicle=v_info,
            start_position=(current_pos["latitude"], current_pos["longitude"]),
            remaining_bins=remaining_items,
            already_loaded_litres=already_loaded,
        )
        ordered_stops = reopt["stops"]
        for u in reopt.get("unassigned_bins", []):
            unassigned_bins.append(u)

        next_stop_num = max(
            (int(r.get("stop_number", 0)) for r in collected_rows),
            default=0,
        ) + 1
        updated_meta_stops = {
            k: v for k, v in meta_stops_map.items()
            if any(str(cr.get("bin_id")) == k for cr in collected_rows)
        }
        for idx, r_stop in enumerate(ordered_stops):
            rbid = r_stop["bin_id"]
            new_stop_no = next_stop_num + idx
            new_stop_status = (
                "IN_PROGRESS" if (idx == 0 and state["was_in_progress"]) else "PENDING"
            )
            try:
                (
                    sb.table("collection_workflows")
                    .update({
                        "stop_number": new_stop_no,
                        "collection_status": new_stop_status,
                        "updated_at": now_iso,
                    })
                    .eq("route_key", active_key)
                    .eq("vehicle_id", vid)
                    .eq("bin_id", rbid)
                    .execute()
                )
            except Exception as exc:
                raise _handle_workflow_db_error("update re-optimized workflow stop", exc) from exc

            if route_row and route_row.get("id") is not None:
                try:
                    (
                        sb.table("route_stops")
                        .update({"stop_order": new_stop_no})
                        .eq("route_id", route_row["id"])
                        .eq("bin_id", rbid)
                        .execute()
                    )
                except Exception:
                    pass

            existing_meta = dict(meta_stops_map.get(rbid) or {})
            existing_meta.update({
                "bin_id": rbid,
                "stop_number": new_stop_no,
                "latitude": r_stop.get("latitude"),
                "longitude": r_stop.get("longitude"),
                "distance_from_prev_km": r_stop.get("distance_from_prev_km"),
                "cumulative_route_distance_km": r_stop.get("cumulative_route_distance_km"),
            })
            updated_meta_stops[rbid] = existing_meta

        dist_km = float(reopt["distance_km"])
        est_min = _estimate_route_minutes(dist_km, len(ordered_stops))
        if route_row and route_row.get("id") is not None:
            merged_stops = sorted(
                updated_meta_stops.values(),
                key=lambda s: int(s.get("stop_number", 0)),
            )
            updated_meta = dict(meta_data)
            updated_meta.update({
                "starting_position": starting_pos,
                "current_position": current_pos,
                "position_history": position_history,
                "stops": merged_stops,
                "assigned_bins": [s["bin_id"] for s in merged_stops],
                "remaining_stop_count": len(ordered_stops),
                "remaining_distance_km": round(dist_km, 2),
                "next_stop_bin_id": reopt["next_stop_bin_id"],
                "last_reoptimized_at": now_iso,
            })
            _persist_route_update(
                sb,
                route_row,
                updated_meta,
                total_distance_km=dist_km,
                estimated_time_minutes=est_min,
                status="in_progress" if state["was_in_progress"] else "planned",
            )

        state["remaining_load"] = float(reopt.get("remaining_load_litres", 0.0))

    # Second pass: report or reassign any stops dropped from unavailable vehicles
    for item in reassign_pool:
        assigned_target = None
        best_dist = float("inf")
        for vid in sorted(available_vehicle_ids):
            v_info = vehicle_lookup[vid]
            cap = float(v_info.get("capacity_litres") or 0.0)
            st = vehicle_state.get(vid)
            used = (
                (st["already_loaded"] + st.get("remaining_load", 0.0))
                if st
                else 0.0
            )
            if used + item["waste_litres"] > cap + 1e-6:
                continue
            pos = (
                st["current_pos"]
                if st
                else get_simulated_vehicle_start(vid)
            )
            if _is_valid_coord(item.get("latitude")) and _is_valid_coord(item.get("longitude")):
                dist = haversine(pos["latitude"], pos["longitude"], float(item["latitude"]), float(item["longitude"]))
            else:
                dist = float("inf")
            if dist < best_dist:
                best_dist = dist
                assigned_target = vid

        if assigned_target is None:
            unassigned_bins.append({
                "bin_id": item["id"],
                "waste_litres": round(item["waste_litres"], 2),
                "priority": item["priority"],
                "reason": "No available vehicle has sufficient remaining capacity after vehicle became unavailable.",
            })
            continue

        # Append to target vehicle workflow & re-optimize target vehicle from its current position
        target_state = vehicle_state.get(assigned_target)
        target_rows = _fetch_workflow_rows(sb, route_key=active_key, vehicle_id=assigned_target)
        target_max_stop = max((int(r.get("stop_number", 0)) for r in target_rows), default=0)
        target_v_status = _derive_vehicle_status(target_rows) if target_rows else "PENDING"
        if target_v_status == "COLLECTED":
            target_v_status = "IN_PROGRESS"

        try:
            sb.table("collection_workflows").insert({
                "route_key": active_key,
                "vehicle_id": assigned_target,
                "bin_id": item["id"],
                "stop_number": target_max_stop + 1,
                "priority": item["priority"],
                "waste_litres": round(item["waste_litres"], 2),
                "vehicle_status": target_v_status,
                "collection_status": "PENDING",
                "started_at": None,
                "collected_at": None,
                "created_at": now_iso,
                "updated_at": now_iso,
            }).execute()
        except Exception as exc:
            raise _handle_workflow_db_error("reassign stop to available vehicle", exc) from exc

        if target_state and target_state.get("route_row"):
            t_route_row = target_state["route_row"]
            try:
                sb.table("route_stops").insert({
                    "route_id": t_route_row["id"],
                    "bin_id": item["id"],
                    "stop_order": target_max_stop + 1,
                    "collected": False,
                    "created_at": now_iso,
                }).execute()
            except Exception:
                pass
            target_state["remaining_load"] = target_state.get("remaining_load", 0.0) + item["waste_litres"]

            # Re-solve this vehicle's remaining route from its current position
            t_rows_updated = _fetch_workflow_rows(sb, route_key=active_key, vehicle_id=assigned_target)
            t_collected = [r for r in t_rows_updated if str(r.get("collection_status", "")).upper() == "COLLECTED"]
            t_remaining = [r for r in t_rows_updated if str(r.get("collection_status", "")).upper() != "COLLECTED"]
            t_pos = target_state["current_pos"]
            t_items = []
            for tr in t_remaining:
                tr_bid = str(tr["bin_id"])
                b_info = bin_lookup.get(tr_bid, {})
                t_items.append({
                    "id": tr_bid,
                    "latitude": b_info.get("latitude", item.get("latitude")),
                    "longitude": b_info.get("longitude", item.get("longitude")),
                    "waste_litres": float(tr.get("waste_litres") or 0.0),
                    "priority": str(tr.get("priority", "NORMAL")).upper(),
                })
            reopt_t = solve_remaining_route_from_position(
                vehicle=vehicle_lookup[assigned_target],
                start_position=(t_pos["latitude"], t_pos["longitude"]),
                remaining_bins=t_items,
                already_loaded_litres=target_state["already_loaded"],
            )
            t_next_no = max((int(r.get("stop_number", 0)) for r in t_collected), default=0) + 1
            t_meta_stops = {
                k: v for k, v in target_state["meta_stops_map"].items()
                if any(str(cr.get("bin_id")) == k for cr in t_collected)
            }
            for idx, r_stop in enumerate(reopt_t["stops"]):
                rbid = r_stop["bin_id"]
                new_no = t_next_no + idx
                sb.table("collection_workflows").update({
                    "stop_number": new_no,
                    "collection_status": "IN_PROGRESS" if (idx == 0 and target_v_status == "IN_PROGRESS") else "PENDING",
                    "updated_at": now_iso,
                }).eq("route_key", active_key).eq("vehicle_id", assigned_target).eq("bin_id", rbid).execute()
                try:
                    sb.table("route_stops").update({"stop_order": new_no}).eq("route_id", t_route_row["id"]).eq("bin_id", rbid).execute()
                except Exception:
                    pass
                t_meta_stops[rbid] = {
                    **dict(target_state["meta_stops_map"].get(rbid) or {}),
                    "bin_id": rbid,
                    "stop_number": new_no,
                    "latitude": r_stop.get("latitude"),
                    "longitude": r_stop.get("longitude"),
                    "distance_from_prev_km": r_stop.get("distance_from_prev_km"),
                    "cumulative_route_distance_km": r_stop.get("cumulative_route_distance_km"),
                }
            updated_meta = dict(target_state["meta_data"])
            merged = sorted(t_meta_stops.values(), key=lambda s: int(s.get("stop_number", 0)))
            updated_meta.update({
                "current_position": t_pos,
                "stops": merged,
                "assigned_bins": [s["bin_id"] for s in merged],
                "remaining_stop_count": len(reopt_t["stops"]),
                "remaining_distance_km": float(reopt_t["distance_km"]),
                "next_stop_bin_id": reopt_t["next_stop_bin_id"],
                "last_reoptimized_at": now_iso,
            })
            _persist_route_update(
                sb,
                t_route_row,
                updated_meta,
                total_distance_km=float(reopt_t["distance_km"]),
                estimated_time_minutes=_estimate_route_minutes(float(reopt_t["distance_km"]), len(reopt_t["stops"])),
                status="in_progress" if target_v_status == "IN_PROGRESS" else "planned",
            )

    refreshed_rows = _fetch_workflow_rows(sb, route_key=active_key)
    snapshot = _build_route_snapshot(sb, active_key, refreshed_rows)
    snapshot["status"] = "completed"
    snapshot["reoptimized"] = True
    snapshot["optimized_at"] = now_iso
    snapshot["unassigned_bins"] = unassigned_bins
    snapshot["persistence"] = {
        "persisted": True,
        "reoptimized": True,
        "route_key": active_key,
    }
    snapshot["validation"] = {
        "is_valid": True,
        "errors": [],
        "checks": [
            {
                "name": "Active route re-optimized from current vehicle positions",
                "passed": True,
                "detail": (
                    f"{snapshot['progress']['collected_bins']} collected preserved, "
                    f"{snapshot['progress']['total_bins'] - snapshot['progress']['collected_bins']} remaining"
                ),
            }
        ],
    }
    return snapshot


def get_collection_history(
    route_key: str | None = None,
    vehicle_id: str | None = None,
    bin_id: str | None = None,
    limit: int = 100,
    client: Any | None = None,
) -> dict[str, Any]:
    """Return completed collection records from collection_workflows (newest first)."""
    if limit < 1 or limit > 500:
        raise ValidationError("'limit' must be between 1 and 500.")

    sb = _get_client(client)
    cleaned_route_key = (
        _validate_identifier(route_key, "route_key")
        if route_key is not None and route_key != ""
        else None
    )
    cleaned_vehicle_id = (
        _validate_identifier(vehicle_id, "vehicle_id", max_len=64)
        if vehicle_id is not None and vehicle_id != ""
        else None
    )
    cleaned_bin_id = (
        _validate_identifier(bin_id, "bin_id", max_len=64)
        if bin_id is not None and bin_id != ""
        else None
    )

    try:
        query = (
            sb.table("collection_workflows")
            .select(
                "id, route_key, vehicle_id, bin_id, stop_number, priority, "
                "waste_litres, vehicle_status, collection_status, collected_at, updated_at"
            )
            .eq("collection_status", "COLLECTED")
            .order("collected_at", desc=True)
        )
        if cleaned_route_key:
            query = query.eq("route_key", cleaned_route_key)
        if cleaned_vehicle_id:
            query = query.eq("vehicle_id", cleaned_vehicle_id)
        if cleaned_bin_id:
            query = query.eq("bin_id", cleaned_bin_id)
        response = query.limit(limit).execute()
        rows = list(response.data or [])
    except Exception as exc:
        raise _handle_workflow_db_error("fetch collection history", exc) from exc

    records = [
        {
            "id": r.get("id"),
            "route_key": r.get("route_key"),
            "vehicle_id": r.get("vehicle_id"),
            "bin_id": r.get("bin_id"),
            "stop_number": r.get("stop_number"),
            "priority": str(r.get("priority", "NORMAL")).upper(),
            "waste_litres": round(float(r.get("waste_litres") or 0.0), 2),
            "vehicle_status": str(r.get("vehicle_status", "PENDING")).upper(),
            "collection_status": str(r.get("collection_status", "COLLECTED")).upper(),
            "collected_at": r.get("collected_at"),
            "updated_at": r.get("updated_at"),
        }
        for r in rows
    ]

    total_collected_waste = round(sum(r["waste_litres"] for r in records), 2)
    return {
        "count": len(records),
        "total_collected_waste_litres": total_collected_waste,
        "records": records,
    }


def get_collection_statistics(client: Any | None = None) -> dict[str, Any]:
    """Compute live collection workflow statistics from Supabase."""
    sb = _get_client(client)
    latest_key = _find_latest_route_key(sb)
    if not latest_key:
        return {
            "route_key": None,
            "route_status": "NOT_GENERATED",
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
        }

    rows = _fetch_workflow_rows(sb, route_key=latest_key)
    progress = _compute_progress(rows)

    vehicles = fetch_all_vehicles(client=sb)
    available_cap = sum(
        float(v["capacity_litres"])
        for v in vehicles
        if v.get("is_available") is True and v.get("capacity_litres") is not None
    )
    util_pct = (
        round((progress["total_waste_litres"] / available_cap) * 100.0, 2)
        if available_cap > 0
        else 0.0
    )

    return {
        "route_key": latest_key,
        "route_status": progress["route_status"],
        "route_completed": progress["route_completed"],
        "total_assigned_bins": progress["total_bins"],
        "collected_bins": progress["collected_bins"],
        "pending_collections": progress["pending_bins"],
        "in_progress_collections": progress["in_progress_bins"],
        "total_waste_litres": progress["total_waste_litres"],
        "collected_waste_litres": progress["collected_waste_litres"],
        "completion_percentage": progress["completion_percentage"],
        "vehicle_capacity_utilization_pct": util_pct,
        "vehicles": {
            "total": progress["vehicles_total"],
            "pending": progress["vehicles_pending"],
            "in_progress": progress["vehicles_in_progress"],
            "collected": progress["vehicles_collected"],
        },
    }
