import { Radio } from 'lucide-react'
import { eventBadge } from '@/lib/console-state'
import { useConsole } from '@/lib/use-console'
import { EmptyState } from './ui'

export function EventFeed() {
  const { events, stream, status } = useConsole()
  const feed = events.filter(event => ['reply', 'react', 'silent', 'error', 'control'].includes(eventBadge(event)))
  return <section className="card feed-card"><div className="section-heading"><div><p className="eyebrow">IN THE MOMENT</p><h2>Live Evaluator Feed</h2></div><span className={`live-label ${stream === 'live' ? '' : 'muted'}`}><Radio size={14} />{stream === 'live' ? 'Live stream' : stream === 'connecting' ? 'Connecting…' : 'Reconnecting…'}</span></div>{feed.length === 0 ? <EmptyState title="Listening for the next moment">Recent decisions appear here as the event stream connects.</EmptyState> : <div className="feed-list">{feed.map(event => {
    const badge = eventBadge(event)
    const channel = event.channel_name || status?.channels.find(channel => String(channel.channel_id) === String(event.channel_id))?.channel_name
    return <article className="feed-row" key={event.id}><span className={`event-badge ${badge}`}>{badge}</span><div className="feed-content"><div className="feed-meta"><strong>{channel ? `#${channel}` : event.channel_id ? `#${event.channel_id}` : 'Console'}</strong>{event.shadow && <span className="pill">Dry run</span>}{event.model && <span className="mono muted">{event.model}</span>}{event.latency_ms != null && <span className="muted">{event.latency_ms} ms</span>}</div><p>{event.reason || (event.kind === 'control' ? `Controls updated: ${Object.keys(event.patch || {}).map(key => key.replaceAll('_', ' ')).join(', ')}` : event.stage ? `An error occurred during ${event.stage}.` : event.kind === 'reply' ? 'Reply delivered.' : 'Decision recorded.')}</p></div><time dateTime={new Date(event.ts * 1000).toISOString()} title={new Date(event.ts * 1000).toLocaleString()}>{new Date(event.ts * 1000).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', second: '2-digit' })}</time></article>
  })}</div>}</section>
}
