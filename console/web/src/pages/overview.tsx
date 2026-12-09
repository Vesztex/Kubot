import { ArrowUpRight, Hash, MessageSquare, Smile, VolumeX, Zap } from 'lucide-react'
import { Link } from 'react-router-dom'
import { toast } from 'sonner'
import { EventFeed } from '@/components/event-feed'
import { PageHeading, Toggle } from '@/components/ui'
import { latencyLabel } from '@/lib/console-state'
import { useConsole } from '@/lib/use-console'
import type { ControlPatch } from '@/lib/types'

export default function Overview() {
  const { status, saving, update } = useConsole()
  async function change(patch: ControlPatch) {
    try { await update(patch); toast.success('Controls updated') }
    catch (error) { toast.error(error instanceof Error ? error.message : 'Unable to update controls') }
  }
  const config = status?.config
  const mode = !status ? 'Connecting' : config?.muted ? 'Paused' : !status.bot.ready ? 'Offline' : config?.autonomous_shadow_mode ? 'Shadow Mode' : 'KuBot Online'
  const channels = config?.autonomous_channel_ids.map(id => status?.channels.find(channel => String(channel.channel_id) === String(id))?.channel_name || String(id)) || []
  const kpis = [
    { label: 'Replies Sent', value: status?.metrics.reply_sent ?? 0, icon: MessageSquare, note: 'Messages delivered' },
    { label: 'Emoji Reactions', value: status?.metrics.evaluator_react ?? 0, icon: Smile, note: 'Evaluator reaction decisions' },
    { label: 'Intentional Silences', value: status?.metrics.evaluator_silent ?? 0, icon: VolumeX, note: 'Space for everyone else' },
    { label: 'Gateway Latency', value: latencyLabel(status?.latency), icon: Zap, note: 'Discord gateway heartbeat' },
  ]

  return (
    <>
      <PageHeading eyebrow="THE BIG PICTURE" title="A little presence. A lot of context." description="A quiet home for your community companion." />
      <section className="card status-hero">
        <div>
          <span className={`mode-badge ${status?.bot.ready && !config?.muted ? 'online' : ''}`}><span className={`status-dot ${status?.bot.ready && !config?.muted ? '' : 'offline'}`} />{mode}</span>
          <h2>{config?.muted ? 'Taking a breather.' : 'Here for the conversation.'}</h2>
          <p className="muted">
            {config?.autonomous_enabled ? 'Autonomous participation is enabled.' : 'Autonomous participation is off.'}
            {config?.autonomous_shadow_mode ? ' Dry run evaluates without autonomous delivery.' : ''}
          </p>
          <div className="channel-summary"><Hash size={15} /><span>{channels.length ? `${channels.length} configured ${channels.length === 1 ? 'channel' : 'channels'} · ${channels.join(', ')}` : 'No autonomous channels selected'}</span></div>
        </div>
        <Link className="button" to="/settings">Fine-tune behavior<ArrowUpRight size={15} /></Link>
      </section>
      <div className="kpi-grid">
        {kpis.map(({ label, value, icon: Icon, note }) => (
          <section className="card kpi" key={label}>
            <div className="kpi-label">{label}<Icon size={16} /></div>
            <div className="kpi-value">{status ? value : '—'}</div><p className="muted">{note}</p>
          </section>
        ))}
      </div>
      <section className="card controls-card">
        <div className="section-heading"><div><p className="eyebrow">YOUR CALL</p><h2>Instant Controls</h2></div><span className="muted text-small">Changes apply immediately</span></div>
        <div className="controls-grid">
          <Toggle label="Autonomous Participation" description="Join conversations in selected channels." checked={!!config?.autonomous_enabled} disabled={!config || saving} onChange={value => void change({ autonomous_enabled: value })} />
          <Toggle label="Shadow Mode (Dry Run)" description="Evaluate silently before going live." checked={!!config?.autonomous_shadow_mode} disabled={!config || saving} onChange={value => void change({ autonomous_shadow_mode: value })} />
          <Toggle label="Allow Web Tools" description="Enable tools for replies and lookups." checked={!!config?.tools_enabled} disabled={!config || saving} onChange={value => void change({ tools_enabled: value })} />
          <Toggle label="Mute All Activity" description="Pause every reply and reaction." checked={!!config?.muted} disabled={!config || saving} onChange={value => void change({ muted: value })} />
        </div>
      </section>
      <EventFeed />
      <p className="footnote">Metrics are runtime counters. Reaction counts include dry-run decisions.{status?.errors_5m ? ` ${status.errors_5m} errors in the last 5 minutes.` : ''}</p>
    </>
  )
}
