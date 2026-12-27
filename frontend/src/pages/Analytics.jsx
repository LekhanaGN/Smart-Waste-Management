import { useEffect, useMemo, useState } from 'react'
import { Area, AreaChart, Bar, BarChart, CartesianGrid, Legend, Line, LineChart, Pie, PieChart, ResponsiveContainer, Tooltip, XAxis, YAxis, Cell } from 'recharts'
import { getBins, getReadings } from '../services/api'
import LoadingState from '../components/LoadingState'
import ErrorState from '../components/ErrorState'

const PIE_COLORS = ['#35a96f', '#f1a72b', '#ef5b5b']

export default function Analytics() {
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const [bins, setBins] = useState([])
  const [readings, setReadings] = useState([])
  const [from, setFrom] = useState('')
  const [to, setTo] = useState('')

  async function load() {
    setLoading(true); setError('')
    try {
      const [binPayload, readingPayload] = await Promise.all([getBins(), getReadings({ limit: 1000 })])
      setBins(binPayload.data || [])
      setReadings(readingPayload.data || [])
    } catch (err) { setError(err.response?.data?.error || err.message) }
    finally { setLoading(false) }
  }
  useEffect(() => { load() }, [])

  const filtered = useMemo(() => readings.filter((r) => {
    if (!r.recorded_at) return true
    const date = new Date(r.recorded_at)
    if (from && date < new Date(`${from}T00:00:00`)) return false
    if (to && date > new Date(`${to}T23:59:59`)) return false
    return true
  }), [readings, from, to])

  const daily = useMemo(() => {
    const map = {}
    filtered.forEach((r) => {
      const day = r.recorded_at ? new Date(r.recorded_at).toISOString().slice(0, 10) : 'Unknown'
      if (!map[day]) map[day] = { total: 0, count: 0, critical: 0 }
      map[day].total += Number(r.fill_level)
      map[day].count += 1
      if (Number(r.fill_level) >= 80) map[day].critical += 1
    })
    return Object.entries(map).sort(([a], [b]) => a.localeCompare(b)).map(([day, v]) => ({
      day: day === 'Unknown' ? day : new Date(`${day}T00:00:00`).toLocaleDateString(undefined, { month: 'short', day: 'numeric' }),
      average: Math.round(v.total / v.count),
      critical: v.critical,
    }))
  }, [filtered])

  const binAverages = useMemo(() => {
    const map = {}
    filtered.forEach((r) => {
      if (!map[r.bin_id]) map[r.bin_id] = { total: 0, count: 0 }
      map[r.bin_id].total += Number(r.fill_level)
      map[r.bin_id].count += 1
    })
    return Object.entries(map).map(([bin, v]) => ({ bin, average: Math.round(v.total / v.count) })).sort((a, b) => b.average - a.average)
  }, [filtered])

  const distribution = useMemo(() => {
    const counts = { NORMAL: 0, WARNING: 0, CRITICAL: 0 }
    filtered.forEach((r) => {
      const level = Number(r.fill_level)
      counts[level >= 80 ? 'CRITICAL' : level >= 60 ? 'WARNING' : 'NORMAL'] += 1
    })
    return Object.entries(counts).map(([name, value]) => ({ name, value }))
  }, [filtered])

  if (loading) return <LoadingState text="Loading analytics..." />
  if (error) return <ErrorState message={error} onRetry={load} />

  return (
    <div className="page-stack">
      <div className="toolbar analytics-toolbar"><span>Synthetic sensor history</span><label>From<input type="date" value={from} onChange={(e) => setFrom(e.target.value)}/></label><label>To<input type="date" value={to} onChange={(e) => setTo(e.target.value)}/></label><button type="button" className="secondary-button" onClick={() => { setFrom(''); setTo('') }}>Clear</button></div>
      <div className="chart-grid chart-grid-main">
        <article className="chart-card span-2"><div className="card-heading"><div><h2>Historical waste fill trend</h2><p>Daily average across available synthetic readings</p></div></div>{daily.length ? <div className="chart-wrap"><ResponsiveContainer><AreaChart data={daily}><defs><linearGradient id="analyticsFill" x1="0" y1="0" x2="0" y2="1"><stop offset="5%" stopColor="#35a96f" stopOpacity={0.25}/><stop offset="95%" stopColor="#35a96f" stopOpacity={0}/></linearGradient></defs><CartesianGrid strokeDasharray="3 3" vertical={false}/><XAxis dataKey="day" tick={{fontSize:11}}/><YAxis domain={[0,100]} tick={{fontSize:11}}/><Tooltip/><Area type="monotone" dataKey="average" name="Average fill" stroke="#35a96f" strokeWidth={2.5} fill="url(#analyticsFill)"/></AreaChart></ResponsiveContainer></div> : <div className="empty-state">No readings match this date range.</div>}</article>
        <article className="chart-card"><div className="card-heading"><div><h2>Waste distribution</h2><p>Reading status breakdown</p></div></div>{distribution.some((d) => d.value) ? <div className="chart-wrap chart-wrap-small"><ResponsiveContainer><PieChart><Pie data={distribution} dataKey="value" innerRadius={55} outerRadius={82} paddingAngle={3}>{distribution.map((entry, i) => <Cell key={entry.name} fill={PIE_COLORS[i]}/>)}</Pie><Tooltip/></PieChart></ResponsiveContainer></div> : <div className="empty-state">No distribution data.</div>}</article>
      </div>
      <div className="chart-grid">
        <article className="chart-card"><div className="card-heading"><div><h2>Average fill by bin</h2><p>Comparison across the selected period</p></div></div>{binAverages.length ? <div className="chart-wrap chart-wrap-bar"><ResponsiveContainer><BarChart data={binAverages.slice(0, 12)}><CartesianGrid strokeDasharray="3 3" vertical={false}/><XAxis dataKey="bin" tick={{fontSize:10}}/><YAxis domain={[0,100]} tick={{fontSize:11}}/><Tooltip/><Bar dataKey="average" name="Average fill" fill="#35a96f" radius={[5,5,0,0]}/></BarChart></ResponsiveContainer></div> : <div className="empty-state">No bin averages available.</div>}</article>
        <article className="chart-card"><div className="card-heading"><div><h2>Critical bin frequency</h2><p>Critical readings per day</p></div></div>{daily.length ? <div className="chart-wrap chart-wrap-bar"><ResponsiveContainer><LineChart data={daily}><CartesianGrid strokeDasharray="3 3" vertical={false}/><XAxis dataKey="day" tick={{fontSize:10}}/><YAxis allowDecimals={false} tick={{fontSize:11}}/><Tooltip/><Legend/><Line type="monotone" dataKey="critical" name="Critical readings" stroke="#ef5b5b" strokeWidth={2.5}/></LineChart></ResponsiveContainer></div> : <div className="empty-state">No critical frequency data.</div>}</article>
      </div>
    </div>
  )
}
