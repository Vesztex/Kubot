import { Check, Pencil, Trash2, X } from 'lucide-react'
import { memoryKinds, memoryText, memoryTitle } from '@/lib/console-state'
import type { Episode, MemoryCard, MemoryKind, PendingMemory } from '@/lib/types'

const stamp = (value: string | null) => value ? new Date(value).toLocaleString() : 'Undated'
type DeleteAction = (path: string, title: string) => void

export function ConfirmedCards({ cards, kind, onEdit, onDelete }: {
  cards: MemoryCard[]
  kind: MemoryKind
  onEdit: (item: MemoryCard) => void
  onDelete: DeleteAction
}) {
  return <div className="memory-grid">{cards.map(item => (
    <article className="card memory-card" key={item.id}>
      <div className="section-heading">
        <span className="eyebrow">{memoryKinds[kind].toUpperCase()}</span>
        <div className="actions">
          <button className="icon-button" aria-label={`Edit ${memoryTitle(item)}`} onClick={() => onEdit(item)}><Pencil size={15} /></button>
          <button className="icon-button danger" aria-label={`Delete ${memoryTitle(item)}`} onClick={() => onDelete(`/api/memory/${kind}/${item.id}`, memoryTitle(item))}><Trash2 size={15} /></button>
        </div>
      </div>
      <h3>{memoryTitle(item)}</h3>
      {'traits' in item && item.traits.length > 0 && (
        <div className="tags">{item.traits.map(trait => <span className="pill" key={trait}>{trait}</span>)}</div>
      )}
      <p className="card-body">{'notes' in item ? item.notes || 'No notes yet.' : memoryText(item)}</p>
      {'interests' in item && item.interests.length > 0 && <p className="muted text-small">Interests · {item.interests.join(', ')}</p>}
      {'relationships' in item && item.relationships.length > 0 && (
        <div className="member-relationships">{item.relationships.map((relationship, index) => (
          <p key={index}><strong>{relationship.direction === 'to' ? '→' : '←'} {relationship.other_name}</strong><span>{relationship.content}</span></p>
        ))}</div>
      )}
      {'alts' in item && item.alts.map(alt => (
        <p className="alternative" key={alt.id}><span className="muted text-small">{alt.is_conflicting ? 'Conflicting meaning' : 'Alternative meaning'}</span>{alt.meaning}</p>
      ))}
      {'occurred_at' in item && <p className="muted text-small">Occurred · {stamp(item.occurred_at)}</p>}
      <div className="card-footer"><span>Guild {String(item.guild_id)}</span><span>v{item.version} · {stamp(item.updated_at)}</span></div>
    </article>
  ))}</div>
}

export function PendingCards({ items, busy, onReview }: {
  items: PendingMemory[]
  busy: boolean
  onReview: (id: number, action: 'confirm' | 'reject') => void
}) {
  return <div className="memory-grid">{items.map(item => (
    <article className="card memory-card pending-card" key={item.id}>
      <div className="section-heading"><span className="pill">{item.memory_type.replaceAll('_', ' ')}</span><span className="muted text-small">{item.source.replaceAll('_', ' ')}</span></div>
      <h3>{item.change.subject}</h3>
      <span className="eyebrow">{item.change.operation}{item.change.conflicting ? ' · conflicting version' : ''}</span>
      {item.change.current && <div className="review-current"><span className="muted text-small">Current</span><p>{item.change.current}</p></div>}
      <div className="review-proposed"><span className="muted text-small">Proposed</span><p>{item.change.proposed}</p></div>
      {item.change.note && <p className="muted text-small">{item.change.note}</p>}
      <p className="muted text-small">Guild {String(item.guild_id)} · {stamp(item.created_at)}</p>
      <div className="actions">
        <button className="button accent small" disabled={busy} onClick={() => onReview(item.id, 'confirm')}><Check size={14} />Confirm</button>
        <button className="button small" disabled={busy} onClick={() => onReview(item.id, 'reject')}><X size={14} />Reject</button>
      </div>
    </article>
  ))}</div>
}

export function EpisodeCards({ items, onDelete }: { items: Episode[]; onDelete: DeleteAction }) {
  return <div className="memory-grid">{items.map(episode => (
    <article className="card memory-card" key={episode.id}>
      <div className="section-heading">
        <span className="pill">#{episode.channel_name || episode.channel_id}</span>
        <button className="icon-button danger" aria-label={`Delete episode ${episode.id}`} onClick={() => onDelete(`/api/episodes/${episode.id}`, `episode in #${episode.channel_name || episode.channel_id}`)}><Trash2 size={15} /></button>
      </div>
      <p className="card-body">{episode.summary}</p>
      <p className="muted text-small">{stamp(episode.started_at)} → {stamp(episode.ended_at)}</p>
      <div className="card-footer"><span>{episode.message_count} messages</span><span>Expires {stamp(episode.expires_at)}</span></div>
    </article>
  ))}</div>
}
