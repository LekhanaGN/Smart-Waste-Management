import math
import os
from math import atan2, cos, radians, sin, sqrt
from pathlib import Path

import pandas as pd
from dotenv import load_dotenv
from ortools.constraint_solver import pywrapcp, routing_enums_pb2
from supabase import create_client

# -----------------------------------------
# CONFIGURATION
# -----------------------------------------

BASE_DIR = Path(__file__).resolve().parents[1]
load_dotenv(BASE_DIR / ".env")

PREDICTION_FILE = BASE_DIR / "prediction" / "collection_predictions.csv"
OUTPUT_FILE = Path(__file__).resolve().parent / "optimized_routes.csv"

# Selection thresholds (matches existing prediction workflow)
FILL_SELECTION_THRESHOLD = 65.0
HOURS_TO_80_THRESHOLD = 12.0

# Fill-level priority thresholds (%)
CRITICAL_FILL_THRESHOLD = 80.0
WARNING_FILL_THRESHOLD = 60.0

# Integer scaling for exact OR-Tools capacity constraints (1 litre = 1000 ml)
LITRE_TO_ML = 1000

# Utilization scale (0..1000 represents 0.0%..100.0% in 0.1% steps)
UTILIZATION_SCALE = 1000

# Soft balancing weights (in arc-cost units, i.e., equivalent metres).
# These encourage balanced, multi-vehicle utilization when feasible without
# forcing infeasible assignments or dropping bins:
# - 10 m per 0.1% utilization spread == 100 m per 1% utilization spread.
# - 1 m per 1 m route-distance spread between longest and shortest route.
UTILIZATION_BALANCE_WEIGHT = 10
DISTANCE_BALANCE_WEIGHT = 1

# Disjunction penalties (orders of magnitude above route distance + balance
# costs) so the solver collects every feasible bin and prioritizes higher
# fill-level urgency whenever total fleet capacity is insufficient.
PRIORITY_PENALTIES = {
    "CRITICAL": 1_000_000_000,
    "WARNING": 500_000_000,
    "NORMAL": 100_000_000,
}

# Solver settings
SOLVER_TIME_LIMIT_SECONDS = 10
# Upper bound for the Distance dimension (metres)
MAX_VEHICLE_DISTANCE_METRES = 1_000_000


# -----------------------------------------
# SUPABASE CLIENT & DATA FETCHING
# -----------------------------------------

def get_supabase_client():
    """Initialize and return a Supabase client using environment variables."""
    supabase_url = os.getenv("SUPABASE_URL")
    supabase_key = os.getenv("SUPABASE_KEY")

    if not supabase_url or not supabase_key:
        raise EnvironmentError(
            "Missing SUPABASE_URL or SUPABASE_KEY in backend/.env. "
            "Please configure your environment variables before running."
        )

    return create_client(supabase_url, supabase_key)


def fetch_table(supabase, table_name, columns):
    """Fetch selected columns from a Supabase table into a DataFrame."""
    try:
        response = supabase.table(table_name).select(columns).execute()
    except Exception as exc:
        raise RuntimeError(
            f"Failed to fetch data from Supabase table '{table_name}': {exc}"
        ) from exc

    return pd.DataFrame(response.data or [])


# -----------------------------------------
# DISTANCE & PRIORITY HELPERS
# -----------------------------------------

def haversine(lat1, lon1, lat2, lon2):
    """Return great-circle Haversine distance in kilometres."""
    earth_radius_km = 6371.0

    lat1, lon1, lat2, lon2 = map(radians, [lat1, lon1, lat2, lon2])
    dlat = lat2 - lat1
    dlon = lon2 - lon1

    a = (
        sin(dlat / 2) ** 2
        + cos(lat1) * cos(lat2) * sin(dlon / 2) ** 2
    )
    a = min(1.0, max(0.0, a))

    return earth_radius_km * 2 * atan2(sqrt(a), sqrt(1 - a))


def get_fill_priority(fill_level):
    """Classify collection priority strictly based on current fill level (%)."""
    if fill_level >= CRITICAL_FILL_THRESHOLD:
        return "CRITICAL"
    if fill_level >= WARNING_FILL_THRESHOLD:
        return "WARNING"
    return "NORMAL"


def create_distance_matrix(locations):
    """Build symmetric integer distance matrix in metres from (lat, lon) pairs."""
    matrix = []

    for lat1, lon1 in locations:
        row = []
        for lat2, lon2 in locations:
            distance_km = haversine(lat1, lon1, lat2, lon2)
            row.append(int(round(distance_km * 1000)))
        matrix.append(row)

    return matrix


# -----------------------------------------
# PREPARE BINS & VEHICLES
# -----------------------------------------

