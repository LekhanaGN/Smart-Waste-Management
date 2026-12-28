import { useCallback, useEffect, useState } from 'react'
import { CheckCircle2, MapPin, Navigation, Play, RefreshCw, Truck, Weight } from 'lucide-react'
import {
  collectBin,
  extractApiError,
  getBins,
  getCollectionHistory,
  getCollectionStatus,
  getRoutes,
  optimizeRoutes as optimize,
  startVehicleCollection,
} from '../services/api'
import StatCard from '../components/StatCard'
import StatusBadge from '../components/StatusBadge'
import LoadingState from '../components/LoadingState'
import ErrorState from '../components/ErrorState'
import GISMap from '../components/GISMap'
import { formatVehiclePositionLabel, resolveVehiclePosition } from '../utils/simulatedLocations'

export default function RouteOptimization() {
  const [loading, setLoading] = useState(true)
  const [optimizing, setOptimizing] = useState(false)
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  const [result, setResult] = useState(null)
  const [bins, setBins] = useState([])
  const [history, setHistory] = useState([])
  const [workflowBusy, setWorkflowBusy] = useState('')

  const load = useCallback(async () => {
    setLoading(true)
    setError('')
    try {
      const [routesPayload, binsPayload, historyPayload] = await Promise.all([
        getRoutes(),
        getBins(),
        getCollectionHistory({ limit: 50 }).catch(() => ({ data: { records: [] } })),
      ])
      setResult(routesPayload.data || null)
      setBins(binsPayload.data || [])
      setHistory(historyPayload?.data?.records || [])
    } catch (err) {
      setError(extractApiError(err))
    } finally {
      setLoading(false)
    }
  }, [])

  useEffect(() => {
    load()
  }, [load])

  const syncLiveWorkflow = useCallback(async (routeKey) => {
    try {
      const [collectionPayload, binsPayload, historyPayload] = await Promise.all([
        getCollectionStatus(routeKey || undefined),
        getBins(),
        getCollectionHistory({ limit: 50 }).catch(() => ({ data: { records: [] } })),
      ])
      if (collectionPayload?.data?.route) {
        setResult(collectionPayload.data.route)
      }
      setBins(binsPayload.data || [])
      setHistory(historyPayload?.data?.records || [])
    } catch {
      // Keep existing view if background sync fails
    }
  }, [])

  async function runOptimization() {
    setOptimizing(true)
    setError('')
    setNotice('')
    try {
      const optPayload = await optimize()
      const optData = optPayload.data || null

      // Refresh persisted routes from backend so route_key and workflow statuses match Supabase
      const [routesPayload, binsPayload] = await Promise.all([getRoutes(), getBins()])
      const persistedRoute = routesPayload.data
      if (persistedRoute?.route_key) {
        setResult({
          ...persistedRoute,
          unassigned_bins: optData?.unassigned_bins || [],
        })
      } else {
        setResult(optData)
      }
      setBins(binsPayload.data || [])
      window.dispatchEvent(new CustomEvent('collection-status-updated'))

      setNotice(
        optData?.reoptimized
          ? `Active route re-optimized from current vehicle positions (${optData.route_key || 'saved'}).`
          : optData?.status === 'completed'
            ? `Routes optimized and persisted (${optData.route_key || 'saved'}).`
            : `Optimization returned: ${optData?.status || 'updated'}`,
      )
    } catch (err) {
      setError(extractApiError(err))
    } finally {
      setOptimizing(false)
    }
  }

  async function startCollection(vehicleId) {
    if (workflowBusy) return
    const routeKey = result?.route_key
    if (!routeKey) {
      setError('No persisted route key is available. Run Optimize Routes first.')
      return
    }
    if (!window.confirm(`Start collection for ${vehicleId}?`)) return

    setWorkflowBusy(vehicleId)
    setError('')
    setNotice('')
    try {
      const payload = await startVehicleCollection(routeKey, vehicleId)
      if (payload.data?.route) setResult(payload.data.route)
      window.dispatchEvent(new CustomEvent('collection-status-updated'))
      setNotice(`Collection started for ${vehicleId}.`)
    } catch (err) {
      setError(extractApiError(err))
      if (err.response?.status === 409) {
        await syncLiveWorkflow(routeKey)
      }
    } finally {
      setWorkflowBusy('')
    }
  }

  async function markCollected(vehicleId, binId) {
    if (workflowBusy) return
    const routeKey = result?.route_key
    if (!routeKey) {
      setError('No persisted route key is available. Run Optimize Routes first.')
      return
    }
    if (!window.confirm(`Confirm ${binId} was collected by ${vehicleId}?`)) return

    setWorkflowBusy(`${vehicleId}-${binId}`)
    setError('')
    setNotice('')
    try {
      const payload = await collectBin(routeKey, vehicleId, binId)
      if (payload.data?.route) setResult(payload.data.route)
      // Refresh live bins (so GIS map reflects reset 0% fill) and collection history
      const [binsPayload, historyPayload] = await Promise.all([
        getBins(),
        getCollectionHistory({ limit: 50 }).catch(() => ({ data: { records: [] } })),
      ])
      setBins(binsPayload.data || [])
      setHistory(historyPayload?.data?.records || [])
      window.dispatchEvent(new CustomEvent('collection-status-updated'))

      const vehicleCompleted = payload.data?.vehicle_status === 'COLLECTED'
      const nextStop = payload.data?.next_stop_bin_id
      setNotice(
        vehicleCompleted
          ? `${binId} marked collected (fill reset to 0%). Route completed for ${vehicleId}!`
          : nextStop
            ? `${binId} marked collected (fill reset to 0%). Vehicle moved to ${binId}; next stop: ${nextStop}.`
            : `${binId} marked collected (fill reset to 0%).`,
      )
    } catch (err) {
      setError(extractApiError(err))
      if (err.response?.status === 409) {
        await syncLiveWorkflow(routeKey)
      }
    } finally {
      setWorkflowBusy('')
    }
  }

  if (loading) return <LoadingState text="Loading optimized routes..." />
  if (error && !result) return <ErrorState message={error} onRetry={load} />

  const summary = result?.summary || {}
  const progress = result?.progress || {}
  const vehicles = result?.vehicles || []
  const unassignedBins = result?.unassigned_bins || []
  const totalAssigned = progress.total_bins ?? summary.assigned_bins ?? 0
  const collectedBins = progress.collected_bins ?? summary.collected_bins ?? 0
  const completionPct =
    progress.completion_percentage ?? summary.completion_percentage ?? 0

  return (
    <div className="page-stack">
      <div className="route-toolbar">
        <div>
          <span className="route-status">
            <StatusBadge status={result?.status || 'UNKNOWN'} />
          </span>
          {result?.route_key && <small>Route: {result.route_key}</small>}
          {result?.generated_at && (
            <small>Updated {new Date(result.generated_at).toLocaleString()}</small>
          )}
        </div>
        <div style={{ display: 'flex', gap: 8 }}>
          <button
            className="secondary-button"
            type="button"
            onClick={load}
            disabled={loading || optimizing || Boolean(workflowBusy)}
            style={{ display: 'flex', alignItems: 'center', gap: 6 }}
          >
            <RefreshCw size={14} />
            Refresh
          </button>
          <button
            className="primary-button"
            type="button"
            onClick={runOptimization}
            disabled={optimizing || Boolean(workflowBusy)}
          >
            <Play size={16} />
            {optimizing ? 'Optimizing...' : 'Optimize Routes'}
          </button>
        </div>
      </div>

      {notice && <div className="success-state">{notice}</div>}
      {error && <ErrorState message={error} onRetry={load} />}
      {result?.message && result.status !== 'available' && (
        <div className="info-state">
          <MapPin size={18} />
          {result.message}
        </div>
      )}

      <div className="stats-grid stats-grid-four">
        <StatCard
          title="Available vehicles"
          value={summary.available_vehicles ?? summary.vehicles_used ?? 0}
          icon={Truck}
          detail={`${summary.vehicles_used ?? 0} assigned`}
        />
        <StatCard
          title="Bins requiring collection"
          value={summary.selected_bins ?? summary.assigned_bins ?? 0}
          icon={MapPin}
          tone="amber"
          detail={`${totalAssigned} assigned`}
        />
        <StatCard
          title="Waste demand"
          value={`${summary.total_demand_litres ?? summary.total_collected_litres ?? 0} L`}
          icon={Weight}
          tone="blue"
          detail={`${summary.fleet_utilization_pct ?? 0}% fleet utilized`}
        />
        <StatCard
          title="Route distance"
          value={`${summary.total_distance_km ?? summary.distance_to_last_stop_sum_km ?? 0} km`}
          icon={Navigation}
          tone="green"
          detail={`${completionPct}% completed`}
        />
      </div>

      {totalAssigned > 0 && (
        <article className="chart-card progress-summary">
          <div className="progress-summary-head">
            <strong style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
              <CheckCircle2 size={16} color="#2a8555" />
              Collection progress
            </strong>
            <span>
              {collectedBins} / {totalAssigned} bins collected ({completionPct}%)
              {progress.in_progress_bins ? ` · ${progress.in_progress_bins} in progress` : ''}
              {progress.pending_bins ? ` · ${progress.pending_bins} pending` : ''}
            </span>
          </div>
          <div className="capacity-bar">
            <span style={{ width: `${Math.min(completionPct, 100)}%` }} />
          </div>
        </article>
      )}

      <GISMap bins={bins} routes={vehicles} routeKey={result?.route_key} />

      {unassignedBins.length > 0 && (
        <article className="chart-card">
          <div className="card-heading">
            <div>
              <h2>Unassigned bins ({unassignedBins.length})</h2>
              <p>Bins that could not be assigned without violating constraints</p>
            </div>
          </div>
          <ul className="unassigned-list">
            {unassignedBins.map((item) => (
              <li key={item.bin_id}>
                <strong>{item.bin_id}</strong>
                <StatusBadge status={item.priority} />
                {item.waste_litres != null && <span>{item.waste_litres} L</span>}
                <span className="stop-meta">{item.reason}</span>
              </li>
            ))}
          </ul>
        </article>
      )}

      {vehicles.length ? (
        <div className="route-grid">
          {vehicles.map((v) => {
            const util = v.capacity_utilization_pct ?? v.capacity_utilization
            const capacity = v.capacity_litres
            const load = v.total_load_litres
            const vehicleStatus = String(v.vehicle_status || 'PENDING').toUpperCase()
            const isStarting = workflowBusy === v.vehicle_id
            const currentPos = resolveVehiclePosition(v)
            const posLabel = formatVehiclePositionLabel(currentPos)
            const orderedStops = (v.stops || v.assigned_bins || []).slice().sort((a, b) => {
              const na = typeof a === 'object' && a !== null ? Number(a.stop_number || 0) : 0
              const nb = typeof b === 'object' && b !== null ? Number(b.stop_number || 0) : 0
              return na - nb
            })
            const remainingCount =
              v.remaining_stop_count ??
              orderedStops.filter(
                (s) => typeof s !== 'object' || String(s?.collection_status || 'PENDING').toUpperCase() !== 'COLLECTED',
              ).length
            const nextStopId =
              v.next_stop_bin_id ??
              (() => {
                const rem = orderedStops.filter(
                  (s) => typeof s === 'object' && s !== null && String(s.collection_status || 'PENDING').toUpperCase() !== 'COLLECTED',
                )
                const active = rem.find((s) => String(s.collection_status || '').toUpperCase() === 'IN_PROGRESS')
                return (active || rem[0])?.bin_id || null
              })()

            return (
              <article className="route-card" key={v.vehicle_id}>
                <div className="route-card-head">
                  <div className="vehicle-icon">
                    <Truck size={19} />
                  </div>
                  <div>
                    <h2>{v.vehicle_name || v.vehicle_id}</h2>
                    <p>{v.vehicle_id}</p>
                  </div>
                  <StatusBadge
                    status={vehicleStatus}
                    label={vehicleStatus === 'COLLECTED' ? 'COMPLETED' : undefined}
                  />
                </div>

                <div className="position-chip" title="Simulated position tracking based on completed stops (not real GPS)">
                  <MapPin size={12} />
                  <span>{posLabel}</span>
                </div>

                {vehicleStatus !== 'COLLECTED' && vehicleStatus !== 'UNUSED' && (
                  <button
                    className="secondary-button start-collection-button"
                    type="button"
                    disabled={Boolean(workflowBusy) || vehicleStatus === 'IN_PROGRESS'}
                    onClick={() => startCollection(v.vehicle_id)}
                  >
                    {isStarting
                      ? 'Starting...'
                      : vehicleStatus === 'IN_PROGRESS'
                        ? 'Collection in progress'
                        : 'Start collection'}
                  </button>
                )}

                <dl className="route-metrics">
                  <div>
                    <dt>Load</dt>
                    <dd>{load ?? 0} L</dd>
                  </div>
                  <div>
                    <dt>Capacity</dt>
                    <dd>{capacity ?? '--'} L</dd>
                  </div>
                  <div>
                    <dt>Remaining stops</dt>
                    <dd>{remainingCount}{nextStopId ? ` · Next ${nextStopId}` : ''}</dd>
                  </div>
                  <div>
                    <dt>Remaining distance</dt>
                    <dd>{v.remaining_distance_km ?? v.distance_km ?? v.distance_to_last_stop_km ?? '--'} km</dd>
                  </div>
                </dl>

                <div className="capacity-bar">
                  <span style={{ width: `${Math.min(util || 0, 100)}%` }} />
                </div>

                <h3>Stop sequence</h3>
                <ol className="stop-list">
                  {orderedStops.map((s, index) => {
                    const isObj = typeof s === 'object' && s !== null
                    const binId = isObj ? s.bin_id : s
                    const stopNum = isObj ? (s.stop_number ?? index + 1) : index + 1
                    const waste = isObj ? s.waste_litres : null
                    const collectionStatus = isObj
                      ? String(s.collection_status || 'PENDING').toUpperCase()
                      : 'PENDING'
                    const isNextStop =
                      collectionStatus !== 'COLLECTED' &&
                      (Boolean(isObj && s.is_next_stop) || binId === nextStopId)
                    const isCollecting = workflowBusy === `${v.vehicle_id}-${binId}`

                    return (
                      <li key={`${binId}-${index}`} className={collectionStatus === 'COLLECTED' ? 'stop-collected' : isNextStop ? 'stop-next' : undefined}>
                        <span>{stopNum}</span>
                        <div className="stop-info">
                          <strong>
                            {binId}
                            {isNextStop && <em className="next-stop-tag">NEXT</em>}
                          </strong>
                          {waste != null && <small className="stop-meta">{waste} L</small>}
                        </div>
                        <div className="stop-badges">
                          {isObj && s.priority && <StatusBadge status={s.priority} />}
                          <StatusBadge status={collectionStatus} />
                          {vehicleStatus === 'IN_PROGRESS' && collectionStatus !== 'COLLECTED' && (
                            <button
                              className="collect-bin-button"
                              type="button"
                              disabled={Boolean(workflowBusy)}
                              onClick={() => markCollected(v.vehicle_id, binId)}
                            >
                              {isCollecting ? 'Saving...' : 'Mark collected'}
                            </button>
                          )}
                        </div>
                      </li>
                    )
                  })}
                </ol>
              </article>
            )
          })}
        </div>
      ) : (
        <div className="empty-state">
          No vehicle routes are available. Use Optimize Routes to request a fresh result.
        </div>
      )}

      <article className="chart-card table-card">
        <div className="card-heading" style={{ padding: '16px 18px 8px' }}>
          <div>
            <h2>Collection history</h2>
            <p>Completed bin collections persisted in Supabase</p>
          </div>
          <span className="synthetic-badge">{history.length} RECORDS</span>
        </div>
        <div className="table-scroll">
          <table className="data-table">
            <thead>
              <tr>
                <th>Bin ID</th>
                <th>Vehicle ID</th>
                <th>Route Key</th>
                <th>Waste Collected</th>
                <th>Collected At</th>
                <th>Status</th>
              </tr>
            </thead>
            <tbody>
              {history.map((rec) => (
                <tr key={rec.id || `${rec.route_key}-${rec.vehicle_id}-${rec.bin_id}`}>
                  <td><strong>{rec.bin_id}</strong></td>
                  <td>{rec.vehicle_id}</td>
                  <td><small className="stop-meta">{rec.route_key}</small></td>
                  <td>{rec.waste_litres} L</td>
                  <td>{rec.collected_at ? new Date(rec.collected_at).toLocaleString() : '--'}</td>
                  <td><StatusBadge status={rec.collection_status} /></td>
                </tr>
              ))}
            </tbody>
          </table>
          {!history.length && (
            <div className="empty-state">No bins have been collected yet.</div>
          )}
        </div>
      </article>
    </div>
  )
}
