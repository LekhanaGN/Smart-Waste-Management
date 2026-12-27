import { useEffect, useState } from 'react'
import { Navigation, Play, Truck, Weight, MapPin, Gauge } from 'lucide-react'
import { getBins, getRoutes, optimizeRoutes as optimize } from '../services/api'
import StatCard from '../components/StatCard'
import StatusBadge from '../components/StatusBadge'
import LoadingState from '../components/LoadingState'
import ErrorState from '../components/ErrorState'
import GISMap from '../components/GISMap'

export default function RouteOptimization() {
  const [loading, setLoading] = useState(true)
  const [optimizing, setOptimizing] = useState(false)
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  const [result, setResult] = useState(null)
  const [bins, setBins] = useState([])

  async function load() {
    setLoading(true); setError('')
    try {
      const [routesPayload, binsPayload] = await Promise.all([getRoutes(), getBins()])
      setResult(routesPayload.data)
      setBins(binsPayload.data || [])
    }
    catch (err) { setError(err.response?.data?.error || err.message) }
    finally { setLoading(false) }
  }
  useEffect(() => { load() }, [])

  async function runOptimization() {
    setOptimizing(true); setError(''); setNotice('')
    try {
      const payload = await optimize()
      setResult(payload.data)
      const binsPayload = await getBins()
      setBins(binsPayload.data || [])
      setNotice(payload.data?.status === 'completed' ? 'Routes optimized successfully.' : `Optimization returned: ${payload.data?.status || 'updated'}`)
    } catch (err) { setError(err.response?.data?.error || err.message) }
    finally { setOptimizing(false) }
  }
  if (loading) return <LoadingState text="Loading optimized routes..." />
  if (error && !result) return <ErrorState message={error} onRetry={load} />

  const summary = result?.summary || {}
  const isLatest = result?.status === 'available'
  const vehicles = isLatest ? result.vehicles || [] : result?.vehicles || []
  return (
    <div className="page-stack">
      <div className="route-toolbar"><div><span className="route-status"><StatusBadge status={result?.status || 'UNKNOWN'} /></span>{result?.generated_at && <small>Updated {new Date(result.generated_at).toLocaleString()}</small>}</div><button className="primary-button" type="button" onClick={runOptimization} disabled={optimizing}><Play size={16}/>{optimizing ? 'Optimizing...' : 'Optimize Routes'}</button></div>
      {notice && <div className="success-state">{notice}</div>}
      {error && <ErrorState message={error} onRetry={load}/>}
      {result?.message && result.status !== 'available' && <div className="info-state"><MapPin size={18}/>{result.message}</div>}
      <div className="stats-grid stats-grid-four">
        <StatCard title="Available vehicles" value={summary.available_vehicles ?? summary.vehicles_used ?? 0} icon={Truck}/>
        <StatCard title="Bins requiring collection" value={summary.selected_bins ?? summary.assigned_bins ?? 0} icon={MapPin} tone="amber"/>
        <StatCard title="Waste demand" value={`${summary.total_demand_litres ?? summary.total_collected_litres ?? 0} L`} icon={Weight} tone="blue"/>
        <StatCard title="Route distance" value={`${summary.total_distance_km ?? summary.distance_to_last_stop_sum_km ?? 0} km`} icon={Navigation} tone="green"/>
      </div>
      <GISMap bins={bins} routes={vehicles} />
      {vehicles.length ? <div className="route-grid">{vehicles.map((v) => {
        const util = v.capacity_utilization_pct ?? v.capacity_utilization
        const capacity = v.capacity_litres
        const load = v.total_load_litres
        return (
          <article className="route-card" key={v.vehicle_id}>
            <div className="route-card-head"><div className="vehicle-icon"><Truck size={19}/></div><div><h2>{v.vehicle_name || v.vehicle_id}</h2><p>{v.vehicle_id}</p></div><StatusBadge status="AVAILABLE"/></div>
            <dl className="route-metrics"><div><dt>Load</dt><dd>{load ?? 0} L</dd></div><div><dt>Capacity</dt><dd>{capacity ?? '--'} L</dd></div><div><dt>Utilization</dt><dd>{util == null ? '--' : `${util}%`}</dd></div><div><dt>Distance</dt><dd>{v.distance_to_last_stop_km ?? summary.total_distance_km ?? '--'} km</dd></div></dl>
            <div className="capacity-bar"><span style={{ width: `${Math.min(util || 0, 100)}%` }}/></div>
            <h3>Stop sequence</h3>
            <ol className="stop-list">{(v.stops || v.assigned_bins || []).map((s, index) => {
              const binId = typeof s === 'string' ? s : s.bin_id
              return <li key={`${binId}-${index}`}><span>{index + 1}</span><strong>{binId}</strong>{typeof s === 'object' && s.priority && <StatusBadge status={s.priority}/>}</li>
            })}</ol>
          </article>
        )
      })}</div> : <div className="empty-state">No vehicle routes are available. Use Optimize Routes to request a fresh result.</div>}
    </div>
  )
}
