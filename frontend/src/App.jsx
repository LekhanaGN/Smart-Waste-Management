import { Navigate, Route, Routes } from 'react-router-dom'
import AppLayout from './layouts/AppLayout'
import Dashboard from './pages/Dashboard'
import BinMonitoring from './pages/BinMonitoring'
import Predictions from './pages/Predictions'
import RouteOptimization from './pages/RouteOptimization'
import Analytics from './pages/Analytics'
import SensorHistory from './pages/SensorHistory'

export default function App() {
  return (
    <Routes>
      <Route element={<AppLayout />}>
        <Route path="/" element={<Dashboard />} />
        <Route path="/bins" element={<BinMonitoring />} />
        <Route path="/predictions" element={<Predictions />} />
        <Route path="/routes" element={<RouteOptimization />} />
        <Route path="/analytics" element={<Analytics />} />
        <Route path="/sensor-history" element={<SensorHistory />} />
      </Route>
      <Route path="*" element={<Navigate to="/" replace />} />
    </Routes>
  )
}
