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
- The trained Random Forest artifact `backend/prediction/fill_level_model.pkl` is not present in this checkout. Train it with `python backend/prediction/predict.py` before using live prediction values.
