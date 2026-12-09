export type Id = string | number

export interface Governor {
  channel_cooldown_seconds: number
  global_cooldown_seconds: number
  channel_rate_limit: number
  global_rate_limit: number
}

export interface RuntimeConfig extends Governor {
  muted: boolean
  autonomous_enabled: boolean
  autonomous_shadow_mode: boolean
  autonomous_channel_ids: Id[]
  evaluate_mentions: boolean
  reply_to_other_bots: boolean
  persona_preset: 'en' | 'zh-hk'
  persona_instruction: string
  evaluator_instruction: string
  evaluator_talkativeness: number
  evaluator_debounce_seconds: number
  evaluator_engaged_debounce_seconds: number
  evaluator_max_wait_seconds: number
  history_max_messages: number
  history_max_age_minutes: number
  main_model: string
  evaluator_model: string
  consolidation_model: string
  embedding_model: string
  tools_enabled: boolean
  tools_allow_autonomous: boolean
  governor: Governor
}
export type ControlPatch = Partial<Omit<RuntimeConfig, 'governor'>> & { governor?: Partial<Governor> }
export interface Channel { guild_id: Id; channel_id: Id; channel_name: string; messages: number }
export interface Status {
  bot: { ready: boolean; user: string }
  config: RuntimeConfig
  metrics: Partial<Record<'reply_sent' | 'evaluator_reply' | 'evaluator_react' | 'evaluator_silent' | 'message_seen' | 'evaluator_error' | 'llm_calls' | 'provider_error' | 'governor_blocked' | 'dropped_muted' | 'memory_confirmed' | 'memory_rejected' | 'evaluator_clarify_cooldown', number>>
  latency: number | null
  errors_5m: number
  channels: Channel[]
  consolidation: Record<string, unknown>
}
export interface ConsoleEvent {
  id: string
  ts: number
  kind: string
  channel_id?: Id
  channel_name?: string
  action?: string
  reason?: string
  shadow?: boolean
  stage?: string
  model?: string
  latency_ms?: number
  direct?: boolean
  patch?: ControlPatch
}
export type MemoryKind = 'member_profile' | 'relationship' | 'meme' | 'event'
export interface MemoryBase { id: number; guild_id: Id; version: number; updated_at: string | null }
export interface Member extends MemoryBase {
  user_id: Id; display_name: string; traits: string[]; interests: string[]; notes: string; content: string
  relationships: { direction: 'to' | 'from'; other_user_id: Id; other_name: string; content: string }[]
}
export interface Relationship extends MemoryBase { source_user_id: Id; target_user_id: Id; source_name: string; target_name: string; content: string }
export interface Meme extends MemoryBase { term: string; meaning: string; confidence: string; usage_count: number; alts: { id: number; term: string; meaning: string; is_conflicting: boolean }[] }
export interface MemoryEvent extends MemoryBase { title: string; content: string; occurred_at: string | null }
export type MemoryCard = Member | Relationship | Meme | MemoryEvent
export interface PendingMemory {
  id: number; guild_id: Id; memory_type: MemoryKind | 'meme_alt_version'; payload: Record<string, unknown>
  fingerprint: string; legacy_profile_observation: boolean; status: string; created_at: string | null; expires_at: string | null
  correction_of_id: number | null; proposed_by_user_id: Id | null; source: string; source_label: string
  channel_id: Id | null; origin_message_id: Id | null
  change: { label: string; subject: string; proposed: string; operation: string; category: string; current: string; note: string; conflicting: boolean; source: string; source_label: string; available?: { traits: string[]; interests: string[]; notes: string[] } }
}
export interface MemorySnapshot {
  updated_at: string | null
  counts: Record<'members' | 'relationships' | 'memes' | 'events' | 'pending' | 'observed', number>
  members: Member[]; relationships: Relationship[]; memes: Meme[]; events: MemoryEvent[]; pending: PendingMemory[]; observed: PendingMemory[]
}
export interface Episode {
  id: number; guild_id: Id; channel_id: Id; channel_name: string; summary: string; topics_json: string
  message_count: number; started_at: string; ended_at: string; created_at: string; expires_at: string
}
