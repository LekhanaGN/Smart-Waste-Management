export default function StatusBadge({ status, label }) {
  const normalized = String(status || 'UNKNOWN').toUpperCase()
  const tone = {
    NORMAL: 'badge-normal',
    COLLECTED: 'badge-normal',
    COMPLETED: 'badge-normal',
    AVAILABLE: 'badge-normal',
    HEALTHY: 'badge-normal',
    IN_PROGRESS: 'badge-progress',
    WARNING: 'badge-warning',
    CRITICAL: 'badge-critical',
  }[normalized] || 'badge-neutral'
  return (
    <span className={`badge ${tone}`}>
      <span className="badge-dot" />
      {label ?? normalized.replaceAll('_', ' ')}
    </span>
  )
}
