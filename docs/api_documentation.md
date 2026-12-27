# REST API Documentation

Base URL (local development): `http://localhost:5000`

All responses return JSON with a `success` boolean field:
- Success: `{"success": true, "data": ...}`
- Error: `{"success": false, "error": "Human-readable message"}`

---

## 1. Health Check

### `GET /api/health`
Checks Flask API availability and Supabase connectivity.

**Response (`200 OK`):**
```json
{
  "success": true,
  "status": "healthy",
  "service": "smart-waste-management-backend",
  "database": "connected",
  "timestamp": "2026-12-25T12:00:00+00:00"
}
```
Returns `503 Service Unavailable` if the database is unreachable or misconfigured.

---

## 2. Bins

### `GET /api/bins`
Returns all bins enriched with their latest sensor fill level, estimated waste volume, and fill-level priority (`>= 80`: `CRITICAL`, `60–79.99`: `WARNING`, `< 60`: `NORMAL`).

**Response (`200 OK`):**
```json
{
  "success": true,
  "count": 30,
  "data": [
    {
      "id": "BIN_01",
      "location_name": "Simulated Zone 1",
      "latitude": 12.973831,
      "longitude": 77.587,
      "capacity_litres": 150.0,
      "is_active": true,
      "current_fill": 60.17,
      "waste_volume_litres": 90.26,
      "priority": "WARNING",
      "last_recorded_at": "2026-12-25T08:23:33.360096+00:00"
    }
  ]
}
```

---

## 3. Sensor Readings

### `GET /api/readings`
Returns sensor reading history ordered newest-first.

**Query Parameters:**
- `bin_id` (optional): Filter by bin ID (e.g., `BIN_01`).
- `limit` (optional): Integer `1..1000` (default: `100`).

**Response (`200 OK`):**
```json
{
  "success": true,
  "count": 2,
  "data": [
    {
      "id": 14400,
      "bin_id": "BIN_30",
      "fill_level": 52.04,
      "recorded_at": "2026-12-25T08:23:33.360096+00:00"
    }
  ]
}
```

### `POST /api/sensor/readings`
Validates and stores a new sensor reading from an ESP32 device or simulator.

**Headers:**
- `Content-Type: application/json`
- `X-API-Key: <SENSOR_API_KEY>` (required whenever `SENSOR_API_KEY` is configured)

**Request Body:**
```json
{
  "bin_id": "BIN_01",
  "fill_level": 85.5
}
```

**Validation Rules:**
- `bin_id` must be a non-empty string referencing an existing bin in Supabase (`404` if not found).
- `fill_level` must be a finite number between `0` and `100` inclusive (`400` otherwise).
- `recorded_at` is generated server-side in UTC.

**Response (`201 Created`):**
```json
{
  "success": true,
  "message": "Sensor reading recorded successfully.",
  "data": {
    "id": 14401,
    "bin_id": "BIN_01",
    "fill_level": 85.5,
    "recorded_at": "2026-12-25T12:00:00+00:00",
    "priority": "CRITICAL"
  }
}
```

**Error Codes:** `400` invalid input/JSON, `401` missing/invalid API key, `404` unknown bin, `502` database write error, `503` missing config.

---

## 4. Predictions

### `GET /api/predictions`
Returns 3-hour fill-level predictions from the cached Random Forest model combined with time-to-collection estimates.

**Query Parameters:**
- `bin_id` (optional): Return prediction for a single bin (`404` if unknown).

**Response (`200 OK`):**
```json
{
  "success": true,
  "data": {
    "forecast_hours": 3,
    "collection_threshold_pct": 80.0,
    "total_bins": 30,
    "insufficient_data_bins": 0,
    "model_metrics": {
      "mae": 2.45,
      "rmse": 7.19,
      "r2": 0.8925,
      "baseline_mae": 4.62
    },
    "predictions": [
      {
        "bin_id": "BIN_02",
        "current_fill": 80.35,
        "predicted_fill": 81.12,
        "forecast_hours": 3,
        "last_reading_at": "2026-12-25T08:23:33.360096+00:00",
        "predicted_for": "2026-12-25T11:23:33.360096+00:00",
        "growth_rate_per_hour": 0.033,
        "estimated_hours_to_80": 0.0,
        "status": "CRITICAL",
        "fill_priority": "CRITICAL",
        "readings_available": 480,
        "minimum_readings_required": 5
      }
    ]
  }
}
```
Bins with fewer than 5 historical readings return `predicted_fill: null` and `status: "INSUFFICIENT_DATA"`. Returns `503` if `fill_level_model.pkl` is missing.

