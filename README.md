# Smart Waste Management System — Backend

Backend REST API, machine learning fill-level prediction, time-to-collection estimation, and Google OR-Tools multi-vehicle route optimization powered by Python, Flask, and Supabase.

> This repository currently covers the **backend** component. Frontend (React) and ESP32 hardware firmware are maintained separately by team members and integrate through the documented REST API.

## Key Features

- **Flask REST API** with modular blueprints, CORS support, consistent JSON envelopes, request validation, safe error handling, and logging.
- **Supabase Integration** using a lazy singleton client loaded reliably from `backend/.env` regardless of working directory.
- **Random Forest Prediction** (3-hour forecast horizon) integrated directly from `backend/prediction/fill_level_model.pkl` with safe lazy loading and metrics reporting.
  - Saved evaluation metrics: MAE **2.45%**, RMSE **7.19%**, R² **0.8925**, Baseline MAE **4.62%**.
- **Time-to-Collection Classification** reusing `backend/prediction/time_to_collection.py` (`CRITICAL`, `WARNING`, `NORMAL`, `NOT_INCREASING`, `INSUFFICIENT_DATA`).
- **Multi-Vehicle Capacitated Route Optimization** using Google OR-Tools with Haversine distances, exact millilitre capacity enforcement, utilization/distance balancing, fill-level priority penalties, unassigned bin reporting, and automatic validation.
- **Automated Testing** via `pytest` using in-memory mocked Supabase clients so tests never write fake data to production tables.

## Project Structure

```text
Smart-Waste-Management/
├── requirements.txt
├── README.md
├── docs/
│   ├── backend_architecture.md
│   ├── api_documentation.md
│   └── testing.md
└── backend/
    ├── .env.example
    ├── app.py                  # Flask application factory & entrypoint
    ├── config.py               # Environment loading, paths, constants, logging
    ├── supabase_client.py      # Lazy Supabase client factory & health check
    ├── requirements.txt
    ├── analyze_data.py         # Exploratory data analysis script
    ├── generate_synthetic_data.py
    ├── routes/                 # Flask Blueprints (HTTP layer)
    ├── services/               # Business logic & DB access layer
    ├── prediction/
    │   ├── predict.py
    │   ├── time_to_collection.py
    │   └── model_metrics.json
    ├── optimization/
    │   └── route_optimizer.py
    └── tests/                  # pytest suite (mocked Supabase)
```

## Setup

### 1. Create and Activate the Virtual Environment (Windows PowerShell)

```powershell
python -m venv venv
.\venv\Scripts\Activate.ps1
```

### 2. Install Dependencies

```powershell
pip install -r requirements.txt
```

### 3. Configure Environment Variables

Copy `backend/.env.example` to `backend/.env` and fill in your credentials:

```powershell
Copy-Item backend\.env.example backend\.env
```

Required variables:

- `SUPABASE_URL` — your Supabase project URL
- `SUPABASE_KEY` — your Supabase key (keep secret; never commit `backend/.env` or expose service-role keys to clients)

Optional security & runtime variables:

- `SENSOR_API_KEY` — if set, `POST /api/sensor/readings` requires header `X-API-Key: <SENSOR_API_KEY>`
- `REQUIRE_SENSOR_API_KEY` — set to `true` in production to refuse ingestion requests if `SENSOR_API_KEY` is unset
- `CORS_ORIGINS` — comma-separated frontend origins (defaults to `*` for local development)
- `FLASK_HOST`, `FLASK_PORT`, `FLASK_DEBUG`, `LOG_LEVEL`

## Running the Backend

### Start the Flask API Server

```powershell
.\venv\Scripts\python.exe backend\app.py
```

The server listens on `http://localhost:5000` by default. Check `GET http://localhost:5000/api/health`.

### Train / Refresh the Prediction Model

```powershell
.\venv\Scripts\python.exe backend\prediction\predict.py
```

### Run Time-to-Collection Analysis

```powershell
.\venv\Scripts\python.exe backend\prediction\time_to_collection.py
```

### Run Route Optimization Independently

```powershell
.\venv\Scripts\python.exe backend\optimization\route_optimizer.py
```

### Run Data Analysis

```powershell
.\venv\Scripts\python.exe backend\analyze_data.py
```

### Run Automated Tests

```powershell
.\venv\Scripts\python.exe -m pytest backend\tests -v
```

## API Overview

| Method | Endpoint | Purpose |
| --- | --- | --- |
| `GET` | `/api/health` | Backend and Supabase database health check |
| `GET` | `/api/bins` | All bins with latest fill levels and priority |
| `GET` | `/api/readings` | Sensor reading history (`?bin_id=&limit=`) |
| `POST` | `/api/sensor/readings` | Validate and store a new sensor reading |
| `GET` | `/api/predictions` | 3-hour ML fill-level predictions (`?bin_id=`) |
| `GET` | `/api/collection-priority` | Bins classified by collection priority (`?status=`) |
| `GET` | `/api/routes` | Latest saved optimized vehicle routes |
| `POST` | `/api/routes/optimize` | Run OR-Tools route optimization with live data |
| `GET` | `/api/statistics` | Aggregate bin, vehicle, reading, route, and model stats |

See [docs/api_documentation.md](docs/api_documentation.md) for request/response examples, [docs/backend_architecture.md](docs/backend_architecture.md) for architecture details, and [docs/testing.md](docs/testing.md) for testing guidance.
