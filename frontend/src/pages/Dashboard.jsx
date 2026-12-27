import { useCallback, useEffect, useState } from 'react'
import {
  BarChart3,
  CircleCheck,
  Clock3,
  Gauge,
  PackageOpen,
  RefreshCw,
  Route,
  TriangleAlert,
  Truck,
  Weight,
} from 'lucide-react'
import {
  Area,
  AreaChart,
  Bar,
  BarChart,
  CartesianGrid,
  Cell,
  Pie,
  PieChart,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from 'recharts'
import {
  extractApiError,
  getBins,
  getReadings,
  getRoutes,
  getStatistics,
} from '../services/api'
import StatCard from '../components/StatCard'
import StatusBadge from '../components/StatusBadge'
import LoadingState from '../components/LoadingState'
import ErrorState from '../components/ErrorState'

const COLORS = {
  CRITICAL: '#ef5b5b',
  WARNING: '#f1a72b',
  NORMAL: '#35a96f',
  UNKNOWN: '#9aa4b2',
}

export default function Dashboard() {
  const [loading, setLoading] = useState(true)
  const [refreshing, setRefreshing] = useState(false)
  const [error, setError] = useState('')
  const [stats, setStats] = useState(null)
  const [bins, setBins] = useState([])
  const [routeSnapshot, setRouteSnapshot] = useState(null)
  const [readings, setReadings] = useState([])

  const load = useCallback(async (isBackgroundRefresh = false) => {
    if (isBackgroundRefresh) setRefreshing(true)
    else setLoading(true)
    setError('')
    try {
      const [statistics, binPayload, routePayload, readingPayload] = await Promise.all([
        getStatistics(),
        getBins(),
        getRoutes(),
        getReadings({ limit: 300 }),
      ])
      setStats(statistics.data || null)
      setBins(binPayload.data || [])
      setRouteSnapshot(routePayload.data || null)
      setReadings(readingPayload.data || [])
    } catch (err) {
      setError(extractApiError(err, 'Backend unavailable'))
    } finally {
      setLoading(false)
      setRefreshing(false)
    }
  }, [])

  useEffect(() => {
    load(false)
    const refresh = () => load(true)
    window.addEventListener('collection-status-updated', refresh)
    return () => window.removeEventListener('collection-status-updated', refresh)
  }, [load])

  if (loading) return <LoadingState text="Loading operations overview..." />
  if (error && !stats) return <ErrorState message={error} onRetry={() => load(false)} />

  const b = stats?.bins || {}
  const p = b.priority_breakdown || {}
  const vehicles = stats?.vehicles || {}
  const collection = stats?.collection_workflows || {}
  const routeSummary = routeSnapshot?.summary || {}

  const totalAssigned =
    collection.total_assigned_bins ??
    routeSummary.assigned_bins ??
    0
  const collectedBins = collection.collected_bins ?? routeSummary.collected_bins ?? 0
  const pendingCollections =
    collection.pending_collections ?? routeSummary.pending_collections ?? 0
  const inProgressCollections =
    collection.in_progress_collections ?? routeSummary.in_progress_collections ?? 0
  const completionPct =
    collection.completion_percentage ?? routeSummary.completion_percentage ?? 0
  const collectedWaste =
    collection.collected_waste_litres ?? routeSummary.collected_waste_litres ?? 0
  const capacityUtil =
    collection.vehicle_capacity_utilization_pct ??
    vehicles.capacity_utilization_pct ??
    routeSummary.fleet_utilization_pct ??
    0

  const priorityData = ['NORMAL', 'WARNING', 'CRITICAL']
    .map((name) => ({ name, value: p[name] || 0 }))
    .filter((item) => item.value > 0)

  const fillData = bins
    .filter((x) => x.current_fill != null)
    .sort((a, c) => c.current_fill - a.current_fill)
    .slice(0, 5)
    .map((x) => ({ name: x.id, fill: x.current_fill }))

  const trendMap = {}
  readings.forEach((r) => {
    const day = r.recorded_at
      ? new Date(r.recorded_at).toLocaleDateString(undefined, {
          month: 'short',
          day: 'numeric',
        })
      : 'Unknown'
    if (!trendMap[day]) trendMap[day] = { total: 0, count: 0 }
    trendMap[day].total += Number(r.fill_level)
    trendMap[day].count += 1
  })
  const trendData = Object.entries(trendMap)
    .map(([day, value]) => ({ day, fill: Math.round(value.total / value.count) }))
    .reverse()

  return (
    <div className="page-stack">
      {error && <ErrorState message={error} onRetry={() => load(true)} />}

      <div className="route-toolbar">
        <div>
          <span className="route-status">
            <StatusBadge status={routeSnapshot?.status || 'UNKNOWN'} />
          </span>
          {routeSnapshot?.route_key ? (
            <small>Active route: {routeSnapshot.route_key}</small>
          ) : (
            <small>No active optimized route yet</small>
          )}
        </div>
        <button
          className="secondary-button"
          type="button"
          onClick={() => load(true)}
          disabled={refreshing}
          style={{ display: 'flex', alignItems: 'center', gap: 6 }}
        >
          <RefreshCw size={14} />
          {refreshing ? 'Refreshing...' : 'Refresh'}
        </button>
      </div>

      <div className="stats-grid">
        <StatCard
          title="Total bins"
          value={b.total ?? 0}
          icon={PackageOpen}
          detail={`${b.active ?? 0} active bins`}
        />
        <StatCard
          title="Total vehicles"
          value={vehicles.total ?? 0}
          icon={Truck}
          tone="blue"
          detail={`${vehicles.available ?? 0} available · ${vehicles.total_available_capacity_litres ?? 0} L`}
        />
        <StatCard
          title="Bins requiring collection"
          value={b.requiring_collection ?? 0}
          icon={Route}
          tone="amber"
          detail="At or above 65% fill"
        />
        <StatCard
          title="Critical bins"
          value={p.CRITICAL || 0}
          icon={TriangleAlert}
          tone="red"
          detail="At or above 80%"
        />
        <StatCard
          title="Warning bins"
          value={p.WARNING || 0}
          icon={TriangleAlert}
          tone="amber"
          detail="60–79.99% fill"
        />
        <StatCard
          title="Average fill"
          value={b.average_fill_level_pct == null ? '--' : `${b.average_fill_level_pct}%`}
          icon={Gauge}
          tone="blue"
          detail={`${b.with_readings ?? 0} reporting`}
        />
      </div>

      <div className="stats-grid">
        <StatCard
          title="Total assigned bins"
          value={totalAssigned}
          icon={Route}
          tone="blue"
          detail={`${routeSummary.vehicles_used ?? collection.vehicles?.total ?? 0} vehicles assigned`}
        />
        <StatCard
          title="Collected bins"
          value={collectedBins}
          icon={CircleCheck}
          tone="green"
          detail={`${collectedWaste} L collected`}
        />
        <StatCard
          title="Pending collections"
          value={pendingCollections}
          icon={Clock3}
          tone="amber"
          detail="Awaiting collection"
        />
        <StatCard
          title="In-progress collections"
          value={inProgressCollections}
          icon={Truck}
          tone="blue"
          detail="Currently active"
        />
        <StatCard
          title="Collection completion"
          value={`${completionPct}%`}
          icon={CircleCheck}
          tone="green"
          detail={`${collectedBins} / ${totalAssigned} stops`}
        />
        <StatCard
          title="Vehicle utilization"
          value={`${capacityUtil}%`}
          icon={Weight}
          tone="blue"
          detail={`${collection.total_waste_litres ?? 0} L assigned load`}
        />
      </div>

      <div className="chart-grid chart-grid-main">
        <article className="chart-card span-2">
          <div className="card-heading">
            <div>
              <h2>Daily waste fill trend</h2>
              <p>Average fill percentage from synthetic readings</p>
            </div>
            <span className="synthetic-badge">SYNTHETIC DATA</span>
          </div>
          {trendData.length ? (
            <div className="chart-wrap">
              <ResponsiveContainer>
                <AreaChart data={trendData}>
                  <defs>
                    <linearGradient id="fillGreen" x1="0" y1="0" x2="0" y2="1">
                      <stop offset="5%" stopColor="#35a96f" stopOpacity={0.28} />
                      <stop offset="95%" stopColor="#35a96f" stopOpacity={0} />
                    </linearGradient>
                  </defs>
                  <CartesianGrid strokeDasharray="3 3" vertical={false} stroke="#edf0f2" />
                  <XAxis dataKey="day" tick={{ fontSize: 12 }} />
                  <YAxis domain={[0, 100]} tick={{ fontSize: 12 }} />
                  <Tooltip />
                  <Area
                    type="monotone"
                    dataKey="fill"
                    stroke="#35a96f"
                    strokeWidth={2.5}
                    fill="url(#fillGreen)"
                  />
                </AreaChart>
              </ResponsiveContainer>
            </div>
          ) : (
            <div className="empty-state">No historical trend data is available.</div>
          )}
        </article>
        <article className="chart-card">
          <div className="card-heading">
            <div>
              <h2>Bin status</h2>
              <p>Current priority distribution</p>
            </div>
          </div>
          {priorityData.length ? (
            <div className="chart-wrap chart-wrap-small">
              <ResponsiveContainer>
                <PieChart>
                  <Pie
                    data={priorityData}
                    dataKey="value"
                    innerRadius={58}
                    outerRadius={82}
                    paddingAngle={3}
                  >
                    {priorityData.map((entry) => (
                      <Cell key={entry.name} fill={COLORS[entry.name]} />
                    ))}
                  </Pie>
                  <Tooltip />
                </PieChart>
              </ResponsiveContainer>
            </div>
          ) : (
            <div className="empty-state">No status data available.</div>
          )}
        </article>
      </div>

      <div className="chart-grid">
        <article className="chart-card">
          <div className="card-heading">
            <div>
              <h2>Top 5 fullest bins</h2>
              <p>Ranked by current fill level</p>
            </div>
          </div>
          {fillData.length ? (
            <div className="chart-wrap chart-wrap-bar">
              <ResponsiveContainer>
                <BarChart data={fillData} layout="vertical" margin={{ left: 8 }}>
                  <CartesianGrid strokeDasharray="3 3" horizontal={false} />
                  <XAxis type="number" domain={[0, 100]} tick={{ fontSize: 12 }} />
                  <YAxis type="category" dataKey="name" width={65} tick={{ fontSize: 12 }} />
                  <Tooltip />
                  <Bar dataKey="fill" radius={[0, 5, 5, 0]} fill="#35a96f" />
                </BarChart>
              </ResponsiveContainer>
            </div>
          ) : (
            <div className="empty-state">No fill readings available.</div>
          )}
        </article>
        <article className="chart-card">
          <div className="card-heading">
            <div>
              <h2>Recent sensor readings</h2>
              <p>Latest synthetic readings</p>
            </div>
            <BarChart3 size={18} />
          </div>
          <div className="table-scroll">
            <table className="data-table compact">
              <thead>
                <tr>
                  <th>Bin</th>
                  <th>Fill</th>
                  <th>Status</th>
                  <th>Recorded</th>
                </tr>
              </thead>
              <tbody>
                {readings.slice(0, 8).map((r) => (
                  <tr key={r.id || `${r.bin_id}-${r.recorded_at}`}>
                    <td>
                      <strong>{r.bin_id}</strong>
                    </td>
                    <td>{Number(r.fill_level).toFixed(1)}%</td>
                    <td>
                      <StatusBadge
                        status={
                          r.fill_level >= 80
                            ? 'CRITICAL'
                            : r.fill_level >= 60
                              ? 'WARNING'
                              : 'NORMAL'
                        }
                      />
                    </td>
                    <td>
                      {r.recorded_at ? new Date(r.recorded_at).toLocaleString() : '--'}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
            {!readings.length && (
              <div className="empty-state">No sensor readings available.</div>
            )}
          </div>
        </article>
      </div>
    </div>
  )
}
