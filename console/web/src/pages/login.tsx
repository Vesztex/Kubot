import { useState, type FormEvent } from 'react'
import { ArrowRight, LockKeyhole } from 'lucide-react'
import { useNavigate } from 'react-router-dom'
import { api } from '@/lib/api'
import { ErrorNotice } from '@/components/ui'

export default function Login() {
  const [password, setPassword] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const navigate = useNavigate()
  async function submit(event: FormEvent) {
    event.preventDefault(); setBusy(true); setError('')
    try { await api('/api/login', { method: 'POST', body: JSON.stringify({ password }) }); navigate('/', { replace: true }) }
    catch (error) { setError(error instanceof Error ? error.message : 'Unable to sign in') }
    finally { setBusy(false) }
  }
  return <main className="login-page"><section className="card login-card"><span className="brand-badge">Ku</span><p className="eyebrow">KUBOT COMMUNITY CONSOLE</p><h1>Welcome back.</h1><p className="muted">A little space to look after your bot.</p><form onSubmit={submit}><label className="field">Console password<input type="password" autoComplete="current-password" autoFocus required value={password} onChange={event => setPassword(event.target.value)} placeholder="Enter your password" /></label>{error && <ErrorNotice message={error} />}<button className="button accent" disabled={busy}>{busy ? 'Signing in…' : 'Sign in'}<ArrowRight size={16} /></button></form><p className="login-note"><LockKeyhole size={13} />Private console · Session protected</p></section></main>
}
