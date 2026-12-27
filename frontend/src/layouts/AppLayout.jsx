import { useEffect, useState } from 'react'
import { NavLink, Outlet, useLocation } from 'react-router-dom'
import { Activity, BarChart3, Bell, ChevronLeft, ChevronRight, History, LayoutDashboard, Menu, Navigation, PackageOpen, X } from 'lucide-react'
import { getHealth } from '../services/api'

const navItems = [
  { to: '/', label: 'Overview', icon: LayoutDashboard },
  { to: '/bins', label: 'Bin monitoring', icon: PackageOpen },
  { to: '/predictions', label: 'ML predictions', icon: Activity },
  { to: '/routes', label: 'Route optimization', icon: Navigation },
  { to: '/analytics', label: 'Analytics', icon: BarChart3 },
  { to: '/sensor-history', label: 'Sensor history', icon: History },
]
const titles = {
  '/': ['Overview', 'Monitor the city waste network'],
  '/bins': ['Bin monitoring', 'Live fill levels and bin conditions'],
  '/predictions': ['ML predictions', 'Random Forest fill-level forecasts'],
  '/routes': ['Route optimization', 'Plan efficient collection routes'],
  '/analytics': ['Analytics', 'Historical trends and waste insights'],
  '/sensor-history': ['Sensor history', 'Synthetic sensor readings from Supabase'],
}

export default function AppLayout() {
  const [collapsed, setCollapsed] = useState(false)
  const [mobileOpen, setMobileOpen] = useState(false)
  const [health, setHealth] = useState(null)
  const location = useLocation()
  const [title, subtitle] = titles[location.pathname] || ['Dashboard', 'Waste operations']
  useEffect(() => {
    getHealth().then(setHealth).catch(() => setHealth({ status: 'degraded', database: 'unreachable' }))
  }, [])
  useEffect(() => setMobileOpen(false), [location.pathname])

  return (
    <div className={`app-shell ${collapsed ? 'sidebar-collapsed' : ''}`}>
      <aside className={`sidebar ${mobileOpen ? 'mobile-open' : ''}`}>
        <div className="brand">
          <div className="brand-mark"><PackageOpen size={21} /></div>
          {!collapsed && <div><strong>GreenCity</strong><span>Waste Intelligence</span></div>}
        </div>
        <button className="sidebar-close" type="button" onClick={() => setMobileOpen(false)} aria-label="Close menu"><X /></button>
        <nav className="nav-list">
          {navItems.map(({ to, label, icon: Icon }) => (
            <NavLink key={to} to={to} end={to === '/'} className={({ isActive }) => `nav-item ${isActive ? 'active' : ''}`} title={collapsed ? label : undefined}>
              <Icon size={19} />{!collapsed && <span>{label}</span>}
            </NavLink>
          ))}
        </nav>
        <button className="collapse-button" type="button" onClick={() => setCollapsed((value) => !value)}>
          {collapsed ? <ChevronRight size={17} /> : <ChevronLeft size={17} />}
        </button>
      </aside>
      {mobileOpen && <button className="mobile-overlay" type="button" aria-label="Close menu" onClick={() => setMobileOpen(false)} />}
      <main className="main-content">
        <header className="topbar">
          <button className="menu-button" type="button" onClick={() => setMobileOpen(true)} aria-label="Open menu"><Menu size={21} /></button>
          <div className="page-heading"><h1>{title}</h1><p>{subtitle}</p></div>
          <div className="topbar-actions">
            <span className={`system-health ${health?.status === 'healthy' ? 'healthy' : ''}`}><span className="health-dot" />{health?.status === 'healthy' ? 'System healthy' : 'System degraded'}</span>
            <button className="icon-button" type="button" title="Notifications"><Bell size={18} /></button>
            <div className="avatar">SW</div>
          </div>
        </header>
        <div className="page-content"><Outlet /></div>
      </main>
    </div>
  )
}
