import axios from 'axios'

const DEFAULT_API_BASE_URL = 'http://127.0.0.1:5000/api'

function normalizeApiBaseUrl(rawUrl) {
  const trimmed = String(rawUrl || DEFAULT_API_BASE_URL).trim().replace(/\/+$/, '')
  return trimmed.endsWith('/api') ? trimmed : `${trimmed}/api`
}

export const API_BASE_URL = normalizeApiBaseUrl(import.meta.env.VITE_API_BASE_URL)

const api = axios.create({
  baseURL: API_BASE_URL,
  timeout: 60000,
  headers: { 'Content-Type': 'application/json' },
})

/**
 * Extract a clear, user-friendly error message from an Axios error or exception.
 */
export function extractApiError(err, fallback = 'Unable to reach the backend API.') {
  if (!err) return fallback
  if (err.response?.data?.error) return String(err.response.data.error)
  if (err.response?.data?.message) return String(err.response.data.message)
  if (err.code === 'ECONNABORTED') return 'The backend request timed out. Please try again.'
  if (err.request && !err.response) {
    return 'Backend server is unreachable. Verify Flask is running at ' + API_BASE_URL + '.'
  }
  return err.message || fallback
}

api.interceptors.response.use(
  (response) => response,
  (error) => {
    error.userMessage = extractApiError(error)
    return Promise.reject(error)
  },
)

export async function getHealth() {
  const { data } = await api.get('/health')
  return data
}

export async function getBins() {
  const { data } = await api.get('/bins')
  return data
}

export async function getReadings(params = {}) {
  const { data } = await api.get('/readings', { params })
  return data
}

export async function getPredictions(binId) {
  const { data } = await api.get('/predictions', {
    params: binId ? { bin_id: binId } : undefined,
  })
  return data
}

export async function getCollectionPriority(status) {
  const { data } = await api.get('/collection-priority', {
    params: status ? { status } : undefined,
  })
  return data
}

export async function getRoutes() {
  const { data } = await api.get('/routes')
  return data
}

export async function optimizeRoutes() {
  const { data } = await api.post('/routes/optimize')
  return data
}

export async function getStatistics() {
  const { data } = await api.get('/statistics')
  return data
}

export async function getCollectionStatus(routeKey, vehicleId) {
  const params = {}
  if (routeKey) params.route_key = routeKey
  if (vehicleId) params.vehicle_id = vehicleId
  const { data } = await api.get('/collections', {
    params: Object.keys(params).length ? params : undefined,
  })
  return data
}

export async function startVehicleCollection(routeKey, vehicleId) {
  const { data } = await api.post('/collections/start', {
    route_key: routeKey,
    vehicle_id: vehicleId,
  })
  return data
}

export async function collectBin(routeKey, vehicleId, binId) {
  const { data } = await api.post('/collections/collect', {
    route_key: routeKey,
    vehicle_id: vehicleId,
    bin_id: binId,
  })
  return data
}

export async function getCollectionHistory(params = {}) {
  const { data } = await api.get('/collections/history', {
    params: Object.keys(params).length ? params : undefined,
  })
  return data
}