def prepare_bins(supabase, predictions_df=None):
    """Fetch bins from Supabase, merge predictions, and select bins to collect."""
    bins = fetch_table(
        supabase,
        "bins",
        "id, latitude, longitude, capacity_litres, is_active",
    )

    if bins.empty:
        raise ValueError("No bin records found in Supabase table 'bins'.")

    required_bin_cols = {"id", "latitude", "longitude", "capacity_litres"}
    missing_bin_cols = required_bin_cols - set(bins.columns)
    if missing_bin_cols:
        raise ValueError(
            f"Supabase 'bins' table is missing required columns: {sorted(missing_bin_cols)}"
        )

    if predictions_df is not None:
        predictions = predictions_df.copy()
    else:
        if not PREDICTION_FILE.exists():
            raise FileNotFoundError(
                f"Prediction file not found at '{PREDICTION_FILE}'. "
                "Run backend/prediction/time_to_collection.py first."
            )
        predictions = pd.read_csv(PREDICTION_FILE)

    if predictions.empty:
        raise ValueError(
            "No prediction records available for route optimization."
        )

    required_pred_cols = {"bin_id", "current_fill", "estimated_hours_to_80"}
    missing_pred_cols = required_pred_cols - set(predictions.columns)
    if missing_pred_cols:
        raise ValueError(
            f"Prediction file is missing required columns: {sorted(missing_pred_cols)}"
        )

    total_bins_count = len(bins)

    # Filter to active bins if the column is available
    if "is_active" in bins.columns:
        bins = bins[bins["is_active"] == True].copy()  # noqa: E712

    # Rename prediction status to avoid ambiguity with fill-level priority
    predictions = predictions.rename(columns={"status": "prediction_status"})

    data = bins.merge(predictions, left_on="id", right_on="bin_id", how="inner")

    # Select bins requiring collection soon (preserves existing selection rule)
    selected = data[
        (data["current_fill"] >= FILL_SELECTION_THRESHOLD)
        | (
            data["estimated_hours_to_80"].notna()
            & (data["estimated_hours_to_80"] <= HOURS_TO_80_THRESHOLD)
        )
    ].copy()

    # Validate selected rows and record any bins rejected for invalid data
    pre_rejected = []
    valid_mask = pd.Series(True, index=selected.index)

    for idx, row in selected.iterrows():
        reasons = []
        if pd.isna(row["latitude"]) or pd.isna(row["longitude"]):
            reasons.append("missing coordinates")
        if pd.isna(row["capacity_litres"]) or float(row["capacity_litres"]) <= 0:
            reasons.append("invalid or non-positive bin capacity")
        if pd.isna(row["current_fill"]) or float(row["current_fill"]) < 0:
            reasons.append("missing or negative fill level")

        if reasons:
            valid_mask.loc[idx] = False
            pre_rejected.append({
                "bin_id": row["id"],
                "fill_level": row.get("current_fill"),
                "waste_litres": None,
                "priority": (
                    get_fill_priority(float(row["current_fill"]))
                    if pd.notna(row["current_fill"])
                    else "UNKNOWN"
                ),
                "reason": "; ".join(reasons),
            })

    selected = selected[valid_mask].copy().reset_index(drop=True)

    # Compute exact waste volume: waste_volume = (fill_level / 100) * capacity_litres
    selected["current_fill"] = selected["current_fill"].astype(float)
    selected["capacity_litres"] = selected["capacity_litres"].astype(float)
    selected["waste_litres_exact"] = (
        selected["current_fill"] / 100.0
    ) * selected["capacity_litres"]

    # Round UP to integer millilitres so OR-Tools never underestimates load
    selected["waste_ml"] = selected["waste_litres_exact"].apply(
        lambda v: int(math.ceil(v * LITRE_TO_ML))
    )
    selected["waste_litres"] = selected["waste_litres_exact"].round(2)

    # Assign priority strictly from current fill level
    selected["priority"] = selected["current_fill"].apply(get_fill_priority)

    if "prediction_status" not in selected.columns:
        selected["prediction_status"] = "UNKNOWN"

    return selected, total_bins_count, pre_rejected


def prepare_vehicles(supabase):
    """Fetch available vehicles from Supabase and validate their capacities."""
    vehicles = fetch_table(
        supabase,
        "vehicles",
        "id, vehicle_name, capacity_litres, is_available",
    )

    if vehicles.empty:
        raise ValueError("No vehicle records found in Supabase table 'vehicles'.")

    required_cols = {"id", "vehicle_name", "capacity_litres", "is_available"}
    missing_cols = required_cols - set(vehicles.columns)
    if missing_cols:
        raise ValueError(
            f"Supabase 'vehicles' table is missing required columns: {sorted(missing_cols)}"
        )

    available = vehicles[vehicles["is_available"] == True].copy()  # noqa: E712
    available = available[
        available["capacity_litres"].notna() & (available["capacity_litres"] > 0)
    ].copy()

    available["capacity_litres"] = available["capacity_litres"].astype(float)
    available["capacity_ml"] = available["capacity_litres"].apply(
        lambda c: int(math.floor(c * LITRE_TO_ML))
    )
    available = available.sort_values("id").reset_index(drop=True)

    return available


# -----------------------------------------
# VALIDATION
# -----------------------------------------

