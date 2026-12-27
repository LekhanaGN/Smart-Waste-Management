# Backend Architecture

## Overview

The backend uses a layered Flask architecture that keeps HTTP handling, business logic, database access, ML prediction, and OR-Tools optimization cleanly separated.

```text
Frontend / ESP32 Clients
         │
         ▼
  backend/routes/        (Flask Blueprints: validation, auth, HTTP status codes)
         │
         ▼
  backend/services/      (Business logic, caching, aggregation, orchestration)
     ├── bin_service.py          ──► backend/supabase_client.py ──► Supabase DB
     ├── prediction_service.py   ──► fill_level_model.pkl + time_to_collection.py
     ├── optimization_service.py ──► backend/optimization/route_optimizer.py
     └── statistics_service.py   ──► aggregates services & metrics
```

## Module Responsibilities

### Configuration & Database Layer
- `backend/config.py`: Loads `backend/.env` relative to `__file__` (independent of current working directory), defines filesystem paths, thresholds, and logging setup.
- `backend/supabase_client.py`: Provides a thread-safe lazily initialized Supabase client (`get_supabase_client()`) and `check_database_health()`. Never logs or returns credentials.

### Database Schema (Supabase)

Existing tables preserved without modification:

1. **`bins`**
   - `id` (text, primary key, e.g., `BIN_01`)
   - `latitude` (double precision)
   - `longitude` (double precision)
   - `capacity_litres` (numeric/integer)
   - `location_name` (text)
   - `is_active` (boolean)
   - `created_at` (timestamptz)

2. **`vehicles`**
   - `id` (text, primary key, e.g., `VEH_01`)
   - `vehicle_name` (text)
   - `capacity_litres` (numeric/integer)
   - `is_available` (boolean)
   - `created_at` (timestamptz)

3. **`sensor_readings`**
   - `id` (bigint/serial primary key)
   - `bin_id` (text, references `bins.id`)
   - `fill_level` (numeric)
   - `recorded_at` (timestamptz)

No schema migration is required for the completed backend.

### Prediction Integration
- `backend/prediction/predict.py`: Trains and evaluates the `RandomForestRegressor` (forecast horizon: 3 hours / 2 steps) and saves `fill_level_model.pkl` + `model_metrics.json`.
- `backend/prediction/time_to_collection.py`: Uses linear regression over the latest 5 readings (`HISTORY_POINTS = 5`) to compute growth rate (% per hour), estimated hours to 80%, and collection status (`CRITICAL`, `WARNING`, `NORMAL`, `NOT_INCREASING`).
- `backend/services/prediction_service.py`: Loads and caches the trained artifact once in memory (never retraining per request), constructs the exact 37-feature vector used during training, handles bins with fewer than 5 readings as `INSUFFICIENT_DATA`, and merges time-to-collection estimates.

### Route Optimization Integration
- `backend/optimization/route_optimizer.py`: Computes Haversine distances, calculates exact waste loads (`(fill_level / 100) * capacity_litres`), enforces strict integer-millilitre vehicle capacities (`math.ceil`), balances heterogeneous vehicles with soft utilization and distance span costs, prioritizes bins by fill level (`>= 80%` CRITICAL, `60–79%` WARNING, `< 60%` NORMAL), runs automated post-solve validation, and writes `backend/optimization/optimized_routes.csv`.
- `backend/services/optimization_service.py`: Feeds live Supabase readings through `calculate_predictions` into `prepare_bins`, `prepare_vehicles`, and `solve_routes` on `POST /api/routes/optimize`, and reads `optimized_routes.csv` on `GET /api/routes`.

### Security Approach
- Supabase credentials live strictly in `backend/.env` and are ignored by Git.
- Never expose a Supabase service-role key to frontend or ESP32 clients.
- `POST /api/sensor/readings` supports `X-API-Key` header authentication via `SENSOR_API_KEY` (compared using `hmac.compare_digest`). Set `REQUIRE_SENSOR_API_KEY=true` in production.
- All incoming sensor payloads validate data type, bin existence in Supabase, and numeric range `0 <= fill_level <= 100`. Timestamps are assigned server-side in UTC.
- Error handlers return safe generic messages and never expose stack traces or credentials.
