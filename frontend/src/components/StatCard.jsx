export default function StatCard({ title, value, icon: Icon, tone = 'green', detail }) {
  return (
    <article className="stat-card">
      <div>
        <p className="stat-title">{title}</p>
        <h3 className="stat-value">{value ?? '--'}</h3>
        {detail && <p className="stat-detail">{detail}</p>}
      </div>
      {Icon && <div className={`stat-icon stat-icon-${tone}`}><Icon size={20} /></div>}
    </article>
  )
}