def validate_routes(selected_bins, vehicles, route_records, unassigned_records):
    """Verify route integrity, uniqueness, capacity limits, and completeness."""
    errors = []
    checks = []

    selected_ids = set(selected_bins["id"].tolist())
    valid_vehicle_ids = set(vehicles["id"].tolist())

    bin_lookup = selected_bins.set_index("id")
    vehicle_lookup = vehicles.set_index("id")

    assigned_ids_list = [r["bin_id"] for r in route_records]
    assigned_ids = set(assigned_ids_list)
    unassigned_ids = {r["bin_id"] for r in unassigned_records}

    # 1. No duplicate bin assignments
    duplicates = sorted({b for b in assigned_ids_list if assigned_ids_list.count(b) > 1})
    if duplicates:
        msg = f"Duplicate bin assignments found: {', '.join(duplicates)}"
        errors.append(msg)
        checks.append(("No duplicate bin assignments", False, msg))
    else:
        checks.append(("No duplicate bin assignments", True, "OK"))

    # 2. No invalid bin IDs
    invalid_bins = sorted(assigned_ids - selected_ids)
    if invalid_bins:
        msg = f"Invalid/unselected bin IDs in routes: {', '.join(invalid_bins)}"
        errors.append(msg)
        checks.append(("No invalid bin IDs", False, msg))
    else:
        checks.append(("No invalid bin IDs", True, "OK"))

    # 3. Valid vehicle assignments
    invalid_vehicles = sorted({r["vehicle_id"] for r in route_records} - valid_vehicle_ids)
    if invalid_vehicles:
        msg = f"Invalid or unavailable vehicle IDs in routes: {', '.join(invalid_vehicles)}"
        errors.append(msg)
        checks.append(("Valid vehicle assignments", False, msg))
    else:
        checks.append(("Valid vehicle assignments", True, "OK"))

    # 4. No capacity violations (recomputed directly from source bin data)
    cap_violations = []
    loads_by_vehicle = {}
    for record in route_records:
        vid = record["vehicle_id"]
        bid = record["bin_id"]
        if bid in bin_lookup.index:
            loads_by_vehicle[vid] = loads_by_vehicle.get(vid, 0.0) + float(
                bin_lookup.loc[bid, "waste_litres_exact"]
            )

    for vid, total_load in loads_by_vehicle.items():
        if vid not in vehicle_lookup.index:
            continue
        cap = float(vehicle_lookup.loc[vid, "capacity_litres"])
        if total_load > cap + 1e-6:
            cap_violations.append(
                f"{vid}: {total_load:.2f} L > {cap:.2f} L capacity"
            )

    if cap_violations:
        msg = "Vehicle capacity violations: " + "; ".join(cap_violations)
        errors.append(msg)
        checks.append(("No capacity violations", False, msg))
    else:
        checks.append(("No capacity violations", True, "OK"))

    # 5. All selected bins either assigned or explicitly listed as unassigned
    missing_bins = sorted(selected_ids - (assigned_ids | unassigned_ids))
    overlap_bins = sorted(assigned_ids & unassigned_ids)
    if missing_bins or overlap_bins:
        parts = []
        if missing_bins:
            parts.append(f"unaccounted bins: {', '.join(missing_bins)}")
        if overlap_bins:
            parts.append(f"both assigned and unassigned: {', '.join(overlap_bins)}")
        msg = "; ".join(parts)
        errors.append(msg)
        checks.append(("All selected bins accounted for", False, msg))
    else:
        checks.append((
            "All selected bins accounted for",
            True,
            f"{len(assigned_ids)} assigned, {len(unassigned_ids)} unassigned",
        ))

    return len(errors) == 0, errors, checks


# -----------------------------------------
# OPTIMIZE VEHICLE ROUTES
# -----------------------------------------

OUTPUT_COLUMNS = [
    "vehicle_id",
    "vehicle_name",
    "stop_number",
    "bin_id",
    "fill_level",
    "bin_capacity_litres",
    "waste_litres",
    "priority",
    "prediction_status",
    "estimated_hours_to_80",
    "latitude",
    "longitude",
    "distance_from_prev_km",
    "cumulative_route_distance_km",
    "vehicle_total_load_litres",
    "vehicle_capacity_litres",
    "vehicle_utilization_pct",
]


