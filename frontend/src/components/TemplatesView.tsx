import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { Check, Eye, EyeOff, RotateCcw, Save, Sparkles, X } from 'lucide-react'
import { fetchTemplates, improveTemplates, saveTemplates } from '../api'
import { renderTemplate } from '../lib/brief'
import type { EmailTemplates } from '../types'

/** Every {placeholder} `campaign_copy.values_for` can fill for a contact. */
const PLACEHOLDERS = [
  'first_name',
  'name',
  'institution',
  'department',
  'country',
  'topic',
  'personalization_line',
  'journal',
  'top_paper',
  'last_paper',
  'paper_count',
  'citation_count',
  'primary_venue',
  'position',
  'orcid',
  'email',
  'invite',
  'scope',
  'url',
  'sender_name',
  'sender_title',
  'sender_email',
  'signature',
] as const

const FIELD_LABELS: [keyof EmailTemplates, string, string][] = [
  ['subject_template', 'Invitation subject', 'Shown in the inbox. Keep it under ~120 characters.'],
  ['body_template', 'Invitation body', 'The first message. Always keep an opt-out line.'],
  ['followup_subject', 'Follow-up subject', 'Defaults to Re: {subject} so it threads.'],
  ['followup_body', 'Follow-up body', 'Sent on day 3, 7 and 14 when follow-ups are on.'],
]

const INSTRUCTION_PRESETS = [
  'Make it shorter and warmer',
  'More formal and academic',
  'Personalise the opening line using {top_paper}',
  'Lead with the journal scope, not the invitation',
]

/** Sample values so the preview shows a real message, not raw {tags}. */
const SAMPLE: Record<string, string> = {
  first_name: 'Amara',
  name: 'Amara Okafor',
  institution: 'University of Lagos',
  department: 'Physics',
  country: 'Nigeria',
  topic: 'perovskite solar cell stability',
  personalization_line: 'Our bibliographic records list “Degradation pathways in mixed-halide perovskites” among your recent publications. Your listed research area is perovskite solar cell stability.',
  journal: 'Journal of Materials Research',
  top_paper: 'Degradation pathways in mixed-halide perovskites',
  last_paper: 'Humidity-tolerant packaging for tandem cells',
  paper_count: '12',
  citation_count: '480',
  primary_venue: 'Journal of Materials Research',
  position: 'Associate Professor',
  orcid: '0000-0002-1825-0097',
  email: 'a.okafor@example.edu',
  invite: 'article',
  scope: 'The journal’s scope includes energy materials and photovoltaics.',
  url: 'Submission information: https://example.org/submit',
  sender_name: 'Dr Jane Reyes',
  sender_title: 'Editorial Office',
  sender_email: 'editor@example.org',
  signature: 'Dr Jane Reyes\nEditorial Office\nJournal of Materials Research\neditor@example.org',
}

const EMPTY: EmailTemplates = {
  subject_template: '',
  body_template: '',
  followup_subject: '',
  followup_body: '',
}

