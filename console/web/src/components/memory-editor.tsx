import { useState, type FormEvent } from 'react'
import { api } from '@/lib/api'
import { memoryDraft, memoryKinds, memoryPayload } from '@/lib/console-state'
import type { MemoryCard, MemoryKind } from '@/lib/types'
import { ErrorNotice, Modal } from './ui'

const fields: Record<MemoryKind, { key: string; label: string; multiline?: boolean; identity?: boolean; optional?: boolean }[]> = {
  member_profile: [{ key: 'user_id', label: 'User ID', identity: true }, { key: 'display_name', label: 'Display name', optional: true }, { key: 'traits', label: 'Traits (comma separated)', optional: true }, { key: 'interests', label: 'Interests (comma separated)', optional: true }, { key: 'notes', label: 'Notes', multiline: true, optional: true }],
  relationship: [{ key: 'source_user_id', label: 'Source user ID', identity: true }, { key: 'target_user_id', label: 'Target user ID', identity: true }, { key: 'content', label: 'Relationship', multiline: true }],
  meme: [{ key: 'term', label: 'Term', identity: true }, { key: 'meaning', label: 'Meaning', multiline: true }],
  event: [{ key: 'title', label: 'Title', identity: true }, { key: 'content', label: 'What happened', multiline: true }, { key: 'occurred_at', label: 'Occurred at (ISO date and time)', optional: true }],
}

export function MemoryEditor({ kind: initialKind, item, guildId, onClose, onSaved }: { kind: MemoryKind; item?: MemoryCard; guildId: string; onClose: () => void; onSaved: () => Promise<void> }) {
  const [kind, setKind] = useState(initialKind)
  const [draft, setDraft] = useState<Record<string, string>>(() => item ? memoryDraft(item) : { guild_id: guildId })
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  async function submit(event: FormEvent) {
    event.preventDefault(); setBusy(true); setError('')
    try {
      const payload = memoryPayload(kind, draft, !!item)
      await api(item ? `/api/memory/${kind}/${item.id}` : '/api/memory', { method: item ? 'PATCH' : 'POST', body: JSON.stringify(payload) })
      await onSaved(); onClose()
    } catch (error) { setError(error instanceof Error ? error.message : 'Unable to save memory') }
    finally { setBusy(false) }
  }
  return <Modal open onOpenChange={open => { if (!open && !busy) onClose() }} title={item ? `Edit ${memoryKinds[kind].toLowerCase()}` : 'Add a memory card'} description={item ? 'Save a new version. Identity fields stay fixed.' : 'Add something worth remembering.'}><form onSubmit={submit}><fieldset disabled={busy}><label className="field">Card type<select value={kind} disabled={!!item} onChange={event => { setKind(event.target.value as MemoryKind); setDraft({ guild_id: draft.guild_id || '' }) }}>{Object.entries(memoryKinds).map(([value, label]) => <option key={value} value={value}>{label}</option>)}</select></label><label className="field">Guild ID<input value={draft.guild_id || ''} readOnly={!!item} onChange={event => setDraft(previous => ({ ...previous, guild_id: event.target.value }))} placeholder="Optional when only one guild is allowed" inputMode="numeric" /></label>{fields[kind].map(({ key, label, multiline, identity, optional }) => <label className="field" key={key}>{label}{multiline ? <textarea rows={4} required={!optional} value={draft[key] || ''} onChange={event => setDraft(previous => ({ ...previous, [key]: event.target.value }))} /> : <input required={!optional} readOnly={!!item && identity} value={draft[key] || ''} onChange={event => setDraft(previous => ({ ...previous, [key]: event.target.value }))} placeholder={key === 'occurred_at' ? '2026-12-09T14:00:00+00:00' : undefined} />}</label>)}</fieldset>{error && <ErrorNotice message={error} />}<div className="dialog-actions"><button type="button" className="button" onClick={onClose} disabled={busy}>Cancel</button><button className="button accent" disabled={busy}>{busy ? 'Saving…' : 'Save card'}</button></div></form></Modal>
}