def solve_remaining_route_from_position(
    vehicle,
    start_position,
    remaining_bins,
    already_loaded_litres=0.0,
):
    """Solve an open-path OR-Tools route for a single vehicle from its current position.

    Uses `start_position` (latitude, longitude) as node 0 and sets return arcs
    to node 0 to zero cost so the vehicle visits remaining uncollected bins
    starting from its current location without returning to the depot or start.
    """
    vehicle_id = str(vehicle["id"])
    vehicle_name = str(vehicle.get("vehicle_name") or vehicle_id)
    vehicle_cap = float(vehicle["capacity_litres"])
    remaining_cap_litres = max(0.0, vehicle_cap - float(already_loaded_litres or 0.0))
    remaining_cap_ml = int(math.floor((remaining_cap_litres + 1e-6) * LITRE_TO_ML))

    if isinstance(remaining_bins, pd.DataFrame):
        df = remaining_bins.copy().reset_index(drop=True)
    else:
        df = pd.DataFrame(list(remaining_bins or []))

    if df.empty:
        return {
            "vehicle_id": vehicle_id,
            "vehicle_name": vehicle_name,
            "start_position": {
                "latitude": float(start_position[0]),
                "longitude": float(start_position[1]),
            },
            "stops": [],
            "unassigned_bins": [],
            "distance_km": 0.0,
            "remaining_load_litres": 0.0,
            "total_load_litres": round(float(already_loaded_litres or 0.0), 2),
            "capacity_litres": round(vehicle_cap, 2),
            "capacity_utilization_pct": (
                round((float(already_loaded_litres or 0.0) / vehicle_cap) * 100.0, 2)
                if vehicle_cap > 0
                else 0.0
            ),
            "next_stop_bin_id": None,
        }

    # Normalize id column name (accept bin_id or id)
    if "id" not in df.columns and "bin_id" in df.columns:
        df["id"] = df["bin_id"]

    # Validate coordinates and compute exact waste volume
    unassigned_pre = []
    valid_rows = []
    for _, row in df.iterrows():
        lat = row.get("latitude")
        lon = row.get("longitude")
        if pd.isna(lat) or pd.isna(lon):
            unassigned_pre.append({
                "bin_id": str(row.get("id", "")),
                "waste_litres": row.get("waste_litres"),
                "priority": str(row.get("priority", "NORMAL")).upper(),
                "reason": "missing coordinates",
            })
            continue
        waste_exact = row.get("waste_litres_exact")
        if waste_exact is None or pd.isna(waste_exact):
            if row.get("waste_litres") is not None and not pd.isna(row.get("waste_litres")):
                waste_exact = float(row["waste_litres"])
            elif row.get("fill_level") is not None and row.get("bin_capacity_litres") is not None:
                waste_exact = (float(row["fill_level"]) / 100.0) * float(row["bin_capacity_litres"])
            elif row.get("current_fill") is not None and row.get("capacity_litres") is not None:
                waste_exact = (float(row["current_fill"]) / 100.0) * float(row["capacity_litres"])
            else:
                waste_exact = 0.0
        waste_exact = max(0.0, float(waste_exact))
        record = dict(row)
        record["id"] = str(row["id"])
        record["latitude"] = float(lat)
        record["longitude"] = float(lon)
        record["waste_litres_exact"] = waste_exact
        record["waste_ml"] = int(math.ceil(waste_exact * LITRE_TO_ML))
        raw_priority = str(row.get("priority") or "").upper()
        if raw_priority not in PRIORITY_PENALTIES:
            fill_val = row.get("fill_level", row.get("current_fill", 0.0))
            raw_priority = get_fill_priority(float(fill_val) if pd.notna(fill_val) else 0.0)
        record["priority"] = raw_priority
        valid_rows.append(record)

    if not valid_rows:
        return {
            "vehicle_id": vehicle_id,
            "vehicle_name": vehicle_name,
            "start_position": {
                "latitude": float(start_position[0]),
                "longitude": float(start_position[1]),
            },
            "stops": [],
            "unassigned_bins": unassigned_pre,
            "distance_km": 0.0,
            "remaining_load_litres": 0.0,
            "total_load_litres": round(float(already_loaded_litres or 0.0), 2),
            "capacity_litres": round(vehicle_cap, 2),
            "capacity_utilization_pct": (
                round((float(already_loaded_litres or 0.0) / vehicle_cap) * 100.0, 2)
                if vehicle_cap > 0
                else 0.0
            ),
            "next_stop_bin_id": None,
        }

    start_lat, start_lon = float(start_position[0]), float(start_position[1])
    locations = [(start_lat, start_lon)] + [(r["latitude"], r["longitude"]) for r in valid_rows]
    distance_matrix = create_distance_matrix(locations)
    # Open-path routing: returning from any stop back to node 0 costs 0 so OR-Tools
    # optimizes the shortest forward path from the vehicle's current position.
    for row_idx in range(1, len(distance_matrix)):
        distance_matrix[row_idx][0] = 0

    demands_ml = [0] + [r["waste_ml"] for r in valid_rows]
    num_locations = len(locations)

    manager = pywrapcp.RoutingIndexManager(num_locations, 1, 0)
    routing = pywrapcp.RoutingModel(manager)

    def distance_callback(from_index, to_index):
        return distance_matrix[manager.IndexToNode(from_index)][manager.IndexToNode(to_index)]

    distance_cb_idx = routing.RegisterTransitCallback(distance_callback)
    routing.SetArcCostEvaluatorOfAllVehicles(distance_cb_idx)

    def demand_callback(from_index):
        return demands_ml[manager.IndexToNode(from_index)]

    demand_cb_idx = routing.RegisterUnaryTransitCallback(demand_callback)
    routing.AddDimensionWithVehicleCapacity(
        demand_cb_idx,
        0,
        [remaining_cap_ml],
        True,
        "Capacity",
    )

    for node in range(1, num_locations):
        penalty = PRIORITY_PENALTIES.get(valid_rows[node - 1]["priority"], PRIORITY_PENALTIES["NORMAL"])
        routing.AddDisjunction([manager.NodeToIndex(node)], penalty)

    search_params = pywrapcp.DefaultRoutingSearchParameters()
    search_params.first_solution_strategy = (
        routing_enums_pb2.FirstSolutionStrategy.PATH_CHEAPEST_ARC
    )
    if len(valid_rows) <= 1:
        search_params.solution_limit = 1
    else:
        search_params.local_search_metaheuristic = (
            routing_enums_pb2.LocalSearchMetaheuristic.GUIDED_LOCAL_SEARCH
        )
        search_params.time_limit.seconds = 1

    solution = routing.SolveWithParameters(search_params)
    if solution is None:
        raise RuntimeError(f"OR-Tools could not solve remaining route for vehicle '{vehicle_id}'.")

    index = routing.Start(0)
    ordered_stops = []
    total_distance_m = 0
    remaining_load_exact = 0.0
    assigned_ids = set()

    while not routing.IsEnd(index):
        prev_index = index
        index = solution.Value(routing.NextVar(index))
        prev_node = manager.IndexToNode(prev_index)
        node = manager.IndexToNode(index)
        if node == 0:
            continue

        leg_distance_m = distance_matrix[prev_node][node]
        total_distance_m += leg_distance_m
        item = valid_rows[node - 1]
        waste_exact = float(item["waste_litres_exact"])
        remaining_load_exact += waste_exact
        assigned_ids.add(item["id"])

        ordered_stops.append({
            "bin_id": item["id"],
            "vehicle_id": vehicle_id,
            "vehicle_name": vehicle_name,
            "priority": item["priority"],
            "fill_level": item.get("fill_level", item.get("current_fill")),
            "bin_capacity_litres": item.get("bin_capacity_litres", item.get("capacity_litres")),
            "waste_litres": round(waste_exact, 2),
            "prediction_status": item.get("prediction_status"),
            "estimated_hours_to_80": item.get("estimated_hours_to_80"),
            "latitude": item["latitude"],
            "longitude": item["longitude"],
            "distance_from_prev_km": round(leg_distance_m / 1000.0, 3),
            "cumulative_route_distance_km": round(total_distance_m / 1000.0, 3),
        })

    unassigned_records = list(unassigned_pre)
    for item in valid_rows:
        if item["id"] in assigned_ids:
            continue
        unassigned_records.append({
            "bin_id": item["id"],
            "waste_litres": round(float(item["waste_litres_exact"]), 2),
            "priority": item["priority"],
            "reason": (
                f"Exceeds remaining vehicle capacity ({remaining_cap_litres:.2f} L available "
                f"on {vehicle_id})"
            ),
        })

    total_load_exact = float(already_loaded_litres or 0.0) + remaining_load_exact
    util_pct = (total_load_exact / vehicle_cap) * 100.0 if vehicle_cap > 0 else 0.0

    return {
        "vehicle_id": vehicle_id,
        "vehicle_name": vehicle_name,
        "start_position": {"latitude": start_lat, "longitude": start_lon},
        "stops": ordered_stops,
        "unassigned_bins": unassigned_records,
        "distance_km": round(total_distance_m / 1000.0, 2),
        "remaining_load_litres": round(remaining_load_exact, 2),
        "total_load_litres": round(total_load_exact, 2),
        "capacity_litres": round(vehicle_cap, 2),
        "capacity_utilization_pct": round(util_pct, 2),
        "next_stop_bin_id": ordered_stops[0]["bin_id"] if ordered_stops else None,
    }


