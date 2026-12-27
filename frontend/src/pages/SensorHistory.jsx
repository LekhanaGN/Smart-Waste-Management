import { useEffect, useMemo, useState } from 'react'
import { Search } from 'lucide-react'
import { Area, AreaChart, CartesianGrid, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts'
import { getReadings } from '../services/api'
import StatusBadge from '../components/StatusBadge'
import LoadingState from '../components/LoadingState'
import ErrorState from '../components/ErrorState'

export default function SensorHistory() {
  const [readings, setReadings] = useState([])
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const [search, setSearch] = useState('')
  const [status, setStatus] = useState('ALL')

  async function load() {
    setLoading(true); setError('')
    try { const payload = await getReadings({ limit: 1000 }); setReadings(payload.data || []) }
    catch (err) { setError(err.response?.data?.error || err.message) }
    finally { setLoading(false) }
  }
  useEffect(() => { load() }, [])

  const filtered = useMemo(() => readings.filter((r) => {
    const level = Number(r.fill_level)
    const readingStatus = level >= 80 ? 'CRITICAL' : level >= 60 ? 'WARNING' : 'NORMAL'
    return r.bin_id.toLowerCase().includes(search.toLowerCase()) && (status === 'ALL' || status === readingStatus)
  }), [readings, search, status])
  const chartData = useMemo(() => filtered.slice().reverse().slice(-100).map((r) => ({
    time: r.recorded_at ? new Date(r.recorded_at).toLocaleDateString(undefined, { month: 'short', day: 'numeric' }) : '--',
    fill: Number(r.fill_level),
  })), [filtered])

  if (loading) return <LoadingState text="Loading synthetic sensor history..." />
  if (error) return <ErrorState message={error} onRetry={load} />

  return (
    <div className="page-stack">
      <div className="synthetic-notice"><span>SYNTHETIC DATA</span><p>No physical sensors are connected. This history is generated data stored in Supabase.</p></div>
      <div className="toolbar"><label className="search-box"><Search size={17}/><input value={search} onChange={(e) => setSearch(e.target.value)} placeholder="Search bin ID..."/></label><select value={status} onChange={(e) => setStatus(e.target.value)}><option value="ALL">All statuses</option><option>NORMAL</option><option>WARNING</option><option>CRITICAL</option></select></div>
      <article className="chart-card"><div className="card-heading"><div><h2>Historical fill-level chart</h2><p>Filtered synthetic readings</p></div></div>{chartData.length ? <div className="chart-wrap"><ResponsiveContainer><AreaChart data={chartData}><defs><linearGradient id="sensorFill" x1="0" y1="0" x2="0" y2="1"><stop offset="5%" stopColor="#35a96f" stopOpacity={0.25}/><stop offset="95%" stopColor="#35a96f" stopOpacity={0}/></linearGradient></defs><CartesianGrid strokeDasharray="3 3" vertical={false}/><XAxis dataKey="time" tick={{fontSize:10}}/><YAxis domain={[0,100]} tick={{fontSize:11}}/><Tooltip/><Area type="monotone" dataKey="fill" name="Fill level" stroke="#35a96f" strokeWidth={2} fill="url(#sensorFill)"/></AreaChart></ResponsiveContainer></div> : <div className="empty-state">No readings match the selected filters.</div>}</article>
      <article className="chart-card table-card"><div className="card-heading"><div><h2>Reading history</h2><p>{filtered.length} matching records</p></div></div><div className="table-scroll"><table className="data-table"><thead><tr><th>Bin ID</th><th>Fill percentage</th><th>Timestamp</th><th>Status</th><th>Source</th></tr></thead><tbody>{filtered.slice(0, 200).map((r) => { const level = Number(r.fill_level); const readingStatus = level >= 80 ? 'CRITICAL' : level >= 60 ? 'WARNING' : 'NORMAL'; return <tr key={r.id || `${r.bin_id}-${r.recorded_at}`}><td><strong>{r.bin_id}</strong></td><td>{level.toFixed(1)}%</td><td>{r.recorded_at ? new Date(r.recorded_at).toLocaleString() : '--'}</td><td><StatusBadge status={readingStatus}/></td><td><span className="source-badge">Synthetic</span></td></tr> })}</tbody></table>{!filtered.length && <div className="empty-state">No sensor history matches the filters.</div>}</div></article>
    </div>
  )
}