export function TemplatesView({ onOpenSettings }: { onOpenSettings: () => void }) {
  const [saved, setSaved] = useState<EmailTemplates | null>(null)
  const [draft, setDraft] = useState<EmailTemplates>(EMPTY)
  const [suggestion, setSuggestion] = useState<(EmailTemplates & { warnings?: string }) | null>(null)
  const [instruction, setInstruction] = useState('')
  const [loading, setLoading] = useState(true)
  const [improving, setImproving] = useState(false)
  const [saving, setSaving] = useState(false)
  const [flash, setFlash] = useState<string | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [showPreview, setShowPreview] = useState(true)
  const [activeField, setActiveField] = useState<keyof EmailTemplates>('body_template')
  const refs = useRef<Partial<Record<keyof EmailTemplates, HTMLInputElement | HTMLTextAreaElement>>>({})

  useEffect(() => {
    let cancelled = false
    fetchTemplates()
      .then((data) => {
        if (cancelled) return
        setSaved(data)
        setDraft(data)
      })
      .catch((err) => !cancelled && setError((err as Error).message))
      .finally(() => !cancelled && setLoading(false))
    return () => {
      cancelled = true
    }
  }, [])

  const dirty = saved !== null && JSON.stringify(draft) !== JSON.stringify(saved)

  const update = (key: keyof EmailTemplates, value: string) => {
    setDraft((current) => ({ ...current, [key]: value }))
    setActiveField(key)
  }

  /** Insert {tag} where the caret is in the field being edited. */
  const insertPlaceholder = (tag: string) => {
    const field = activeField
    const element = refs.current[field]
    const token = `{${tag}}`
    const value = draft[field]
    if (!element) {
      update(field, `${value}${token}`)
      return
    }
    const start = element.selectionStart ?? value.length
    const end = element.selectionEnd ?? start
    update(field, `${value.slice(0, start)}${token}${value.slice(end)}`)
    requestAnimationFrame(() => {
      element.focus()
      const caret = start + token.length
      element.setSelectionRange(caret, caret)
    })
  }

  const save = useCallback(async () => {
    setSaving(true)
    setError(null)
    try {
      const data = await saveTemplates(draft)
      setSaved(data)
      setDraft(data)
      setFlash('Saved. New campaigns start from these templates.')
    } catch (err) {
      setError((err as Error).message)
    } finally {
      setSaving(false)
    }
  }, [draft])

  const runImprove = async (preset?: string) => {
    const text = (preset ?? instruction).trim()
    if (!text) {
      setError('Describe what the AI should change, or pick a suggestion above.')
      return
    }
    setImproving(true)
    setError(null)
    setFlash(null)
    try {
      const result = await improveTemplates({ ...draft, instruction: text })
      setSuggestion(result)
      setInstruction(text)
    } catch (err) {
      setError((err as Error).message)
    } finally {
      setImproving(false)
    }
  }

  const applySuggestion = () => {
    if (!suggestion) return
    setDraft(suggestion)
    setSuggestion(null)
    setFlash('Applied the AI version — review it, then save.')
  }

  const reset = () => {
    if (!saved) return
    setDraft(saved)
    setSuggestion(null)
    setError(null)
    setFlash('Reverted to the last saved version.')
  }

  const preview = useMemo(() => {
    const subject = renderTemplate(draft.subject_template, SAMPLE)
    const fields = { ...SAMPLE, subject }
    return {
      subject,
      body: renderTemplate(draft.body_template, fields),
      followupSubject: renderTemplate(draft.followup_subject, fields),
      followupBody: renderTemplate(draft.followup_body, fields),
    }
  }, [draft])

  if (loading) {
    return (
      <main className="w-full px-4 py-7 sm:px-6 lg:px-8">
        <p className="text-[13px] text-muted">Loading templates…</p>
      </main>
    )
  }

  return (
    <main className="w-full px-4 py-7 sm:px-6 lg:px-8">
      <div className="mb-1 flex flex-wrap items-start justify-between gap-3">
        <div>
          <h1 className="serif text-[22px] font-normal leading-snug tracking-[-0.01em] text-ink">
            Email templates
          </h1>
          <p className="mt-1 max-w-2xl text-[13px] leading-relaxed text-muted">
            The invitation and follow-up copy — and, when the AI writer is on, the{' '}
            <strong className="font-medium text-ink">system prompt it drafts from</strong>:
            campaigns send these four fields to the model with each researcher&apos;s details,
            so editing here changes the emails the AI writes. Every new campaign starts from
            these; a campaign created earlier keeps its own copy. Placeholders such as{' '}
            <code className="font-mono text-[12px] text-accent">{'{first_name}'}</code> are
            filled per researcher from evidenced fields only.
          </p>
        </div>
        <div className="flex items-center gap-2">
          <button
            type="button"
            onClick={reset}
            disabled={!dirty}
            className="btn-ghost"
            title="Discard unsaved edits"
          >
            <RotateCcw className="size-3.5" /> Revert
          </button>
          <button
            type="button"
            onClick={save}
            disabled={!dirty || saving}
            className="btn"
            title={dirty ? 'Save as the new default' : 'No unsaved changes'}
          >
            {saving ? (
              'Saving…'
            ) : dirty ? (
              <>
                <Save className="size-4" /> Save templates
              </>
            ) : (
              <>
                <Check className="size-4" /> Saved
              </>
            )}
          </button>
        </div>
      </div>

      {error ? (
        <div className="mt-4 flex items-start gap-2 rounded-md border border-bad/40 bg-bad-soft px-3 py-2 text-[12.5px] leading-relaxed text-ink">
          <span className="min-w-0 flex-1">{error}</span>
          {error.includes('AI writer') ? (
            <button type="button" onClick={onOpenSettings} className="shrink-0 font-medium text-accent underline">
              Open Settings
            </button>
          ) : null}
          <button
            type="button"
            onClick={() => setError(null)}
            aria-label="Dismiss"
            className="shrink-0 text-faint transition hover:text-ink"
          >
            <X className="size-3.5" />
          </button>
        </div>
      ) : null}
      {flash ? (
        <div className="mt-4 flex items-start gap-2 rounded-md border border-good/40 bg-good-soft px-3 py-2 text-[12.5px] leading-relaxed text-ink">
          <Check className="mt-0.5 size-3.5 shrink-0 text-good" />
          <span className="min-w-0 flex-1">{flash}</span>
          <button
            type="button"
            onClick={() => setFlash(null)}
            aria-label="Dismiss"
            className="shrink-0 text-faint transition hover:text-ink"
          >
            <X className="size-3.5" />
          </button>
        </div>
      ) : null}

      {/* ---------------------------------------------------------- AI panel */}
      <section className="card mt-5 p-4">
        <div className="flex items-center gap-2 text-[13px] font-semibold text-ink">
          <Sparkles className="size-4 text-accent" />
          Write it with AI
        </div>
        <p className="mt-1 text-[12.5px] leading-relaxed text-muted">
          Describe the email you want in your own words — who you are, what you are inviting them
          to, the tone. Your current templates and the configured writer go to the model, and it
          returns all four fields for you to review before anything is saved. The templates it
          returns are what campaign drafts will then follow, personalised per researcher.
        </p>

        <textarea
          value={instruction}
          onChange={(event) => setInstruction(event.target.value)}
          rows={3}
          placeholder="Example: I’m the editor of a new open-access journal on energy materials. Write a short, warm invitation to researchers who publish on perovskite stability — mention their most cited paper, never promise acceptance, and keep the opt-out line."
          aria-label="What should the AI write?"
          className="field mt-3 h-auto w-full resize-y py-2 text-[13px] leading-relaxed"
        />

        <div className="mt-2 flex flex-wrap gap-1.5">
          {INSTRUCTION_PRESETS.map((preset) => (
            <button
              key={preset}
              type="button"
              onClick={() => setInstruction(preset)}
              className={`rounded-sm border px-2 py-1 text-[11.5px] transition ${
                instruction === preset
                  ? 'border-accent bg-accent-soft text-accent'
                  : 'border-line bg-paper text-muted hover:border-accent hover:text-accent'
              }`}
            >
              {preset}
            </button>
          ))}
        </div>

        <div className="mt-3 flex items-center gap-3">
          <button
            type="button"
            onClick={() => runImprove()}
            disabled={improving || !instruction.trim()}
            className="btn"
          >
            <Sparkles className={`size-4 ${improving ? 'animate-pulse' : ''}`} />
            {improving ? 'Writing…' : 'Generate templates'}
          </button>
          <span className="text-[11.5px] text-faint">
            {improving
              ? 'Asking the model for all four fields — this can take a few seconds.'
              : 'Nothing is saved until you apply and save the result.'}
          </span>
        </div>

        {suggestion ? (
          <div className="mt-4 rounded-md border border-accent/50 bg-accent-soft/40 p-3">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <span className="text-[12.5px] font-semibold text-accent">
                AI suggestion — not saved yet
              </span>
              <div className="flex items-center gap-2">
                <button
                  type="button"
                  onClick={() => setSuggestion(null)}
                  className="btn-ghost"
                >
                  <X className="size-3.5" /> Discard
                </button>
                <button type="button" onClick={applySuggestion} className="btn">
                  <Check className="size-3.5" /> Use this version
                </button>
              </div>
            </div>
            {suggestion.warnings ? (
              <p className="mt-2 rounded-sm border border-warn/50 bg-warn-soft px-2.5 py-1.5 text-[11.5px] leading-relaxed text-ink">
                {suggestion.warnings}
              </p>
            ) : null}
            <div className="mt-2 space-y-2">
              {FIELD_LABELS.map(([key, label]) => (
                <div key={key} className="rounded-sm border border-line bg-surface px-2.5 py-2">
                  <div className="text-[10.5px] font-semibold uppercase tracking-[0.06em] text-faint">
                    {label}
                  </div>
                  <div className="mt-0.5 whitespace-pre-wrap font-mono text-[11.5px] leading-relaxed text-ink">
                    {suggestion[key]}
                  </div>
                </div>
              ))}
            </div>
          </div>
        ) : null}
      </section>

      {/* ---------------------------------------------------------- editors */}
      <section className="mt-5 space-y-4">
        {FIELD_LABELS.map(([key, label, hint]) => (
          <div key={key} className="card p-4">
            <div className="flex items-baseline justify-between gap-3">
              <label
                htmlFor={`tpl-${key}`}
                className="text-[13px] font-semibold text-ink"
              >
                {label}
              </label>
              <span className="text-[11px] text-faint">{hint}</span>
            </div>
            {key === 'subject_template' || key === 'followup_subject' ? (
              <input
                id={`tpl-${key}`}
                ref={(element) => {
                  if (element) refs.current[key] = element
                }}
                value={draft[key]}
                onChange={(event) => update(key, event.target.value)}
                onFocus={() => setActiveField(key)}
                placeholder={key === 'subject_template' ? 'Invitation to submit to {journal} — your work on {topic}' : 'Re: {subject}'}
                aria-label={label}
                className="field mt-2 w-full py-1.5 text-[13px]"
              />
            ) : (
              <textarea
                id={`tpl-${key}`}
                ref={(element) => {
                  if (element) refs.current[key] = element
                }}
                value={draft[key]}
                onChange={(event) => update(key, event.target.value)}
                onFocus={() => setActiveField(key)}
                rows={key === 'body_template' ? 14 : 10}
                spellCheck={false}
                aria-label={label}
                className="field mt-2 h-auto w-full resize-y py-2 font-mono text-[12.5px] leading-relaxed"
              />
            )}
            <div className="mt-2 flex flex-wrap gap-1">
              {PLACEHOLDERS.map((tag) => (
                <button
                  key={tag}
                  type="button"
                  onClick={() => insertPlaceholder(tag)}
                  title={`Insert {${tag}} into ${label.toLowerCase()}`}
                  className="rounded-sm border border-line bg-paper px-1.5 py-px font-mono text-[10.5px] text-muted transition hover:border-accent hover:text-accent"
                >
                  {tag}
                </button>
              ))}
            </div>
          </div>
        ))}
      </section>

      {/* ---------------------------------------------------------- preview */}
      <section className="card mt-5 p-4">
        <div className="flex items-center justify-between gap-3">
          <div className="text-[13px] font-semibold text-ink">Preview</div>
          <button
            type="button"
            onClick={() => setShowPreview((value) => !value)}
            className="btn-ghost"
            aria-expanded={showPreview}
          >
            {showPreview ? <EyeOff className="size-3.5" /> : <Eye className="size-3.5" />}
            {showPreview ? 'Hide' : 'Show'}
          </button>
        </div>
        {showPreview ? (
          <div className="mt-3 grid gap-3 lg:grid-cols-2">
            <div className="rounded-md border border-line bg-paper p-3">
              <div className="text-[10.5px] font-semibold uppercase tracking-[0.06em] text-faint">
                Invitation
              </div>
              <div className="mt-1.5 text-[13px] font-medium text-ink">{preview.subject}</div>
              <div className="mt-2 whitespace-pre-wrap text-[12.5px] leading-relaxed text-muted">
                {preview.body || <span className="text-faint">Empty body.</span>}
              </div>
            </div>
            <div className="rounded-md border border-line bg-paper p-3">
              <div className="text-[10.5px] font-semibold uppercase tracking-[0.06em] text-faint">
                Follow-up
              </div>
              <div className="mt-1.5 text-[13px] font-medium text-ink">{preview.followupSubject}</div>
              <div className="mt-2 whitespace-pre-wrap text-[12.5px] leading-relaxed text-muted">
                {preview.followupBody || <span className="text-faint">Empty body.</span>}
              </div>
            </div>
          </div>
        ) : null}
        <p className="mt-3 text-[11.5px] leading-relaxed text-faint">
          Shown with a sample researcher. Unknown placeholders stay visible as typed, so a typo is
          obvious here rather than in a real inbox.
        </p>
      </section>
    </main>
  )
}