def solve_routes(
    bins,
    vehicles,
    total_bins_in_db=None,
    pre_rejected=None,
    save_csv=True,
    output_file=OUTPUT_FILE,
    vehicle_positions=None,
    open_route=False,
):
    """Solve the capacitated multi-vehicle routing problem and validate results.

    Returns a structured dictionary suitable for both CLI display and REST API
    JSON responses.
    """
    pre_rejected = list(pre_rejected or [])
    total_bins_count = int(total_bins_in_db if total_bins_in_db is not None else len(bins))

    if bins.empty:
        return {
            "status": "no_bins_to_collect",
            "message": "No valid bins currently require collection.",
            "depot": None,
            "vehicles": [],
            "route_records": [],
            "unassigned_bins": pre_rejected,
            "summary": {
                "total_bins_in_db": total_bins_count,
                "selected_bins": 0,
                "assigned_bins": 0,
                "unassigned_bins": len(pre_rejected),
                "available_vehicles": int(len(vehicles)),
                "vehicles_used": 0,
                "total_demand_litres": 0.0,
                "total_collected_litres": 0.0,
                "total_fleet_capacity_litres": (
                    round(float(vehicles["capacity_litres"].sum()), 2)
                    if not vehicles.empty
                    else 0.0
                ),
                "fleet_utilization_pct": 0.0,
                "total_distance_km": 0.0,
                "priority_counts": {"CRITICAL": 0, "WARNING": 0, "NORMAL": 0},
            },
            "validation": {
                "is_valid": True,
                "errors": [],
                "checks": [
                    {"name": "No bins requiring collection", "passed": True, "detail": "OK"}
                ],
            },
            "output_file": None,
        }

    if vehicles.empty:
        bins = bins.copy()
        if "waste_litres_exact" not in bins.columns:
            bins["waste_litres_exact"] = (
                bins["current_fill"].astype(float) / 100.0
            ) * bins["capacity_litres"].astype(float)
        if "priority" not in bins.columns:
            bins["priority"] = bins["current_fill"].astype(float).apply(get_fill_priority)

        unassigned_all = [
            {
                "bin_id": row["id"],
                "fill_level": round(float(row["current_fill"]), 2),
                "waste_litres": round(float(row["waste_litres_exact"]), 2),
                "priority": row["priority"],
                "reason": "No available collection vehicles.",
            }
            for _, row in bins.iterrows()
        ] + pre_rejected
        return {
            "status": "no_available_vehicles",
            "message": "No available collection vehicles found.",
            "depot": None,
            "vehicles": [],
            "route_records": [],
            "unassigned_bins": unassigned_all,
            "summary": {
                "total_bins_in_db": total_bins_count,
                "selected_bins": int(len(bins)),
                "assigned_bins": 0,
                "unassigned_bins": int(len(unassigned_all)),
                "available_vehicles": 0,
                "vehicles_used": 0,
                "total_demand_litres": round(float(bins["waste_litres_exact"].sum()), 2),
                "total_collected_litres": 0.0,
                "total_fleet_capacity_litres": 0.0,
                "fleet_utilization_pct": 0.0,
                "total_distance_km": 0.0,
                "priority_counts": {"CRITICAL": 0, "WARNING": 0, "NORMAL": 0},
            },
            "validation": {
                "is_valid": True,
                "errors": [],
                "checks": [
                    {
                        "name": "All selected bins accounted for",
                        "passed": True,
                        "detail": f"0 assigned, {len(unassigned_all)} unassigned (no vehicles)",
                    }
                ],
            },
            "output_file": None,
        }

    bins = bins.reset_index(drop=True).copy()
    vehicles = vehicles.reset_index(drop=True).copy()

    # Sanity check for duplicate IDs in source data
    if bins["id"].duplicated().any():
        raise ValueError(
            "Duplicate bin IDs detected after merging bins with predictions."
        )
    if vehicles["id"].duplicated().any():
        raise ValueError("Duplicate vehicle IDs detected in Supabase 'vehicles' table.")

    # Ensure computed columns exist if caller passed prepared DataFrames directly
    if "waste_litres_exact" not in bins.columns:
        bins["waste_litres_exact"] = (
            bins["current_fill"].astype(float) / 100.0
        ) * bins["capacity_litres"].astype(float)
    if "waste_ml" not in bins.columns:
        bins["waste_ml"] = bins["waste_litres_exact"].apply(
            lambda v: int(math.ceil(v * LITRE_TO_ML))
        )
    if "priority" not in bins.columns:
        bins["priority"] = bins["current_fill"].astype(float).apply(get_fill_priority)
    if "prediction_status" not in bins.columns:
        bins["prediction_status"] = "UNKNOWN"
    if "estimated_hours_to_80" not in bins.columns:
        bins["estimated_hours_to_80"] = None
    if "capacity_ml" not in vehicles.columns:
        vehicles["capacity_ml"] = vehicles["capacity_litres"].astype(float).apply(
            lambda c: int(math.floor(c * LITRE_TO_ML))
        )

    # Depot: approximate centroid of selected collection bins (kept for metadata/backward compat)
    depot_lat = float(bins["latitude"].mean())
    depot_lon = float(bins["longitude"].mean())

    num_vehicles = len(vehicles)

    # Support explicit per-vehicle starting coordinates (e.g., tracked current positions
    # or simulated starting locations). When omitted, fall back to the shared depot centroid.
    if vehicle_positions:
        start_locations = []
        for _, v_row in vehicles.iterrows():
            vid = str(v_row["id"])
            pos = vehicle_positions.get(vid)
            if pos is not None and len(pos) == 2:
                start_locations.append((float(pos[0]), float(pos[1])))
            else:
                start_locations.append((depot_lat, depot_lon))
        bin_offset = num_vehicles
        locations = start_locations + list(zip(bins["latitude"], bins["longitude"]))
        starts = list(range(num_vehicles))
        ends = list(range(num_vehicles))
        start_node_set = set(starts)
    else:
        bin_offset = 1
        locations = [(depot_lat, depot_lon)] + list(
            zip(bins["latitude"], bins["longitude"])
        )
        starts = None
        ends = None
        start_node_set = {0}

    distance_matrix = create_distance_matrix(locations)
    if open_route:
        for row_idx in range(bin_offset, len(distance_matrix)):
            for start_idx in start_node_set:
                distance_matrix[row_idx][start_idx] = 0

    demands_ml = [0] * bin_offset + bins["waste_ml"].tolist()
    vehicle_capacities_ml = vehicles["capacity_ml"].tolist()
    max_vehicle_cap_litres = float(vehicles["capacity_litres"].max())

    total_demand_litres = float(bins["waste_litres_exact"].sum())
    total_fleet_cap_litres = float(vehicles["capacity_litres"].sum())

    # -------------------------------------
    # OR-TOOLS ROUTING MODEL
    # -------------------------------------

    num_locations = len(locations)

    if starts is not None and ends is not None:
        manager = pywrapcp.RoutingIndexManager(num_locations, num_vehicles, starts, ends)
    else:
        manager = pywrapcp.RoutingIndexManager(num_locations, num_vehicles, 0)
    routing = pywrapcp.RoutingModel(manager)

    def distance_callback(from_index, to_index):
        from_node = manager.IndexToNode(from_index)
        to_node = manager.IndexToNode(to_index)
        return distance_matrix[from_node][to_node]

    distance_callback_index = routing.RegisterTransitCallback(distance_callback)
    routing.SetArcCostEvaluatorOfAllVehicles(distance_callback_index)

    max_distance_bound = max(
        MAX_VEHICLE_DISTANCE_METRES,
        sum(max(row) for row in distance_matrix) * 2,
    )
    routing.AddDimension(
        distance_callback_index,
        0,
        max_distance_bound,
        True,
        "Distance",
    )
    distance_dimension = routing.GetDimensionOrDie("Distance")
    distance_dimension.SetGlobalSpanCostCoefficient(DISTANCE_BALANCE_WEIGHT)

    def demand_callback(from_index):
        node = manager.IndexToNode(from_index)
        return demands_ml[node]

    demand_callback_index = routing.RegisterUnaryTransitCallback(demand_callback)
    routing.AddDimensionWithVehicleCapacity(
        demand_callback_index,
        0,
        vehicle_capacities_ml,
        True,
        "Capacity",
    )

    utilization_callbacks = []
    for cap_ml in vehicle_capacities_ml:
        def make_utilization_callback(vehicle_cap_ml):
            def util_callback(from_index):
                node = manager.IndexToNode(from_index)
                if node in start_node_set:
                    return 0
                return int(round(demands_ml[node] * UTILIZATION_SCALE / vehicle_cap_ml))
            return util_callback

        utilization_callbacks.append(
            routing.RegisterUnaryTransitCallback(make_utilization_callback(cap_ml))
        )

    routing.AddDimensionWithVehicleTransits(
        utilization_callbacks,
        0,
        UTILIZATION_SCALE + len(bins),
        True,
        "Utilization",
    )
    utilization_dimension = routing.GetDimensionOrDie("Utilization")
    utilization_dimension.SetGlobalSpanCostCoefficient(UTILIZATION_BALANCE_WEIGHT)

    for node in range(bin_offset, num_locations):
        priority = bins.iloc[node - bin_offset]["priority"]
        penalty = PRIORITY_PENALTIES.get(priority, PRIORITY_PENALTIES["NORMAL"])
        routing.AddDisjunction([manager.NodeToIndex(node)], penalty)

    search_parameters = pywrapcp.DefaultRoutingSearchParameters()
    search_parameters.first_solution_strategy = (
        routing_enums_pb2.FirstSolutionStrategy.PATH_CHEAPEST_ARC
    )
    search_parameters.local_search_metaheuristic = (
        routing_enums_pb2.LocalSearchMetaheuristic.GUIDED_LOCAL_SEARCH
    )
    search_parameters.time_limit.seconds = SOLVER_TIME_LIMIT_SECONDS

    solution = routing.SolveWithParameters(search_parameters)

    if solution is None:
        raise RuntimeError("No feasible route solution found by OR-Tools.")

    # -------------------------------------
    # EXTRACT ROUTES
    # -------------------------------------

    route_records = []
    vehicle_summaries = []
    total_distance_m = 0
    total_collected_exact = 0.0
    vehicles_used = 0

    for vehicle_index, vehicle in vehicles.iterrows():
        index = routing.Start(vehicle_index)
        route_stops = []
        vehicle_distance_m = 0
        vehicle_load_exact = 0.0
        stop_number = 1
        vehicle_cap = float(vehicle["capacity_litres"])

        while not routing.IsEnd(index):
            prev_index = index
            index = solution.Value(routing.NextVar(index))

            prev_node = manager.IndexToNode(prev_index)
            node = manager.IndexToNode(index)
            leg_distance_m = distance_matrix[prev_node][node]
            vehicle_distance_m += leg_distance_m

            if node in start_node_set:
                continue

            bin_info = bins.iloc[node - bin_offset]
            waste_exact = float(bin_info["waste_litres_exact"])
            vehicle_load_exact += waste_exact

            hours_val = bin_info["estimated_hours_to_80"]
            stop_record = {
                "vehicle_id": vehicle["id"],
                "vehicle_name": vehicle["vehicle_name"],
                "stop_number": stop_number,
                "bin_id": bin_info["id"],
                "fill_level": round(float(bin_info["current_fill"]), 2),
                "bin_capacity_litres": round(float(bin_info["capacity_litres"]), 2),
                "waste_litres": round(waste_exact, 2),
                "priority": bin_info["priority"],
                "prediction_status": (
                    str(bin_info["prediction_status"])
                    if pd.notna(bin_info["prediction_status"])
                    else "UNKNOWN"
                ),
                "estimated_hours_to_80": (
                    round(float(hours_val), 2) if pd.notna(hours_val) else None
                ),
                "latitude": float(bin_info["latitude"]),
                "longitude": float(bin_info["longitude"]),
                "distance_from_prev_km": round(leg_distance_m / 1000.0, 3),
                "cumulative_route_distance_km": round(vehicle_distance_m / 1000.0, 3),
                "vehicle_capacity_litres": round(vehicle_cap, 2),
            }
            route_stops.append(stop_record)
            stop_number += 1

        utilization_pct = (vehicle_load_exact / vehicle_cap) * 100.0 if vehicle_cap > 0 else 0.0
        for rec in route_stops:
            rec["vehicle_total_load_litres"] = round(vehicle_load_exact, 2)
            rec["vehicle_utilization_pct"] = round(utilization_pct, 2)

        route_records.extend(route_stops)
        total_distance_m += vehicle_distance_m
        total_collected_exact += vehicle_load_exact
        if route_stops:
            vehicles_used += 1

        vehicle_summaries.append({
            "vehicle_id": vehicle["id"],
            "vehicle_name": vehicle["vehicle_name"],
            "assigned_bins": [s["bin_id"] for s in route_stops],
            "stops": route_stops,
            "total_load_litres": round(vehicle_load_exact, 2),
            "capacity_litres": round(vehicle_cap, 2),
            "capacity_utilization_pct": round(utilization_pct, 2),
            "distance_km": round(vehicle_distance_m / 1000.0, 2),
        })

    # Identify unassigned bins and reasons
    assigned_ids = {rec["bin_id"] for rec in route_records}
    unassigned_records = []

    for _, bin_info in bins.iterrows():
        if bin_info["id"] in assigned_ids:
            continue

        waste_exact = float(bin_info["waste_litres_exact"])
        if waste_exact > max_vehicle_cap_litres:
            reason = (
                f"Waste volume ({waste_exact:.2f} L) exceeds largest available "
                f"vehicle capacity ({max_vehicle_cap_litres:.2f} L)"
            )
        else:
            reason = (
                f"Insufficient remaining vehicle capacity without violating "
                f"vehicle limits (bin load: {waste_exact:.2f} L, priority: {bin_info['priority']})"
            )

        unassigned_records.append({
            "bin_id": bin_info["id"],
            "fill_level": round(float(bin_info["current_fill"]), 2),
            "waste_litres": round(waste_exact, 2),
            "priority": bin_info["priority"],
            "reason": reason,
        })

    # Automatic validation
    is_valid, errors, checks = validate_routes(
        bins, vehicles, route_records, unassigned_records
    )

    saved_path = None
    if save_csv and is_valid:
        result_df = pd.DataFrame(route_records, columns=OUTPUT_COLUMNS)
        result_df.to_csv(output_file, index=False)
        saved_path = str(output_file)

    priority_counts = {"CRITICAL": 0, "WARNING": 0, "NORMAL": 0}
    for rec in route_records:
        key = rec["priority"]
        priority_counts[key] = priority_counts.get(key, 0) + 1

    fleet_util_pct = (
        (total_collected_exact / total_fleet_cap_litres) * 100.0
        if total_fleet_cap_litres > 0
        else 0.0
    )

    return {
        "status": "completed" if is_valid else "validation_failed",
        "depot": {"latitude": round(depot_lat, 6), "longitude": round(depot_lon, 6)},
        "vehicles": vehicle_summaries,
        "route_records": route_records,
        "unassigned_bins": sorted(
            unassigned_records + pre_rejected, key=lambda x: str(x["bin_id"])
        ),
        "summary": {
            "total_bins_in_db": total_bins_count,
            "selected_bins": int(len(bins)),
            "assigned_bins": int(len(assigned_ids)),
            "unassigned_bins": int(len(unassigned_records) + len(pre_rejected)),
            "available_vehicles": int(len(vehicles)),
            "vehicles_used": int(vehicles_used),
            "total_demand_litres": round(total_demand_litres, 2),
            "total_collected_litres": round(total_collected_exact, 2),
            "total_fleet_capacity_litres": round(total_fleet_cap_litres, 2),
            "fleet_utilization_pct": round(fleet_util_pct, 2),
            "total_distance_km": round(total_distance_m / 1000.0, 2),
            "priority_counts": priority_counts,
        },
        "validation": {
            "is_valid": is_valid,
            "errors": errors,
            "checks": [
                {"name": name, "passed": passed, "detail": detail}
                for name, passed, detail in checks
            ],
        },
        "output_file": saved_path,
    }


