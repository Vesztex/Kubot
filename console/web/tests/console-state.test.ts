import { test } from 'node:test'
import assert from 'node:assert/strict'
import { controlDiff, eventBadge, latencyLabel, matchesSearch, memoryDraft, memoryPayload, memoryText, memoryTitle, mergeEvents, pacingLabels, parseChannelIds, resetInstruction } from '../src/lib/console-state.ts'
import type { ConsoleEvent, Member, RuntimeConfig } from '../src/lib/types.ts'

function config(): RuntimeConfig {
  const governor = { channel_cooldown_seconds: 30, global_cooldown_seconds: 5, channel_rate_limit: 4, global_rate_limit: 20 }
  return { ...governor, governor, muted: false, autonomous_enabled: false, autonomous_shadow_mode: true, autonomous_channel_ids: ['1234567890123456789'], evaluate_mentions: true, reply_to_other_bots: false, persona_preset: 'en', persona_instruction: '', evaluator_instruction: '', evaluator_talkativeness: 2, evaluator_debounce_seconds: 5, evaluator_engaged_debounce_seconds: 2, evaluator_max_wait_seconds: 15, history_max_messages: 50, history_max_age_minutes: 120, main_model: 'deepseek/deepseek-v4.1-flash', evaluator_model: 'deepseek/deepseek-v4.1-flash', consolidation_model: 'deepseek/deepseek-v4.1-flash', embedding_model: 'openai/text-embedding-3-small', tools_enabled: false, tools_allow_autonomous: true }
}
const member: Member = { id: 7, guild_id: '1234567890123456789', user_id: '2345678901234567890', display_name: 'Sam', traits: ['curious'], interests: ['chess'], notes: 'Likes strategy games.', content: '{"traits":["curious"]}', relationships: [], version: 2, updated_at: '2026-12-09T00:00:00Z' }

test('control diff sends only changed supported fields and ignores duplicated governor snapshot', () => {
  const original = config()
  assert.deepEqual(controlDiff(original, { ...original, governor: { ...original.governor } }), {})
  assert.deepEqual(controlDiff(original, { ...original, muted: true, channel_rate_limit: 6, evaluator_debounce_seconds: 1.5 }), { muted: true, channel_rate_limit: 6, evaluator_debounce_seconds: 1.5 })
})

test('channel set comparisons ignore ordering and JSON number/string differences', () => {
  const original = { ...config(), autonomous_channel_ids: [2, 1] }
  assert.deepEqual(controlDiff(original, { ...original, autonomous_channel_ids: ['1', '2'] }), {})
  assert.deepEqual(controlDiff(original, { ...original, autonomous_channel_ids: [] }), { autonomous_channel_ids: [] })
})

test('pacing input preserves snowflakes, removes duplicates, and validates every token', () => {
  assert.deepEqual(parseChannelIds('1234567890123456789, 42\n42 00042'), ['1234567890123456789', '42'])
  assert.deepEqual(parseChannelIds(''), [])
  for (const value of ['12, nope', '0', '-1', '1.5', '1e3']) assert.throws(() => parseChannelIds(value), /positive numbers/)
  assert.equal(pacingLabels.length, 5)
  assert.equal(pacingLabels[2], 'Balanced')
})

test('persona and evaluator reset clear overrides while preserving the preset and other settings', () => {
  const draft = { ...config(), persona_preset: 'zh-hk' as const, persona_instruction: 'custom persona', evaluator_instruction: 'custom evaluator' }
  const persona = resetInstruction(draft, 'persona_instruction')
  assert.equal(persona.persona_instruction, '')
  assert.equal(persona.persona_preset, 'zh-hk')
  assert.equal(persona.evaluator_instruction, 'custom evaluator')
  assert.equal(draft.persona_instruction, 'custom persona')
  assert.deepEqual(controlDiff(draft, persona), { persona_instruction: '' })
  assert.equal(resetInstruction(draft, 'evaluator_instruction').evaluator_instruction, '')
})

