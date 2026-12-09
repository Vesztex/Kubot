import { Activity, ArrowUpRight, Brain, LogOut, Pause, Play, Settings2 } from 'lucide-react'
import { NavLink, Outlet, useNavigate } from 'react-router-dom'
import { toast } from 'sonner'
import { api } from '@/lib/api'
import { latencyLabel } from '@/lib/console-state'
import { useConsole } from '@/lib/use-console'
import { ErrorNotice } from './ui'

const navigation = [
  { to: '/', label: 'Overview', icon: Activity },
  { to: '/memory', label: 'Memory', icon: Brain },
  { to: '/settings', label: 'Settings', icon: Settings2 },
]

export function Layout() {
  const { status, error, saving, refresh, update } = useConsole()
  const navigate = useNavigate()

  async function toggleMute() {
    if (!status) return
    try {
      await update({ muted: !status.config.muted })
      toast.success(status.config.muted ? 'Activity resumed' : 'All activity paused')
    } catch (error) {
      toast.error(error instanceof Error ? error.message : 'Unable to update controls')
    }
  }

  async function logout() {
    try {
      await api('/api/logout', { method: 'POST' })
      navigate('/login', { replace: true })
    } catch (error) {
      toast.error(error instanceof Error ? error.message : 'Unable to sign out')
    }
  }

  return (
    <div className="app-shell">
      <aside className="sidebar">
        <NavLink to="/" className="brand" aria-label="KuBot home">
          <span className="brand-badge">Ku</span>
          <span><strong>KuBot</strong><small>Community Console</small></span>
        </NavLink>
        <p className="nav-label">WORKSPACE</p>
        <nav aria-label="Main navigation">
          {navigation.map(({ to, label, icon: Icon }) => (
            <NavLink key={to} to={to} end={to === '/'} className={({ isActive }) => `nav-link ${isActive ? 'active' : ''}`}>
              <Icon size={18} /><span>{label}</span><ArrowUpRight className="nav-arrow" size={14} />
            </NavLink>
          ))}
        </nav>
        <div className="sidebar-footer">
          <span className={`status-dot ${status?.bot.ready ? '' : 'offline'}`} />
          <span>{status?.bot.ready ? 'Gateway connected' : 'Waiting for gateway'}</span>
          <small>Less noise. More connection.</small>
        </div>
      </aside>
      <div className="main-shell">
        <header className="topbar">
          <div className="bot-handle">
            <span className={`status-dot ${status?.bot.ready ? '' : 'offline'}`} />
            <strong>{status?.bot.user || 'KuBot'}</strong>
          </div>
          <div className="topbar-meta">
            <span className="pill model-pill" title={status?.config.main_model}>{status?.config.main_model || 'Loading model…'}</span>
            <span className="pill latency-pill">Gateway · {latencyLabel(status?.latency)}</span>
          </div>
          <div className="actions">
            <button className={`button small ${status?.config.muted ? 'accent' : ''}`} onClick={toggleMute} disabled={!status || saving}>
              {status?.config.muted ? <Play size={14} /> : <Pause size={14} />}
              {status?.config.muted ? 'Resume' : 'Mute / Pause'}
            </button>
            <button className="button small" onClick={logout}><LogOut size={14} />Logout</button>
          </div>
        </header>
        <main id="main-content" className="main-content">
          {error && <ErrorNotice message={error} onRetry={() => void refresh()} />}
          <Outlet />
        </main>
        <footer className="main-footer"><span>KuBot Console</span><span>Built for the conversation.</span></footer>
      </div>
    </div>
  )
}
