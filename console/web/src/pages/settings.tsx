import { useEffect, useState, type FormEvent } from 'react'
import { RotateCcw, Save } from 'lucide-react'
import { toast } from 'sonner'
import { ErrorNotice, PageHeading, Toggle } from '@/components/ui'
import { controlDiff, pacingLabels, parseChannelIds, resetInstruction } from '@/lib/console-state'
import { useConsole } from '@/lib/use-console'
import type { RuntimeConfig } from '@/lib/types'

const modelFields = [
  ['main_model', 'Main model', 'Writes replies for the conversation.'],
  ['evaluator_model', 'Evaluator model', 'Decides when and how to participate.'],
  ['consolidation_model', 'Consolidation model', 'Organizes community memories.'],
  ['embedding_model', 'Embedding model', 'Retrieves relevant context.'],
] as const
const pacingFields = [
  ['evaluator_debounce_seconds', 'Normal debounce', 0, 'seconds'],
  ['evaluator_engaged_debounce_seconds', 'Engaged debounce', 0, 'seconds'],
  ['evaluator_max_wait_seconds', 'Maximum wait', 0, 'seconds'],
  ['channel_cooldown_seconds', 'Channel cooldown', 0, 'seconds'],
  ['global_cooldown_seconds', 'Global cooldown', 0, 'seconds'],
  ['channel_rate_limit', 'Channel rate limit', 1, 'replies per 5 minutes'],
  ['global_rate_limit', 'Global rate limit', 1, 'replies per 5 minutes'],
] as const

function NumberField({ label, value, min, max, step = 1, unit, onChange }: {
  label: string; value: number; min: number; max?: number; step?: number | 'any'; unit?: string; onChange: (value: number) => void
}) {
  return (
    <label className="field">
      {label}
      <div className="input-unit">
        <input required type="number" min={min} max={max} step={step} value={Number.isNaN(value) ? '' : value} onChange={event => onChange(event.target.valueAsNumber)} />
        {unit && <span>{unit}</span>}
      </div>
      {max != null && <span className="muted text-small">{min}–{max}</span>}
    </label>
  )
}

export default function Settings() {
  const { status } = useConsole()
  if (!status) return <PageHeading eyebrow="MAKE IT YOURS" title="Settings" description="Waiting for your runtime configuration…" />
  return <SettingsForm initial={status.config} />
}