---

## 5. Collection Priority

### `GET /api/collection-priority`
Classifies all bins using the existing time-to-collection logic, sorted most urgent first.

**Query Parameters:**
- `status` (optional): One of `CRITICAL`, `WARNING`, `NORMAL`, `NOT_INCREASING`, `INSUFFICIENT_DATA`.

**Response (`200 OK`):**
```json
{
  "success": true,
  "data": {
    "collection_threshold_pct": 80.0,
    "total_bins": 30,
    "summary": {
      "CRITICAL": 6,
      "WARNING": 0,
      "NORMAL": 20,
      "NOT_INCREASING": 4,
      "INSUFFICIENT_DATA": 0
    },
    "bins": [
      {
        "bin_id": "BIN_15",
        "location_name": "Simulated Zone 2",
        "current_fill": 87.95,
        "capacity_litres": 100.0,
        "growth_rate_per_hour": 0.885,
        "estimated_hours_to_80": 0.0,
        "status": "CRITICAL",
        "fill_priority": "CRITICAL",
        "readings_available": 480
      }
    ]
  }
}
```

---

## 6. Routes & Optimization

### `GET /api/routes`
Returns the latest saved routes from `backend/optimization/optimized_routes.csv`.

Returns `status: "not_generated"` if the CSV has not been created yet, or `status: "available"` with grouped vehicle routes and stops.

### `POST /api/routes/optimize`
Runs the Google OR-Tools multi-vehicle route optimizer using live Supabase bin fill levels and vehicle capacities, validates the solution, writes `backend/optimization/optimized_routes.csv`, and returns the full result.

**Response (`200 OK`):**
```json
{
  "success": true,
  "data": {
    "status": "completed",
    "optimized_at": "2026-12-25T12:00:00+00:00",
    "depot": {"latitude": 12.971895, "longitude": 77.596372},
    "vehicles": [
      {
        "vehicle_id": "VEH_01",
        "vehicle_name": "Collection Vehicle 1",
        "assigned_bins": ["BIN_13", "BIN_28"],
        "total_load_litres": 216.85,
        "capacity_litres": 500.0,
        "capacity_utilization_pct": 43.37,
        "distance_km": 2.06,
        "stops": []
      }
    ],
    "unassigned_bins": [],
    "summary": {
      "total_bins_in_db": 30,
      "selected_bins": 10,
      "assigned_bins": 10,
      "unassigned_bins": 0,
      "available_vehicles": 3,
      "vehicles_used": 3,
      "total_demand_litres": 997.47,
      "total_collected_litres": 997.47,
      "total_fleet_capacity_litres": 2250.0,
      "fleet_utilization_pct": 44.33,
      "total_distance_km": 8.35
    },
    "validation": {
      "is_valid": true,
      "errors": [],
      "checks": []
    }
  }
}
```

---

## 7. Statistics

### `GET /api/statistics`
Returns aggregate fleet, bin, reading, latest optimization, and saved model metrics.

**Response (`200 OK`):**
```json
{
  "success": true,
  "data": {
    "bins": {
      "total": 30,
      "active": 30,
      "with_readings": 30,
      "average_fill_level_pct": 53.0,
      "max_fill_level_pct": 87.95,
      "min_fill_level_pct": 10.34,
      "total_capacity_litres": 4000.0,
      "total_estimated_waste_litres": 2100.0,
      "priority_breakdown": {"CRITICAL": 5, "WARNING": 6, "NORMAL": 19, "UNKNOWN": 0}
    },
    "vehicles": {
      "total": 3,
      "available": 3,
      "total_available_capacity_litres": 2250.0
    },
    "readings": {
      "total": 14400
    },
    "latest_optimization": {
      "status": "available",
      "vehicles_used": 3,
      "assigned_bins": 10,
      "total_collected_litres": 997.47
    },
    "model_metrics": {
      "mae": 2.4505,
      "rmse": 7.194,
      "r2": 0.8925,
      "baseline_mae": 4.6169
    }
  }
}
```