test('replayed events are deduplicated, sorted newest first, and bounded', () => {
  const events: ConsoleEvent[] = Array.from({ length: 160 }, (_, index) => ({ id: String(index), ts: index, kind: 'control' }))
  const result = mergeEvents(events, { id: '159', ts: 159, kind: 'control' })
  assert.equal(result.length, 150)
  assert.equal(result[0].id, '159')
  assert.equal(result.filter(event => event.id === '159').length, 1)
  assert.equal(result.at(-1)?.id, '10')
})

test('feed maps actual evaluator events and converts gateway seconds to milliseconds', () => {
  const event = { id: 'x', ts: 0, kind: 'evaluator_decision', action: 'ask_clarify' }
  assert.equal(eventBadge(event), 'reply')
  assert.equal(eventBadge({ ...event, action: 'react' }), 'react')
  assert.equal(eventBadge({ ...event, kind: 'evaluator_error' }), 'error')
  assert.equal(latencyLabel(0.123), '123 ms')
  assert.equal(latencyLabel(0), '0 ms')
  assert.equal(latencyLabel(null), 'Unavailable')
  assert.equal(latencyLabel(Infinity), 'Unavailable')
})

test('member form round-trips traits, interests, notes, and exact user IDs', () => {
  const draft = memoryDraft(member)
  assert.equal(draft.user_id, member.user_id)
  assert.equal(draft.traits, 'curious')
  assert.deepEqual(memoryPayload('member_profile', { ...draft, traits: 'curious, kind, curious' }), { kind: 'member_profile', display_name: 'Sam', traits: ['curious', 'kind'], interests: ['chess'], notes: 'Likes strategy games.', guild_id: member.guild_id, user_id: member.user_id })
})

test('member updates omit immutable identity and can explicitly clear profile fields', () => {
  assert.deepEqual(memoryPayload('member_profile', { ...memoryDraft(member), traits: '', notes: '' }, true), { kind: 'member_profile', display_name: 'Sam', traits: [], interests: ['chess'], notes: '' })
})

test('each memory type uses the backend field names and supports single-guild inference', () => {
  assert.deepEqual(memoryPayload('relationship', { source_user_id: '12', target_user_id: '34', content: 'friends', unrelated: 'ignored' }), { kind: 'relationship', content: 'friends', source_user_id: '12', target_user_id: '34' })
  assert.deepEqual(memoryPayload('meme', { guild_id: '42', term: 'gg', meaning: 'good game' }), { kind: 'meme', meaning: 'good game', guild_id: '42', term: 'gg' })
  assert.deepEqual(memoryPayload('event', { title: 'Game night', content: 'Played chess', occurred_at: '' }), { kind: 'event', content: 'Played chess', title: 'Game night' })
  assert.deepEqual(memoryPayload('event', { title: 'Cannot rename', content: 'Updated', occurred_at: '2026-12-09T00:00:00Z' }, true), { kind: 'event', content: 'Updated', occurred_at: '2026-12-09T00:00:00Z' })
  assert.deepEqual(memoryPayload('meme', { term: 'Cannot rename', meaning: 'Updated' }, true), { kind: 'meme', meaning: 'Updated' })
})

test('invalid IDs are caught before submitting memory', () => {
  assert.throws(() => memoryPayload('member_profile', { user_id: '1.2' }), /positive ID/)
  assert.throws(() => memoryPayload('meme', { guild_id: 'nope' }), /positive ID/)
})

test('memory titles, readable profile text, and search cover content and relationships', () => {
  assert.equal(memoryTitle(member), 'Sam')
  assert.match(memoryText(member), /curious.*chess.*strategy/)
  assert.equal(matchesSearch(member, ' STRATEGY '), true)
  assert.equal(matchesSearch(member, 'no match'), false)
  assert.equal(matchesSearch({ relationships: [{ other_name: 'Taylor' }] }, 'taylor'), true)
})
