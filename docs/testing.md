# Backend Testing Guide

The backend uses `pytest` with an in-memory mocked Supabase client (`backend/tests/conftest.py`) so all automated tests run fast, deterministically, and without touching production Supabase tables.

## Running the Tests

From the project root:

```powershell
.\venv\Scripts\python.exe -m pytest backend\tests -v
```

Run a single test file:

```powershell
.\venv\Scripts\python.exe -m pytest backend\tests\test_optimization.py -v
```

## What Is Covered

### `backend/tests/test_api.py`
- Flask application startup and root endpoint
- `GET /api/health` when Supabase is healthy and when unreachable (`503`)
- `GET /api/bins` latest fill level, waste volume, and priority classification
- `GET /api/readings` filtering by `bin_id` and invalid `limit` handling
- `POST /api/sensor/readings`:
  - Valid payload (`201`)
  - Unknown bin ID (`404`)
  - Invalid fill levels (`-0.1`, `-50`, `100.1`, `150`, `"high"`, `True`, `None`, `"nan"`, `"inf"`)
  - Missing fields and malformed JSON (`400`)
  - Optional `X-API-Key` authentication (`401` vs `201`)
- Safe `502` responses on database failures (no internal exception leakage)
- `GET /api/statistics` aggregation
- JSON `404` and `405` error responses

### `backend/tests/test_predictions.py`
- Feature row construction matching `backend/prediction/predict.py`
- Graceful handling of bins with fewer than 5 readings (`INSUFFICIENT_DATA`)
- `calculate_predictions` statuses (`CRITICAL`, `WARNING`/`NORMAL`, `NOT_INCREASING`)
- `GET /api/predictions` response structure, single-bin lookup, unknown bin `404`
- Missing model artifact error handling (`503`)
- `GET /api/collection-priority` classification and `?status=` filter validation

### `backend/tests/test_optimization.py`
- Capacity constraint enforcement across multiple vehicles
- Duplicate bin assignment prevention
- Unassigned bin reporting (including oversized `CRITICAL` bin exceeding max vehicle capacity)
- Empty bins and zero available vehicles edge cases
- `validate_routes()` detection of duplicate assignments and capacity violations
- `GET /api/routes` before and after `POST /api/routes/optimize` using a temporary CSV path

## Manual Smoke Testing Against Live Supabase

Start the server:

```powershell
.\venv\Scripts\python.exe backend\app.py
```

Then run read-only checks (avoid posting test readings into production tables):

```powershell
Invoke-RestMethod http://localhost:5000/api/health
Invoke-RestMethod http://localhost:5000/api/bins
Invoke-RestMethod "http://localhost:5000/api/readings?limit=5"
Invoke-RestMethod http://localhost:5000/api/predictions
Invoke-RestMethod http://localhost:5000/api/collection-priority
Invoke-RestMethod http://localhost:5000/api/routes
Invoke-RestMethod http://localhost:5000/api/statistics
```
