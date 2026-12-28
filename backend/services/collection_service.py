"""Service layer for Phase 7 vehicle assignment and collection workflow persistence."""

import hashlib
import logging
from datetime import datetime, timezone
from typing import Any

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
        stops_out: list[dict[str, Any]] = []

        for r in v_rows:
            bid = str(r["bin_id"])
            b_info = bin_lookup.get(bid, {})
            meta_stop = meta_stops_map.get(bid, {})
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
                "latitude": meta_stop.get("latitude", b_info.get("latitude")),
                "longitude": meta_stop.get("longitude", b_info.get("longitude")),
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
            "assigned_bins": [s["bin_id"] for s in stops_out],
            "stops": stops_out,
            "total_load_litres": vehicle_load,
            "capacity_litres": round(vehicle_cap, 2) if vehicle_cap is not None else None,
            "capacity_utilization_pct": util_pct,
            "distance_km": distance_km,
            "distance_to_last_stop_km": distance_km,
            "estimated_time_minutes": est_minutes,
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

            route_data_payload = {
                "route_key": key,
                "vehicle_name": vehicle.get("vehicle_name"),
                "assigned_bins": [s["bin_id"] for s in stops],
                "stops": stops,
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

    # Determine remaining stops for this vehicle
    remaining = [
        r
        for r in sorted(vehicle_rows, key=lambda x: int(x.get("stop_number", 0)))
        if r.get("bin_id") != bin_id
        and str(r.get("collection_status", "PENDING")).upper() != "COLLECTED"
    ]

    new_vehicle_status = "IN_PROGRESS"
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
        _update_collection_route_status(sb, route_key, vehicle_id, "completed")
    else:
        # Advance next PENDING stop to IN_PROGRESS if none is currently IN_PROGRESS
        has_in_progress = any(
            str(r.get("collection_status", "")).upper() == "IN_PROGRESS"
            for r in remaining
        )
        if not has_in_progress:
            next_stop = remaining[0]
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

    refreshed_rows = _fetch_workflow_rows(sb, route_key=route_key)
    snapshot = _build_route_snapshot(sb, route_key, refreshed_rows)
    logger.info(
        "Collected bin=%s vehicle=%s route_key=%s vehicle_status=%s",
        bin_id,
        vehicle_id,
        route_key,
        new_vehicle_status,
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
        "reset_reading": {
            "id": created_reading.get("id"),
            "bin_id": created_reading.get("bin_id", bin_id),
            "fill_level": float(created_reading.get("fill_level", 0.0)),
            "recorded_at": created_reading.get("recorded_at", now_iso),
        },
        "collected_at": now_iso,
        "route": snapshot,
    }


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