function SettingsForm({ initial }: { initial: RuntimeConfig }) {
  const { status, saving, update } = useConsole()
  const [baseline, setBaseline] = useState(initial)
  const [draft, setDraft] = useState(initial)
  const [channelText, setChannelText] = useState(initial.autonomous_channel_ids.join(', '))
  const [error, setError] = useState('')
  let channelError = ''
  let selectedIds: string[] = []
  try { selectedIds = parseChannelIds(channelText) } catch (error) { channelError = (error as Error).message }
  const effective = { ...draft, autonomous_channel_ids: selectedIds }
  const patch = controlDiff(baseline, effective)
  const dirty = !!Object.keys(patch).length || !!channelError

  // Refresh clean forms while retaining local edits when a runtime poll arrives.
  useEffect(() => {
    if (!dirty) {
      setBaseline(initial)
      setDraft(initial)
      setChannelText(initial.autonomous_channel_ids.join(', '))
    }
  }, [initial, dirty])

  useEffect(() => {
    if (!dirty) return
    const warn = (event: BeforeUnloadEvent) => event.preventDefault()
    window.addEventListener('beforeunload', warn)
    return () => window.removeEventListener('beforeunload', warn)
  }, [dirty])

  function field<K extends keyof RuntimeConfig>(key: K, value: RuntimeConfig[K]) {
    setDraft(previous => ({ ...previous, [key]: value }))
  }
  function discard() {
    setBaseline(initial); setDraft(initial)
    setChannelText(initial.autonomous_channel_ids.join(', ')); setError('')
  }
  async function save(event: FormEvent) {
    event.preventDefault(); setError('')
    if (channelError) { setError(channelError); return }
    if (Object.values(effective).some(value => typeof value === 'number' && !Number.isFinite(value))) {
      setError('Enter a valid number for every pacing and history field.')
      return
    }
    try {
      const config = await update(patch)
      setBaseline(config); setDraft(config); setChannelText(config.autonomous_channel_ids.join(', '))
      toast.success('Settings saved')
    } catch (error) {
      setError(error instanceof Error ? error.message : 'Unable to save settings')
    }
  }
  const channels = [...new Map(status?.channels.map(channel => [String(channel.channel_id), channel])).values()]

  return (
    <>
      <PageHeading eyebrow="MAKE IT YOURS" title="Settings" description="Shape how KuBot listens, remembers, and joins in." />
      <form onSubmit={save} className="settings-form">
        <fieldset disabled={saving}>
          <section className="card settings-section">
            <div className="section-intro"><span className="section-number">01</span><div><h2>Models</h2><p className="muted">The right model for each kind of thinking.</p></div></div>
            <div className="field-grid">
              {modelFields.map(([key, label, description]) => (
                <label className="field" key={key}>
                  {label}<input required value={draft[key]} onChange={event => field(key, event.target.value)} placeholder="provider/model" spellCheck={false} />
                  <span className="muted text-small">{description}</span>
                </label>
              ))}
            </div>
          </section>

          <section className="card settings-section">
            <div className="section-intro"><span className="section-number">02</span><div><h2>Group-Chat Pacing</h2><p className="muted">Give the conversation enough room to breathe.</p></div></div>
            <div className="field">
              <span>Autonomous channels</span>
              {channels.length > 0 && (
                <div className="channel-picker">{channels.map(channel => (
                  <label className="channel-option" key={String(channel.channel_id)}>
                    <input type="checkbox" checked={selectedIds.includes(String(channel.channel_id))} disabled={!!channelError} onChange={event => setChannelText((event.target.checked ? [...selectedIds, String(channel.channel_id)] : selectedIds.filter(id => id !== String(channel.channel_id))).join(', '))} />
                    <span>#{channel.channel_name || channel.channel_id}<small>{String(channel.channel_id)}</small></span>
                  </label>
                ))}</div>
              )}
              <label className="field">
                Channel IDs
                <input value={channelText} aria-invalid={!!channelError} onChange={event => setChannelText(event.target.value)} placeholder="123456789012345678, 234567890123456789" spellCheck={false} />
                <span className="muted text-small">Enter IDs separated by commas or spaces. Leave empty to select no channels.</span>
              </label>
              {channelError && <p className="error-text" role="alert">{channelError}</p>}
            </div>
            <div className="pacing-field">
              <span className="field-title">Participation level</span>
              <div className="pacing-options" role="group" aria-label="Evaluator talkativeness">
                {pacingLabels.map((label, index) => (
                  <button type="button" key={label} aria-pressed={draft.evaluator_talkativeness === index} className={draft.evaluator_talkativeness === index ? 'selected' : ''} onClick={() => field('evaluator_talkativeness', index)}><strong>{index}</strong><span>{label}</span></button>
                ))}
              </div>
            </div>
            <div className="field-grid pacing-numbers">
              {pacingFields.map(([key, label, min, unit]) => (
                <NumberField key={key} label={label} value={draft[key]} min={min} step={key.endsWith('rate_limit') ? 1 : 'any'} unit={unit} onChange={value => field(key, value)} />
              ))}
            </div>
            <div className="controls-grid">
              <Toggle label="Evaluate Mentions" description="Let the evaluator consider mentions." checked={draft.evaluate_mentions} onChange={value => field('evaluate_mentions', value)} />
              <Toggle label="Reply to Other Bots" description="Include messages from other bots." checked={draft.reply_to_other_bots} onChange={value => field('reply_to_other_bots', value)} />
            </div>
          </section>

          <section className="card settings-section">
            <div className="section-intro"><span className="section-number">03</span><div><h2>Persona &amp; Prompts</h2><p className="muted">A familiar voice, with your own adjustments.</p></div></div>
            <label className="field preset-field">
              Persona preset
              <select value={draft.persona_preset} onChange={event => field('persona_preset', event.target.value as RuntimeConfig['persona_preset'])}>
                <option value="en">English</option><option value="zh-hk">Hong Kong Cantonese</option>
              </select>
            </label>
            {(['persona_instruction', 'evaluator_instruction'] as const).map(key => (
              <div className="prompt-field" key={key}>
                <div className="section-heading">
                  <label className="field-title" htmlFor={key}>{key === 'persona_instruction' ? 'Persona instruction' : 'Evaluator instruction'}</label>
                  <button className="text-button" type="button" onClick={() => setDraft(previous => resetInstruction(previous, key))}><RotateCcw size={13} />{key === 'persona_instruction' ? 'Reset to preset default' : 'Reset to default'}</button>
                </div>
                <textarea id={key} rows={7} value={draft[key]} onChange={event => field(key, event.target.value)} placeholder={key === 'persona_instruction' ? `Using the built-in ${draft.persona_preset === 'en' ? 'English' : 'Hong Kong Cantonese'} persona. Enter an override here.` : 'Using the built-in evaluator policy. Enter an override here.'} />
                <p className="muted text-small">{draft[key] ? 'Custom instruction override.' : 'The backend applies its built-in default. Save to apply a reset.'}</p>
              </div>
            ))}
          </section>

          <section className="card settings-section">
            <div className="section-intro"><span className="section-number">04</span><div><h2>Tools &amp; Context Window</h2><p className="muted">Control what KuBot can use and how far it looks back.</p></div></div>
            <div className="controls-grid">
              <Toggle label="Enable Tools" description="Allow tools for replies and lookups." checked={draft.tools_enabled} onChange={value => field('tools_enabled', value)} />
              <Toggle label="Allow Autonomous Tools" description="Allow tool calls while participating autonomously." checked={draft.tools_allow_autonomous} onChange={value => field('tools_allow_autonomous', value)} />
            </div>
            <div className="field-grid">
              <NumberField label="History message limit" min={10} max={200} value={draft.history_max_messages} onChange={value => field('history_max_messages', value)} />
              <NumberField label="History age limit (minutes)" min={15} max={1440} value={draft.history_max_age_minutes} onChange={value => field('history_max_age_minutes', value)} />
            </div>
          </section>
        </fieldset>
        {error && <ErrorNotice message={error} />}
        <div className="save-bar">
          <div><span className={`status-dot ${dirty ? 'unsaved' : ''}`} /><span>{saving ? 'Saving changes…' : dirty ? 'You have unsaved changes' : 'All settings are saved'}</span></div>
          <div className="actions">
            <button type="button" className="button" onClick={discard} disabled={!dirty || saving}>Discard</button>
            <button className="button accent" disabled={!dirty || saving || !!channelError}><Save size={15} />Save changes</button>
          </div>
        </div>
      </form>
    </>
  )
}
