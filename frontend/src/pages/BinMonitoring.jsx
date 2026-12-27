import { useEffect, useMemo, useState } from 'react'
import { Search } from 'lucide-react'
import { getBins } from '../services/api'
import StatusBadge from '../components/StatusBadge'
import LoadingState from '../components/LoadingState'
import ErrorState from '../components/ErrorState'

export default function BinMonitoring() {
  const [bins, setBins] = useState([])
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const [search, setSearch] = useState('')
  const [status, setStatus] = useState('ALL')
  const [sort, setSort] = useState('desc')
  const [selected, setSelected] = useState(null)

  async function load() {
    setLoading(true); setError('')
    try { const payload = await getBins(); setBins(payload.data || []) }
    catch (err) { setError(err.response?.data?.error || err.message) }
    finally { setLoading(false) }
  }
  useEffect(() => { load() }, [])
  const filtered = useMemo(() => bins.filter((b) => (
    b.id.toLowerCase().includes(search.toLowerCase()) &&
    (status === 'ALL' || b.priority === status)
  )).sort((a, b) => {
    const av = a.current_fill ?? -1, bv = b.current_fill ?? -1
    return sort === 'desc' ? bv - av : av - bv
  }), [bins, search, status, sort])

  if (loading) return <LoadingState text="Loading bin network..." />
  if (error) return <ErrorState message={error} onRetry={load} />

  return (
    <div className="page-stack">
      <div className="toolbar">
        <label className="search-box"><Search size={17}/><input value={search} onChange={(e) => setSearch(e.target.value)} placeholder="Search bin ID..." /></label>
        <select value={status} onChange={(e) => setStatus(e.target.value)}><option value="ALL">All statuses</option><option>NORMAL</option><option>WARNING</option><option>CRITICAL</option><option>UNKNOWN</option></select>
        <select value={sort} onChange={(e) => setSort(e.target.value)}><option value="desc">Fill: high to low</option><option value="asc">Fill: low to high</option></select>
      </div>
      <article className="chart-card table-card">
        <div className="table-scroll">
          <table className="data-table">
            <thead><tr><th>Bin ID</th><th>Location</th><th>Current fill</th><th>Status</th><th>Last updated</th><th>Waste volume</th></tr></thead>
            <tbody>{filtered.map((b) => (
              <tr key={b.id} onClick={() => setSelected(b)}>
                <td><strong>{b.id}</strong></td><td>{b.location_name || '--'}</td>
                <td><div className="fill-cell"><div className="progress"><span style={{ width: `${b.current_fill ?? 0}%` }} /></div><strong>{b.current_fill == null ? '--' : `${b.current_fill}%`}</strong></div></td>
                <td><StatusBadge status={b.priority} /></td><td>{b.last_recorded_at ? new Date(b.last_recorded_at).toLocaleString() : '--'}</td><td>{b.waste_volume_litres == null ? '--' : `${b.waste_volume_litres} L`}</td>
              </tr>
            ))}</tbody>
          </table>
          {!filtered.length && <div className="empty-state">No bins match the selected filters.</div>}
        </div>
      </article>
      {selected && <div className="detail-drawer-backdrop" onClick={() => setSelected(null)}><aside className="detail-drawer" onClick={(e) => e.stopPropagation()}><button className="drawer-close" type="button" onClick={() => setSelected(null)}>×</button><h2>{selected.id}</h2><p className="drawer-location">{selected.location_name || 'Location unavailable'}</p><StatusBadge status={selected.priority}/><dl className="detail-grid"><div><dt>Fill level</dt><dd>{selected.current_fill == null ? '--' : `${selected.current_fill}%`}</dd></div><div><dt>Capacity</dt><dd>{selected.capacity_litres == null ? '--' : `${selected.capacity_litres} L`}</dd></div><div><dt>Waste volume</dt><dd>{selected.waste_volume_litres == null ? '--' : `${selected.waste_volume_litres} L`}</dd></div><div><dt>Coordinates</dt><dd>{selected.latitude ?? '--'}, {selected.longitude ?? '--'}</dd></div></dl></aside></div>}
    </div>
  )
}
