export default function StatusBadge({ status }) {
  const normalized = String(status || 'UNKNOWN').toUpperCase()
  const tone = {
    NORMAL: 'badge-normal',
    WARNING: 'badge-warning',
    CRITICAL: 'badge-critical',
  }[normalized] || 'badge-neutral'
  return <span className={`badge ${tone}`}><span className="badge-dot" />{normalized.replaceAll('_', ' ')}</span>
}
