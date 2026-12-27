# Smart Waste Management Frontend

Responsive React and Vite dashboard for the existing Flask backend.

## Setup

```powershell
cd frontend
copy .env.example .env
npm install
npm run dev
```

The frontend runs at `http://localhost:5173`. The backend runs at `http://127.0.0.1:5000`.

Run both services:

```powershell
# Terminal 1
python -m backend.app

# Terminal 2
cd frontend
npm run dev
```

Set `VITE_API_BASE_URL` in `frontend/.env` if the backend uses another host or port.

## Backend endpoints used

- `GET /api/health`
- `GET /api/bins`
- `GET /api/readings?bin_id=&limit=`
- `GET /api/predictions?bin_id=`
- `GET /api/collection-priority?status=`
- `GET /api/routes`
- `POST /api/routes/optimize`
- `GET /api/statistics`

## Missing backend configuration or artifacts

- No additional frontend-only endpoint is required. All six pages use existing backend routes.
- Analytics date filtering is performed in the browser because `/api/readings` does not expose date-range parameters.
- Supabase credentials must be configured in `backend/.env` for live bin, reading, statistics, and optimization data.
- The Random Forest artifact can be generated with `python backend/prediction/predict.py`.

## GIS map

The Route Optimization page uses React Leaflet and OpenStreetMap. It loads bin coordinates and fill statuses from `GET /api/bins`, and route assignments from `GET /api/routes` or `POST /api/routes/optimize`.

All 30 current Supabase bins include latitude and longitude values. No simulated coordinate fallback is currently needed.

### Synthetic vehicle and depot locations

The map uses a fixed Bengaluru depot and fixed vehicle positions stored in `src/utils/simulatedLocations.js`. These locations are intentionally synthetic and do not represent live GPS data or hardware tracking.

## Collection workflow

Collection status is persisted in Supabase through `collection_workflows`.

- `GET /api/collections`
- `POST /api/collections/start`
- `POST /api/collections/collect`

