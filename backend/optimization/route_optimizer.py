
import os
from pathlib import Path
from math import radians, sin, cos, sqrt, atan2

import pandas as pd
from dotenv import load_dotenv
from supabase import create_client

from ortools.constraint_solver import pywrapcp
from ortools.constraint_solver import routing_enums_pb2

# -----------------------------------------
# CONFIGURATION
# -----------------------------------------

BASE_DIR = Path(__file__).resolve().parents[1]
load_dotenv(BASE_DIR / ".env")

supabase = create_client(
    os.getenv("SUPABASE_URL"),
    os.getenv("SUPABASE_KEY")
)

PREDICTION_FILE = (
    BASE_DIR / "prediction" / "collection_predictions.csv"
)

OUTPUT_FILE = (
    Path(__file__).resolve().parent / "optimized_routes.csv"
)


# -----------------------------------------
# FETCH DATABASE DATA
# -----------------------------------------

def fetch_table(table_name, columns):

    response = (
        supabase.table(table_name)
        .select(columns)
        .execute()
    )

    return pd.DataFrame(response.data)


# -----------------------------------------
# DISTANCE CALCULATION
# -----------------------------------------

def haversine(lat1, lon1, lat2, lon2):

    earth_radius = 6371

    lat1, lon1, lat2, lon2 = map(
        radians, [lat1, lon1, lat2, lon2]
    )

    dlat = lat2 - lat1
    dlon = lon2 - lon1

    a = (
        sin(dlat / 2) ** 2
        + cos(lat1) * cos(lat2)
        * sin(dlon / 2) ** 2
    )

    return earth_radius * 2 * atan2(
        sqrt(a), sqrt(1 - a)
    )


# -----------------------------------------
# PREPARE COLLECTION BINS
# -----------------------------------------

def prepare_bins():

    bins = fetch_table(
        "bins",
        "id, latitude, longitude, capacity_litres"
    )

    predictions = pd.read_csv(PREDICTION_FILE)

    data = bins.merge(
        predictions,
        left_on="id",
        right_on="bin_id"
    )

    # Select bins requiring collection soon.
    selected = data[
        (data["current_fill"] >= 65)
        | (
            data["estimated_hours_to_80"].notna()
            & (data["estimated_hours_to_80"] <= 12)
        )
    ].copy()

    # Estimated waste volume in litres.
    selected["waste_litres"] = (
        selected["capacity_litres"]
        * selected["current_fill"] / 100
    ).round().astype(int)

    return selected


# -----------------------------------------
# DISTANCE MATRIX
# -----------------------------------------

def create_distance_matrix(locations):

    matrix = []

    for lat1, lon1 in locations:

        row = []

        for lat2, lon2 in locations:

            distance = haversine(
                lat1, lon1, lat2, lon2
            )

            # Convert kilometres to integer metres.
            row.append(int(distance * 1000))

        matrix.append(row)

    return matrix


# -----------------------------------------
# OPTIMIZE VEHICLE ROUTES
# -----------------------------------------

