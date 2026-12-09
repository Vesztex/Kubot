import { useCallback, useEffect, useRef, useState, type KeyboardEvent } from 'react'
import { Plus, RefreshCw, Search, Sparkles } from 'lucide-react'
import { toast } from 'sonner'
import { api } from '@/lib/api'
import { matchesSearch } from '@/lib/console-state'
import { useConsole } from '@/lib/use-console'
import type { Episode, MemoryCard, MemoryKind, MemorySnapshot } from '@/lib/types'
import { ConfirmedCards, EpisodeCards, PendingCards } from '@/components/memory-cards'
import { MemoryEditor } from '@/components/memory-editor'
import { EmptyState, ErrorNotice, Modal, PageHeading } from '@/components/ui'

const tabs = [
  { id: 'members', label: 'Members', kind: 'member_profile' },
  { id: 'relationships', label: 'Relationships', kind: 'relationship' },
  { id: 'memes', label: 'Memes', kind: 'meme' },
  { id: 'events', label: 'Events', kind: 'event' },
  { id: 'pending', label: 'Pending Review' },
  { id: 'episodes', label: '48h Channel Episodes' },
] as const
type Tab = typeof tabs[number]['id']

export default function Memory() {
  const { status, events } = useConsole()
  const [tab, setTab] = useState<Tab>('members')
  const [snapshot, setSnapshot] = useState<MemorySnapshot | null>(null)
  const [episodes, setEpisodes] = useState<Episode[] | null>(null)
  const [error, setError] = useState('')
  const [episodeError, setEpisodeError] = useState('')
  const [search, setSearch] = useState('')
  const [guildId, setGuildId] = useState('')
  const [busy, setBusy] = useState(false)
  const [editor, setEditor] = useState<{ kind: MemoryKind; item?: MemoryCard } | null>(null)
  const [deleting, setDeleting] = useState<{ path: string; title: string } | null>(null)
  const memoryVersion = useRef(0)
  const episodeVersion = useRef(0)

  const refresh = useCallback(async () => {
    const version = ++memoryVersion.current
    try {
      const result = await api<MemorySnapshot>('/api/memory')
      if (version === memoryVersion.current) { setSnapshot(result); setError('') }
    } catch (error) {
      if (version === memoryVersion.current) setError(error instanceof Error ? error.message : 'Unable to load memory')
    }
  }, [])

  const refreshEpisodes = useCallback(async () => {
    const version = ++episodeVersion.current
    try {
      const result = await api<Episode[]>('/api/episodes')
      if (version === episodeVersion.current) { setEpisodes(result); setEpisodeError('') }
    } catch (error) {
      if (version === episodeVersion.current) setEpisodeError(error instanceof Error ? error.message : 'Unable to load episodes')
    }
  }, [])

  useEffect(() => { void refresh(); return () => { memoryVersion.current++ } }, [refresh])
  useEffect(() => { if (tab === 'episodes') void refreshEpisodes() }, [tab, refreshEpisodes])
  const latestMemoryEvent = events.find(event => event.kind === 'memory' || event.kind === 'consolidation')?.id
  const latestEpisodeEvent = events.find(event => event.kind === 'episodes')?.id
  useEffect(() => { if (latestMemoryEvent) void refresh() }, [latestMemoryEvent, refresh])
  useEffect(() => { if (latestEpisodeEvent && tab === 'episodes') void refreshEpisodes() }, [latestEpisodeEvent, tab, refreshEpisodes])

  async function run(path: string, body?: object) {
    setBusy(true)
    try {
      await api(path, { method: 'POST', ...(body ? { body: JSON.stringify(body) } : {}) })
      toast.success(path.includes('/run') ? 'Episode summarization complete' : path.endsWith('/consolidate') ? 'Consolidation complete' : 'Review updated')
      await refresh()
      if (tab === 'episodes') await refreshEpisodes()
    } catch (error) {
      toast.error(error instanceof Error ? error.message : 'Request failed')
    } finally { setBusy(false) }
  }

  function runForGuild(path: string) {
    const value = guildId.trim()
    if (value && (!/^\d+$/.test(value) || BigInt(value) <= 0n)) {
      toast.error('Guild ID must be a positive number.')
      return
    }
    void run(path, value ? { guild_id: value } : {})
  }

  async function deleteCard() {
    if (!deleting) return
    setBusy(true)
    try {
      await api(deleting.path, { method: 'DELETE' })
      setDeleting(null); toast.success('Deleted')
      await refresh()
      if (tab === 'episodes') await refreshEpisodes()
    } catch (error) {
      toast.error(error instanceof Error ? error.message : 'Unable to delete')
    } finally { setBusy(false) }
  }

  function changeTab(event: KeyboardEvent<HTMLButtonElement>) {
    if (!['ArrowLeft', 'ArrowRight', 'Home', 'End'].includes(event.key)) return
    event.preventDefault()
    const index = tabs.findIndex(item => item.id === tab)
    const next = event.key === 'Home' ? 0 : event.key === 'End' ? tabs.length - 1 : (index + (event.key === 'ArrowRight' ? 1 : -1) + tabs.length) % tabs.length
    setTab(tabs[next].id)
    document.getElementById(`tab-${tabs[next].id}`)?.focus()
  }

  const selected = tabs.find(item => item.id === tab)!
  const kind = 'kind' in selected ? selected.kind : 'member_profile'
  const cards: MemoryCard[] = snapshot && tab !== 'episodes' && tab !== 'pending' ? snapshot[tab].filter(item => matchesSearch(item, search)) : []
  const pending = snapshot?.pending.filter(item => matchesSearch(item, search)) || []
  const filteredEpisodes = episodes?.filter(item => matchesSearch(item, search)) || []
  const guilds = [...new Set([
    ...(status?.channels.map(channel => String(channel.guild_id)) || []),
    ...Object.keys(status?.consolidation || {}),
    ...(snapshot ? [...snapshot.members, ...snapshot.relationships, ...snapshot.memes, ...snapshot.events, ...snapshot.pending].map(item => String(item.guild_id)) : []),
  ])]
  const requestDelete = (path: string, title: string) => setDeleting({ path, title })

  return (
    <>
      <PageHeading eyebrow="SHARED CONTEXT" title="Good company remembers." description="The people, connections, and small things that make a community.">
        <button className="button accent" onClick={() => setEditor({ kind })}><Plus size={16} />Add Card</button>
      </PageHeading>
      <div className="memory-toolbar">
        <label className="search-box"><Search size={17} /><input aria-label="Search memory" placeholder="Search memories…" value={search} onChange={event => setSearch(event.target.value)} /></label>
        <label className="guild-input">
          <span>Guild</span>
          <input aria-label="Guild ID for consolidation and episodes" list="guild-ids" value={guildId} onChange={event => setGuildId(event.target.value)} placeholder="Auto (single guild)" inputMode="numeric" />
          <datalist id="guild-ids">{guilds.map(id => <option key={id} value={id} />)}</datalist>
        </label>
        <button className="button" disabled={busy} onClick={() => runForGuild('/api/memory/consolidate')}><Sparkles size={15} />{busy ? 'Working…' : 'Run Consolidation Now'}</button>
      </div>
      <div className="memory-tabs" role="tablist" aria-label="Memory categories">
        {tabs.map(item => (
          <button role="tab" type="button" key={item.id} id={`tab-${item.id}`} aria-controls={`panel-${item.id}`} aria-selected={tab === item.id} className={tab === item.id ? 'active' : ''} onClick={() => setTab(item.id)} onKeyDown={changeTab} tabIndex={tab === item.id ? 0 : -1}>
            {item.label}{item.id === 'pending' && <span className="count-badge">{snapshot?.counts.pending ?? 0}</span>}
          </button>
        ))}
      </div>
      <section role="tabpanel" id={`panel-${tab}`} aria-labelledby={`tab-${tab}`}>
        {tab !== 'episodes' && error && <ErrorNotice message={error} onRetry={() => void refresh()} />}
        {tab === 'episodes' ? (
          <>
            <div className="section-heading episodes-heading">
              <div><h2>48 hours of conversation</h2><p className="muted">Short-lived summaries, with their original channel context.</p></div>
              <div className="actions">
                <button className="button small" disabled={busy} onClick={() => void refreshEpisodes()}><RefreshCw size={14} />Refresh</button>
                <button className="button small" disabled={busy} onClick={() => runForGuild('/api/episodes/run')}><Sparkles size={14} />Summarize Now</button>
              </div>
            </div>
            {episodeError && <ErrorNotice message={episodeError} onRetry={() => void refreshEpisodes()} />}
            {!episodes ? !episodeError && <EmptyState title="Loading episodes…" /> : filteredEpisodes.length === 0 ? (
              <EmptyState title={search ? 'No matching episodes' : 'No episodes yet'}>Summarize recent conversation to create a channel episode.</EmptyState>
            ) : <EpisodeCards items={filteredEpisodes} onDelete={requestDelete} />}
          </>
        ) : !snapshot ? !error && <EmptyState title="Loading memories…" /> : tab === 'pending' ? (
          pending.length === 0 ? <EmptyState title="All caught up">There are no matching memories awaiting review.</EmptyState> : (
            <PendingCards items={pending} busy={busy} onReview={(id, action) => void run(`/api/memory/pending/${id}/${action}`)} />
          )
        ) : cards.length === 0 ? (
          <EmptyState title={search ? 'No matching memories' : `No ${selected.label.toLowerCase()} yet`}>
            {search ? 'Try another search or switch categories.' : 'Add a card or run consolidation to build your shared context.'}
          </EmptyState>
        ) : <ConfirmedCards cards={cards} kind={kind} onEdit={item => setEditor({ kind, item })} onDelete={requestDelete} />}
      </section>
      {editor && (
        <MemoryEditor {...editor} guildId={guildId || (guilds.length === 1 ? guilds[0] : '')} onClose={() => setEditor(null)} onSaved={async () => { toast.success('Memory saved'); await refresh() }} />
      )}
      {deleting && (
        <Modal open onOpenChange={open => { if (!open && !busy) setDeleting(null) }} title="Delete this memory?" description={`This permanently deletes ${deleting.title}.`}>
          <p className="muted">{deleting.path.startsWith('/api/episodes/') ? 'The channel summary will be removed.' : 'Confirmed memory deletion removes all versions of this identity. Member profiles are also removed across guilds.'}</p>
          <div className="dialog-actions">
            <button className="button" disabled={busy} onClick={() => setDeleting(null)}>Cancel</button>
            <button className="button destructive" disabled={busy} onClick={() => void deleteCard()}>{busy ? 'Deleting…' : 'Delete permanently'}</button>
          </div>
        </Modal>
      )}
    </>
  )
}