def optimize_routes():
    """Run multi-vehicle capacitated route optimization from the CLI."""
    print("\nFETCHING BINS AND VEHICLES FROM SUPABASE...")

    supabase = get_supabase_client()
    bins, total_bins_in_db, pre_rejected = prepare_bins(supabase)
    vehicles = prepare_vehicles(supabase)

    print(f"Total bins in database: {total_bins_in_db}")
    print(f"Bins needing collection: {len(bins)}")
    print(f"Available vehicles: {len(vehicles)}")

    if pre_rejected:
        print(f"Bins skipped before optimization (invalid data): {len(pre_rejected)}")

    result = solve_routes(
        bins=bins,
        vehicles=vehicles,
        total_bins_in_db=total_bins_in_db,
        pre_rejected=pre_rejected,
        save_csv=True,
        output_file=OUTPUT_FILE,
    )

    if result["status"] == "no_bins_to_collect":
        print("No valid bins currently require collection.")
        if pre_rejected:
            print("\nUNASSIGNED BINS (INVALID DATA):")
            for item in pre_rejected:
                print(f"  - {item['bin_id']}: {item['reason']}")
        return result

    if result["status"] == "no_available_vehicles":
        print("No available vehicles found in Supabase.")
        return result

    summary = result["summary"]
    depot = result["depot"]
    print(f"Total estimated waste demand: {summary['total_demand_litres']:.2f} L")
    print(f"Total available fleet capacity: {summary['total_fleet_capacity_litres']:.2f} L")
    print(f"Depot centroid: ({depot['latitude']:.6f}, {depot['longitude']:.6f})")

    print("\nOPTIMIZED COLLECTION ROUTES")
    print("=" * 70)

    for v in result["vehicles"]:
        print(f"\n{v['vehicle_name']} ({v['vehicle_id']}):")
        if v["stops"]:
            print(f"  Assigned bins: {', '.join(v['assigned_bins'])}")
            print("  Route details:")
            for s in v["stops"]:
                print(
                    f"    Stop {s['stop_number']}: {s['bin_id']} | "
                    f"Priority: {s['priority']:<8} | "
                    f"Fill: {s['fill_level']:6.2f}% | "
                    f"Waste: {s['waste_litres']:6.2f} L"
                )
        else:
            print("  Assigned bins: None (vehicle unused)")

        print(f"  Total load: {v['total_load_litres']:.2f} / {v['capacity_litres']:.2f} L")
        print(f"  Capacity utilization: {v['capacity_utilization_pct']:.2f}%")
        print(f"  Distance: {v['distance_km']:.2f} km")

    print("\n" + "=" * 70)
    print("OVERALL SUMMARY")
    print("=" * 70)
    print(f"Vehicles used: {summary['vehicles_used']} / {summary['available_vehicles']}")
    print(f"Assigned bins: {summary['assigned_bins']} / {summary['selected_bins']}")
    print(f"Unassigned bins: {summary['unassigned_bins']}")
    print(
        f"Total collected waste volume: {summary['total_collected_litres']:.2f} L "
        f"(of {summary['total_demand_litres']:.2f} L selected demand)"
    )
    print(
        f"Fleet capacity utilization: {summary['fleet_utilization_pct']:.2f}% "
        f"({summary['total_collected_litres']:.2f} / {summary['total_fleet_capacity_litres']:.2f} L)"
    )
    print(f"Total route distance: {summary['total_distance_km']:.2f} km")

    pc = summary["priority_counts"]
    if summary["assigned_bins"]:
        print(
            "Assigned by priority: "
            f"CRITICAL={pc.get('CRITICAL', 0)}, "
            f"WARNING={pc.get('WARNING', 0)}, "
            f"NORMAL={pc.get('NORMAL', 0)}"
        )

    if result["unassigned_bins"]:
        print("\nUNASSIGNED BINS:")
        for item in result["unassigned_bins"]:
            tag = " [CRITICAL ALERT]" if item["priority"] == "CRITICAL" else ""
            waste_str = (
                f"{item['waste_litres']:.2f} L"
                if item.get("waste_litres") is not None
                else "N/A"
            )
            print(
                f"  - {item['bin_id']} | Priority: {item['priority']}{tag} | "
                f"Waste: {waste_str} | Reason: {item['reason']}"
            )
    else:
        print("\nUnassigned bins: None (all selected bins were assigned)")

    print("\nVALIDATION CHECKS")
    print("=" * 70)
    validation = result["validation"]
    for check in validation["checks"]:
        status_str = "PASS" if check["passed"] else "FAIL"
        print(f"  [{status_str}] {check['name']}: {check['detail']}")

    if not validation["is_valid"]:
        print("\nVALIDATION FAILED:")
        for err in validation["errors"]:
            print(f"  ERROR: {err}")
        raise RuntimeError(
            "Route validation failed; refusing to overwrite optimized_routes.csv."
        )

    print("\nAll validation checks PASSED.")
    print(f"\nRoutes saved to: {result['output_file']}")
    print("\nROUTE OPTIMIZATION COMPLETED!")

    return result


if __name__ == "__main__":
    optimize_routes()