def optimize_routes():

    print("\nFETCHING BINS AND VEHICLES...")

    bins = prepare_bins()

    vehicles = fetch_table(
        "vehicles",
        "id, vehicle_name, capacity_litres, is_available"
    )

    vehicles = vehicles[
        vehicles["is_available"] == True
    ].reset_index(drop=True)

    print("Bins needing collection:", len(bins))
    print("Available vehicles:", len(vehicles))

    if bins.empty:
        print("No bins currently require collection.")
        return

    if vehicles.empty:
        print("No available vehicles.")
        return

    # Depot: approximate central point.
    depot_lat = bins["latitude"].mean()
    depot_lon = bins["longitude"].mean()

    locations = [
        (depot_lat, depot_lon)
    ] + list(
        zip(bins["latitude"], bins["longitude"])
    )

    distance_matrix = create_distance_matrix(
        locations
    )

    demands = [0] + bins["waste_litres"].tolist()

    vehicle_capacities = (
        vehicles["capacity_litres"].astype(int).tolist()
    )

    # -------------------------------------
    # OR-TOOLS ROUTING MODEL
    # -------------------------------------

    manager = pywrapcp.RoutingIndexManager(
        len(locations),
        len(vehicles),
        0
    )

    routing = pywrapcp.RoutingModel(manager)

    # Distance callback.
    def distance_callback(from_index, to_index):

        from_node = manager.IndexToNode(from_index)
        to_node = manager.IndexToNode(to_index)

        return distance_matrix[from_node][to_node]

    distance_callback_index = (
        routing.RegisterTransitCallback(
            distance_callback
        )
    )

    routing.SetArcCostEvaluatorOfAllVehicles(
        distance_callback_index
    )

    # Vehicle capacity constraint.
    def demand_callback(from_index):

        node = manager.IndexToNode(from_index)

        return demands[node]

    demand_callback_index = (
        routing.RegisterUnaryTransitCallback(
            demand_callback
        )
    )

    routing.AddDimensionWithVehicleCapacity(
        demand_callback_index,
        0,
        vehicle_capacities,
        True,
        "Capacity"
    )

    # Allow bins to be skipped if capacity is insufficient.
    for node in range(1, len(locations)):

        status = bins.iloc[node - 1]["status"]

        penalty = (
            100_000_000 if status == "CRITICAL"
            else 50_000_000 if status == "WARNING"
            else 10_000_000
        )

        routing.AddDisjunction(
            [manager.NodeToIndex(node)],
            penalty
        )

    # Search settings.
    search_parameters = (
        pywrapcp.DefaultRoutingSearchParameters()
    )

    search_parameters.first_solution_strategy = (
        routing_enums_pb2.FirstSolutionStrategy
        .PATH_CHEAPEST_ARC
    )

    search_parameters.local_search_metaheuristic = (
        routing_enums_pb2.LocalSearchMetaheuristic
        .GUIDED_LOCAL_SEARCH
    )

    search_parameters.time_limit.seconds = 10

    solution = routing.SolveWithParameters(
        search_parameters
    )

    if solution is None:
        print("No feasible route solution found.")
        return

    # -------------------------------------
    # DISPLAY AND SAVE ROUTES
    # -------------------------------------

    route_records = []

    print("\nOPTIMIZED COLLECTION ROUTES")
    print("=" * 65)

    for vehicle_index, vehicle in vehicles.iterrows():

        index = routing.Start(vehicle_index)

        route_bins = []
        total_load = 0
        total_distance = 0
        stop_number = 1

        while not routing.IsEnd(index):

            previous_index = index
            index = solution.Value(
                routing.NextVar(index)
            )

            total_distance += (
                distance_matrix[
                    manager.IndexToNode(previous_index)
                ][manager.IndexToNode(index)]
            )

            node = manager.IndexToNode(index)

            if node == 0:
                continue

            bin_info = bins.iloc[node - 1]

            total_load += int(
                bin_info["waste_litres"]
            )

            route_bins.append(
                bin_info["id"]
            )

            route_records.append({
                "vehicle_id": vehicle["id"],
                "vehicle_name": vehicle["vehicle_name"],
                "stop_number": stop_number,
                "bin_id": bin_info["id"],
                "fill_level": bin_info["current_fill"],
                "waste_litres": bin_info["waste_litres"],
                "priority": bin_info["status"]
            })

            stop_number += 1

        print(f"\n{vehicle['vehicle_name']}")
        print("Route:", " -> ".join(route_bins)
              if route_bins else "No assigned bins")
        print("Collected load:", total_load, "litres")
        print("Distance:", round(total_distance / 1000, 2),
              "km")

    # Find unassigned bins.
    assigned = {
        record["bin_id"] for record in route_records
    }

    skipped = set(bins["id"]) - assigned

    if skipped:
        print("\nBINS NOT ASSIGNED:")
        print(", ".join(sorted(skipped)))

    result = pd.DataFrame(route_records)

    result.to_csv(OUTPUT_FILE, index=False)

    print("\nRoutes saved to:", OUTPUT_FILE)
    print("\nROUTE OPTIMIZATION COMPLETED!")


if __name__ == "__main__":
    optimize_routes()
