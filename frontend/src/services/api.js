import axios from 'axios'

const api = axios.create({
  baseURL: import.meta.env.VITE_API_BASE_URL || 'http://127.0.0.1:5000',
  timeout: 60000,
  headers: { 'Content-Type': 'application/json' },
})

export async function getHealth() {
  const { data } = await api.get('/api/health')
  return data
}
export async function getBins() {
  const { data } = await api.get('/api/bins')
  return data
}
export async function getReadings(params = {}) {
  const { data } = await api.get('/api/readings', { params })
  return data
}
export async function getPredictions(binId) {
  const { data } = await api.get('/api/predictions', { params: binId ? { bin_id: binId } : undefined })
  return data
}
export async function getCollectionPriority(status) {
  const { data } = await api.get('/api/collection-priority', { params: status ? { status } : undefined })
  return data
}
export async function getRoutes() {
  const { data } = await api.get('/api/routes')
  return data
}
export async function optimizeRoutes() {
  const { data } = await api.post('/api/routes/optimize')
  return data
}
export async function getStatistics() {
  const { data } = await api.get('/api/statistics')
  return data
}

export async function getCollectionStatus(routeKey) {
  const { data } = await api.get('/api/collections', {
    params: routeKey ? { route_key: routeKey } : undefined,
  })
  return data
}

export async function startVehicleCollection(routeKey, vehicleId) {
  const { data } = await api.post('/api/collections/start', {
    route_key: routeKey,
    vehicle_id: vehicleId,
  })
  return data
}

export async function collectBin(routeKey, vehicleId, binId) {
  const { data } = await api.post('/api/collections/collect', {
    route_key: routeKey,
    vehicle_id: vehicleId,
    bin_id: binId,
  })
  return data
}
