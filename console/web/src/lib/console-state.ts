import type { ConsoleEvent, ControlPatch, MemoryCard, MemoryKind, RuntimeConfig } from './types.ts'

export const pacingLabels = ['Very quiet', 'Reserved', 'Balanced', 'Talkative', 'Very active']
export function parseChannelIds(value: string): string[] {
  const parts = value.split(/[\s,]+/).filter(Boolean)
  if (parts.some(id => !/^\d+$/.test(id) || BigInt(id) <= 0n)) throw new Error('Channel IDs must be positive numbers separated by commas or spaces.')
  return [...new Set(parts.map(id => BigInt(id).toString()))].sort()
}

export function controlDiff(original: RuntimeConfig, draft: RuntimeConfig): ControlPatch {
  const patch: Record<string, unknown> = {}
  for (const key of Object.keys(original) as (keyof RuntimeConfig)[]) {
    if (key === 'governor') continue
    const before = original[key], after = draft[key]
    if (key === 'autonomous_channel_ids') {
      const normalize = (ids: RuntimeConfig['autonomous_channel_ids']) => ids.map(String).sort()
      if (JSON.stringify(normalize(original[key])) !== JSON.stringify(normalize(draft[key]))) patch[key] = draft[key]
    } else if (before !== after) patch[key] = after
  }
  return patch as ControlPatch
}

export function resetInstruction(config: RuntimeConfig, field: 'persona_instruction' | 'evaluator_instruction'): RuntimeConfig {
  return { ...config, [field]: '' }
}

export function mergeEvents(events: ConsoleEvent[], event: ConsoleEvent): ConsoleEvent[] {
  return [event, ...events.filter(item => item.id !== event.id)].sort((a, b) => b.ts - a.ts).slice(0, 150)
}
export function eventBadge(event: ConsoleEvent): string {
  if (event.kind === 'evaluator_decision') return event.action === 'ask_clarify' ? 'reply' : event.action || 'silent'
  if (event.kind.includes('error')) return 'error'
  return event.kind
}
export function latencyLabel(seconds: number | null | undefined): string {
  return seconds == null || !Number.isFinite(seconds) ? 'Unavailable' : `${Math.round(seconds * 1000)} ms`
}

export const memoryKinds: Record<MemoryKind, string> = { member_profile: 'Member', relationship: 'Relationship', meme: 'Meme', event: 'Event' }
export function memoryTitle(item: MemoryCard): string {
  if ('display_name' in item) return item.display_name
  if ('source_name' in item) return `${item.source_name} → ${item.target_name}`
  if ('term' in item) return item.term
  return item.title
}
export function memoryText(item: MemoryCard): string {
  return 'meaning' in item ? item.meaning : 'notes' in item ? [...item.traits, ...item.interests, item.notes].filter(Boolean).join(' · ') || item.content : item.content
}
export function matchesSearch(value: unknown, search: string): boolean {
  return JSON.stringify(value).toLowerCase().includes(search.trim().toLowerCase())
}
export function memoryDraft(item?: MemoryCard): Record<string, string> {
  if (!item) return {}
  const result: Record<string, string> = {}
  for (const [key, value] of Object.entries(item)) {
    if (typeof value === 'string' || typeof value === 'number') result[key] = String(value)
  }
  if ('traits' in item) { result.traits = item.traits.join(', '); result.interests = item.interests.join(', ') }
  return result
}
export function memoryPayload(kind: MemoryKind, draft: Record<string, string>, editing = false): Record<string, string | string[]> {
  const fields = kind === 'member_profile' ? ['display_name', 'traits', 'interests', 'notes'] : kind === 'meme' ? ['meaning'] : kind === 'event' ? ['content', 'occurred_at'] : ['content']
  if (!editing) fields.push('guild_id', ...(kind === 'member_profile' ? ['user_id'] : kind === 'relationship' ? ['source_user_id', 'target_user_id'] : kind === 'meme' ? ['term'] : ['title']))
  const payload: Record<string, string | string[]> = { kind }
  for (const key of fields) {
    const value = draft[key]?.trim() || ''
    if (key.endsWith('_id')) {
      if (!value && key === 'guild_id') continue // Backend infers a single allowed guild.
      if (!/^\d+$/.test(value) || BigInt(value) <= 0n) throw new Error(`${key.replaceAll('_', ' ')} must be a positive ID.`)
    }
    if (key === 'occurred_at' && !value) continue
    payload[key] = key === 'traits' || key === 'interests' ? [...new Set(value.split(/[,，]/).map(part => part.trim()).filter(Boolean))] : value
  }
  return payload
}
