import { useEffect, useState } from 'react'
import { BarChart3, PackageOpen, Truck, TriangleAlert, Gauge, CircleCheck } from 'lucide-react'
import { Area, AreaChart, Bar, BarChart, CartesianGrid, Cell, Pie, PieChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts'
import { getBins, getReadings, getStatistics } from '../services/api'
import StatCard from '../components/StatCard'
import StatusBadge from '../components/StatusBadge'
import LoadingState from '../components/LoadingState'
import ErrorState from '../components/ErrorState'

const COLORS = { CRITICAL: '#ef5b5b', WARNING: '#f1a72b', NORMAL: '#35a96f', UNKNOWN: '#9aa4b2' }

export default function Dashboard() {
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const [stats, setStats] = useState(null)
  const [bins, setBins] = useState([])
  const [readings, setReadings] = useState([])

  async function load() {
    setLoading(true); setError('')
    try {
      const [statistics, binPayload, readingPayload] = await Promise.all([getStatistics(), getBins(), getReadings({ limit: 300 })])
      setStats(statistics.data)
      setBins(binPayload.data || [])
      setReadings(readingPayload.data || [])
    } catch (err) {
      setError(err.response?.data?.error || err.message || 'Backend unavailable')
    } finally { setLoading(false) }
  }
  useEffect(() => {
    load()
    const refresh = () => load()
    window.addEventListener('collection-status-updated', refresh)
    return () => window.removeEventListener('collection-status-updated', refresh)
  }, [])

  if (loading) return <LoadingState text="Loading operations overview..." />
  if (error) return <ErrorState message={error} onRetry={load} />

  const b = stats?.bins || {}
  const p = b.priority_breakdown || {}
  const priorityData = ['NORMAL', 'WARNING', 'CRITICAL'].map((name) => ({ name, value: p[name] || 0 })).filter((item) => item.value > 0)
  const fillData = bins.filter((x) => x.current_fill != null).sort((a, c) => c.current_fill - a.current_fill).slice(0, 5).map((x) => ({ name: x.id, fill: x.current_fill }))
  const trendMap = {}
  readings.forEach((r) => {
    const day = r.recorded_at ? new Date(r.recorded_at).toLocaleDateString(undefined, { month: 'short', day: 'numeric' }) : 'Unknown'
    if (!trendMap[day]) trendMap[day] = { total: 0, count: 0 }
    trendMap[day].total += Number(r.fill_level)
    trendMap[day].count += 1
  })
  const trendData = Object.entries(trendMap).map(([day, value]) => ({ day, fill: Math.round(value.total / value.count) })).reverse()
  const collection = stats?.collection_workflows || {}

  return (
    <div className="page-stack">
      <div className="stats-grid">
        <StatCard title="Total bins" value={b.total} icon={PackageOpen} detail={`${b.active ?? 0} active bins`} />
        <StatCard title="Average fill" value={b.average_fill_level_pct == null ? '--' : `${b.average_fill_level_pct}%`} icon={Gauge} tone="blue" detail={`${b.with_readings ?? 0} reporting`} />
        <StatCard title="Critical bins" value={p.CRITICAL || 0} icon={TriangleAlert} tone="red" detail="At or above 80%" />
        <StatCard title="Warning bins" value={p.WARNING || 0} icon={TriangleAlert} tone="amber" detail="60–79.99% fill" />
        <StatCard title="Normal bins" value={p.NORMAL || 0} icon={CircleCheck} tone="green" detail="Below 60% fill" />
        <StatCard title="Available vehicles" value={stats?.vehicles?.available} icon={Truck} tone="blue" detail={`${stats?.vehicles?.total_available_capacity_litres ?? 0} L capacity`} />
        <StatCard title="Collected bins" value={collection.collected_bins || 0} icon={CircleCheck} tone="green" detail={`${collection.collected_waste_litres || 0} L collected`} />
      </div>

      <div className="chart-grid chart-grid-main">
        <article className="chart-card span-2">
          <div className="card-heading"><div><h2>Daily waste fill trend</h2><p>Average fill percentage from synthetic readings</p></div><span className="synthetic-badge">SYNTHETIC DATA</span></div>
          {trendData.length ? <div className="chart-wrap"><ResponsiveContainer><AreaChart data={trendData}><defs><linearGradient id="fillGreen" x1="0" y1="0" x2="0" y2="1"><stop offset="5%" stopColor="#35a96f" stopOpacity={0.28}/><stop offset="95%" stopColor="#35a96f" stopOpacity={0}/></linearGradient></defs><CartesianGrid strokeDasharray="3 3" vertical={false} stroke="#edf0f2"/><XAxis dataKey="day" tick={{fontSize: 12}}/><YAxis domain={[0, 100]} tick={{fontSize: 12}}/><Tooltip/><Area type="monotone" dataKey="fill" stroke="#35a96f" strokeWidth={2.5} fill="url(#fillGreen)"/></AreaChart></ResponsiveContainer></div> : <div className="empty-state">No historical trend data is available.</div>}
        </article>
        <article className="chart-card">
          <div className="card-heading"><div><h2>Bin status</h2><p>Current priority distribution</p></div></div>
          {priorityData.length ? <div className="chart-wrap chart-wrap-small"><ResponsiveContainer><PieChart><Pie data={priorityData} dataKey="value" innerRadius={58} outerRadius={82} paddingAngle={3}>{priorityData.map((entry) => <Cell key={entry.name} fill={COLORS[entry.name]} />)}</Pie><Tooltip/></PieChart></ResponsiveContainer></div> : <div className="empty-state">No status data available.</div>}
        </article>
      </div>

      <div className="chart-grid">
        <article className="chart-card">
          <div className="card-heading"><div><h2>Top 5 fullest bins</h2><p>Ranked by current fill level</p></div></div>
          {fillData.length ? <div className="chart-wrap chart-wrap-bar"><ResponsiveContainer><BarChart data={fillData} layout="vertical" margin={{ left: 8 }}><CartesianGrid strokeDasharray="3 3" horizontal={false}/><XAxis type="number" domain={[0, 100]} tick={{fontSize:12}}/><YAxis type="category" dataKey="name" width={65} tick={{fontSize:12}}/><Tooltip/><Bar dataKey="fill" radius={[0, 5, 5, 0]} fill="#35a96f" /></BarChart></ResponsiveContainer></div> : <div className="empty-state">No fill readings available.</div>}
        </article>
        <article className="chart-card">
          <div className="card-heading"><div><h2>Recent sensor readings</h2><p>Latest synthetic readings</p></div><BarChart3 size={18}/></div>
          <div className="table-scroll">
            <table className="data-table compact">
              <thead><tr><th>Bin</th><th>Fill</th><th>Status</th><th>Recorded</th></tr></thead>
              <tbody>{readings.slice(0, 8).map((r) => <tr key={r.id || `${r.bin_id}-${r.recorded_at}`}><td><strong>{r.bin_id}</strong></td><td>{Number(r.fill_level).toFixed(1)}%</td><td><StatusBadge status={r.fill_level >= 80 ? 'CRITICAL' : r.fill_level >= 60 ? 'WARNING' : 'NORMAL'} /></td><td>{r.recorded_at ? new Date(r.recorded_at).toLocaleString() : '--'}</td></tr>)}</tbody>
            </table>
            {!readings.length && <div className="empty-state">No sensor readings available.</div>}
          </div>
        </article>
      </div>
    </div>
  )
}
