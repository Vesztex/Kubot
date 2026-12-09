import { useCallback, useEffect, useRef, useState, type ReactNode } from 'react'
import { api, subscribeEvents, type StreamState } from '@/lib/api'
import { mergeEvents } from '@/lib/console-state'
import { ConsoleContext } from '@/lib/use-console'
import type { ConsoleEvent, ControlPatch, RuntimeConfig, Status } from '@/lib/types'

export function ConsoleProvider({ children }: { children: ReactNode }) {
  const [status, setStatus] = useState<Status | null>(null)
  const [error, setError] = useState('')
  const [events, setEvents] = useState<ConsoleEvent[]>([])
  const [stream, setStream] = useState<StreamState>('connecting')
  const [saving, setSaving] = useState(false)
  const inFlight = useRef(false)
  const alive = useRef(false)
  const revision = useRef(0)
  const refresh = useCallback(async () => {
    if (inFlight.current) return
    inFlight.current = true
    const version = revision.current
    try {
      const next = await api<Status>('/api/status')
      if (alive.current && version === revision.current) { setStatus(next); setError('') }
    } catch (error) {
      if (alive.current) setError(error instanceof Error ? error.message : 'Unable to load status')
    } finally { inFlight.current = false }
  }, [])
  useEffect(() => {
    alive.current = true
    void refresh()
    const interval = setInterval(() => { void refresh() }, 10000)
    const unsubscribe = subscribeEvents(event => {
      setEvents(previous => mergeEvents(previous, event))
      if (event.kind === 'control') void refresh()
    }, setStream)
    return () => { alive.current = false; clearInterval(interval); unsubscribe() }
  }, [refresh])
  async function update(patch: ControlPatch) {
    setSaving(true)
    revision.current++
    try {
      const config = await api<RuntimeConfig>('/api/controls', { method: 'PATCH', body: JSON.stringify(patch) })
      revision.current++
      setStatus(previous => previous ? { ...previous, config } : previous)
      return config
    } finally { setSaving(false) }
  }
  return <ConsoleContext value={{ status, error, events, stream, saving, refresh, update }}>{children}</ConsoleContext>
}
