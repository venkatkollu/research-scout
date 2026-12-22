import { useCallback, useEffect, useState } from 'react'
import {
  AlertTriangle,
  CheckCircle2,
  KeyRound,
  RefreshCw,
  Save,
  Sparkles,
  Trash2,
  User,
} from 'lucide-react'
import {
  deleteWriter,
  fetchSettings,
  fetchWriters,
  saveSettings,
  saveWriter,
  testWriter,
} from '../api'
import type { WriterRow, WritersResponse } from '../api'
import { Button } from './ui'
import { AppearancePanel } from './AppearancePanel'
import { BackupPanel } from './BackupPanel'
import { ConnectorsPanel } from './ConnectorsPanel'
import { SuppressionsPanel } from './SuppressionsPanel'
import { AutonomyPanel } from './AutonomyPanel'
import type { MailStatus } from '../types'

type Form = {
  sender_name: string
  sender_title: string
  sender_email: string
  handoff_email: string
  journal_name: string
  journal_scope: string
  journal_url: string
}

const EMPTY_FORM: Form = {
  sender_name: '',
  sender_title: 'Editorial Office',
  sender_email: '',
  handoff_email: '',
  journal_name: '',
  journal_scope: '',
  journal_url: '',
}

const INPUT = 'field w-full py-1.5 text-[12.5px]'

function Field({
  label,
  hint,
  className = '',
  children,
}: {
  label: string
  hint?: string
  className?: string
  children: React.ReactNode
}) {
  return (
    <label className={`block ${className}`}>
      <span className="mb-1 block text-[11.5px] font-medium text-muted">
        {label}
        {hint ? <span className="ml-1 font-normal text-faint">{hint}</span> : null}
      </span>
      {children}
    </label>
  )
}

function Section({
  title,
  icon,
  hint,
  badge,
  children,
}: {
  title: string
  icon: React.ReactNode
  hint?: string
  badge?: React.ReactNode
  children: React.ReactNode
}) {
  return (
    <section className="card p-4">
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div className="min-w-0">
          <h2 className="flex items-center gap-1.5 text-[12px] font-semibold uppercase tracking-[0.06em] text-muted">
            {icon}
            {title}
          </h2>
          {hint ? (
            <p className="mt-1 max-w-[560px] text-[11.5px] leading-relaxed text-faint">{hint}</p>
          ) : null}
        </div>
        {badge}
      </div>
      <div className="mt-3">{children}</div>
    </section>
  )
}

function ReadyBadge({ ready, label }: { ready: boolean; label: string }) {
  return (
    <span
      className={`inline-flex items-center gap-1 whitespace-nowrap rounded-sm border px-2 py-0.5 text-[11px] font-medium ${
        ready
          ? 'border-good-line bg-good-soft text-good'
          : 'border-warn-line bg-warn-soft text-warn'
      }`}
    >
      {ready ? <CheckCircle2 className="size-3" /> : <AlertTriangle className="size-3" />}
      {ready ? `${label} ready` : `${label} not set`}
    </span>
  )
}

export function SettingsView() {
  const [settings, setSettings] = useState<MailStatus | null>(null)
  const [form, setForm] = useState<Form>(EMPTY_FORM)
  const [writers, setWriters] = useState<WriterRow[]>([])
  const [active, setActive] = useState<WritersResponse['active']>(null)
  const [writerId, setWriterId] = useState('openrouter')
  const [writerKey, setWriterKey] = useState('')
  const [writerModel, setWriterModel] = useState('')
  const [writerUrl, setWriterUrl] = useState('')
  const [busy, setBusy] = useState<string | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [flash, setFlash] = useState<string | null>(null)
  const [tab, setTab] = useState<'writer' | 'appearance' | 'connectors' | 'suppressions' | 'autonomy' | 'backup'>('writer')

  const applyWriters = (data: WritersResponse) => {
    setWriters(data.writers)
    setActive(data.active)
  }

  const run = useCallback(async (label: string, fn: () => Promise<unknown>) => {
    setBusy(label)
    setError(null)
    try {
      await fn()
    } catch (err) {
      setError((err as Error).message)
    } finally {
      setBusy(null)
    }
  }, [])

  const load = useCallback(() => {
    fetchSettings()
      .then((data) => {
        setSettings(data)
        setForm({
          sender_name: data.identity.sender_name ?? '',
          sender_title: data.identity.sender_title ?? 'Editorial Office',
          sender_email: data.identity.sender_email ?? '',
          handoff_email: data.identity.handoff_email ?? '',
          journal_name: data.identity.journal_name ?? '',
          journal_scope: data.identity.journal_scope ?? '',
          journal_url: data.identity.journal_url ?? '',
        })
        setError(null)
      })
      .catch((err) => setError((err as Error).message))
  }, [])

  const loadWriters = useCallback(() => {
    fetchWriters()
      .then((data) => {
        applyWriters(data)
        setWriterId((previous) => {
          if (data.writers.some((row) => row.id === previous)) return previous
          return (
            data.writers.find((row) => row.active)?.id ?? data.writers[0]?.id ?? 'openrouter'
          )
        })
      })
      .catch(() => undefined)
  }, [])

  useEffect(() => {
    load()
    loadWriters()
  }, [load, loadWriters])

  // Keep the endpoint/model fields in step with the chosen provider.
  useEffect(() => {
    const row = writers.find((candidate) => candidate.id === writerId)
    if (!row) return
    setWriterModel(row.model)
    setWriterUrl(row.base_url)
    setWriterKey('')
  }, [writerId, writers])

  useEffect(() => {
    if (!flash) return
    const timer = window.setTimeout(() => setFlash(null), 5000)
    return () => window.clearTimeout(timer)
  }, [flash])

  const set = <K extends keyof Form>(key: K, value: Form[K]) =>
    setForm((previous) => ({ ...previous, [key]: value }))

  const save = () =>
    run('save', async () => {
      const next = await saveSettings({ ...form })
      setSettings(next)
      setFlash('Settings saved.')
    })

  const storeWriter = () =>
    run('writer-save', async () => {
      const data = await saveWriter({
        id: writerId,
        api_key: writerKey,
        base_url: writerUrl,
        model: writerModel,
      })
      applyWriters(data)
      setWriterKey('')
      const row = data.writers.find((candidate) => candidate.id === writerId)
      setFlash(`Saved for ${row?.label ?? writerId} — drafts will use ${writerModel || 'its model'}.`)
    })

  const removeWriter = () => {
    const row = writers.find((candidate) => candidate.id === writerId)
    if (!row?.configured) return
    if (!window.confirm(`Remove the stored ${row.label} key? Drafts fall back to the template.`))
      return
    run('writer-delete', async () => {
      const data = await deleteWriter(writerId)
      applyWriters(data)
      setWriterKey('')
      setFlash(`${row.label} key removed.`)
    })
  }

  const checkWriter = () =>
    run('writer-test', async () => {
      const result = await testWriter()
      setFlash(`${result.label} answered in ${result.ms} ms (${result.model}).`)
    })

  if (!settings) {
    return (
      <div className="flex items-center justify-center gap-2 py-24 text-[13px] text-muted">
        {error ? <span className="text-bad">{error}</span> : 'Loading settings…'}
      </div>
    )
  }

  const current = writers.find((row) => row.id === writerId)

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h1 className="serif text-[22px] leading-snug tracking-[-0.01em] text-ink">Settings</h1>
          <p className="mt-0.5 max-w-2xl text-[13px] leading-relaxed text-muted">
            Choose the AI writer, theme, mail connections, and the identity campaigns are sent as.
            Connector tokens are encrypted in the local database; other secrets stay in
            <code className="font-mono text-[12px]"> data/local.json</code> (mode 0600). Secrets are
            never returned to this page.
          </p>
        </div>
        {tab === 'writer' ? (
          <Button onClick={save} disabled={Boolean(busy)}>
            <Save className="size-3.5" /> {busy === 'save' ? 'Saving…' : 'Save settings'}
          </Button>
        ) : null}
      </div>

      <div className="flex items-center gap-1 border-b border-line" role="tablist" aria-label="Settings sections">
        {([
          ['writer', 'AI writer'],
          ['appearance', 'Appearance'],
          ['connectors', 'Connectors'],
          ['suppressions', 'Do not contact'],
          ['autonomy', 'Autonomy'],
          ['backup', 'Backup'],
        ] as ['writer' | 'appearance' | 'connectors' | 'suppressions' | 'autonomy' | 'backup', string][]).map(([key, label]) => (
          <button
            key={key}
            type="button"
            role="tab"
            aria-selected={tab === key}
            onClick={() => setTab(key)}
            className={`-mb-px border-b-2 px-3 py-2 text-[13px] transition ${
              tab === key
                ? 'border-accent font-medium text-ink'
                : 'border-transparent text-muted hover:text-ink'
            }`}
          >
            {label}
          </button>
        ))}
      </div>

      {tab === 'appearance' ? (
        <AppearancePanel />
      ) : tab === 'connectors' ? (
        <ConnectorsPanel />
      ) : tab === 'suppressions' ? (
        <SuppressionsPanel />
      ) : tab === 'autonomy' ? (
        <AutonomyPanel />
      ) : tab === 'backup' ? (
        <BackupPanel />
      ) : (
        <>
          {error ? (
            <div className="card border-bad/40 px-4 py-3 text-[12.5px] text-bad">{error}</div>
          ) : null}
          {flash ? (
            <div className="card border-good-line bg-good-soft px-4 py-2.5 text-[12.5px] text-good">
              {flash}
            </div>
          ) : null}

          <div className="grid gap-4 lg:grid-cols-2">
            {/* ----------------------------------------------------------- writer */}
            <Section
              title="AI writer"
              icon={<Sparkles className="size-3.5" />}
              hint="Drafts are written by this model from the researcher's evidenced fields only. With
                no key, the built-in template is used instead — a campaign never stops because a
                provider is down."
              badge={
                active ? (
                  <span className="rounded-sm border border-good-line bg-good-soft px-2 py-0.5 text-[11px] font-medium text-good">
                    {active.label} · {active.model}
                  </span>
                ) : (
                  <span className="rounded-sm border border-line-strong bg-wash px-2 py-0.5 text-[11px] font-medium text-muted">
                    template fallback
                  </span>
                )
              }
            >
              <div className="grid gap-3 sm:grid-cols-2">
                <Field label="Provider" className="sm:col-span-2">
                  <select
                    className={INPUT}
                    value={writerId}
                    onChange={(event) => setWriterId(event.target.value)}
                  >
                    {writers.map((row) => (
                      <option key={row.id} value={row.id}>
                        {row.label}
                        {row.configured ? '' : ' — not configured'}
                        {row.source === 'env' ? ' (.env)' : ''}
                      </option>
                    ))}
                  </select>
                </Field>
                <Field
                  label="API key"
                  hint={
                    current?.source === 'stored'
                      ? `stored ${current.key_hint}`
                      : current?.source === 'env'
                        ? `from ${current?.env}`
                        : undefined
                  }
                >
                  <input
                    className={INPUT}
                    type="password"
                    value={writerKey}
                    onChange={(event) => setWriterKey(event.target.value)}
                    placeholder={
                      current?.source === 'stored'
                        ? '•••••• (blank keeps it)'
                        : current?.source === 'env'
                          ? 'paste to override the .env key'
                          : `paste the ${current?.label ?? 'provider'} key`
                    }
                    autoComplete="new-password"
                  />
                </Field>
                <Field label="Model" hint="editable — model ids rotate">
                  <input
                    className={INPUT}
                    value={writerModel}
                    onChange={(event) => setWriterModel(event.target.value)}
                    placeholder="openrouter/auto"
                  />
                </Field>
                <Field label="Base URL" className="sm:col-span-2" hint="any OpenAI-compatible endpoint">
                  <input
                    className={INPUT}
                    value={writerUrl}
                    onChange={(event) => setWriterUrl(event.target.value)}
                    placeholder="https://openrouter.ai/api/v1"
                  />
                </Field>
              </div>

              <div className="mt-3 flex flex-wrap items-center gap-2 border-t border-line pt-3">
                <Button size="sm" onClick={storeWriter} disabled={Boolean(busy)}>
                  <KeyRound className="size-3.5" />
                  {busy === 'writer-save' ? 'Saving…' : 'Save key'}
                </Button>
                <Button
                  variant="outline"
                  size="sm"
                  onClick={checkWriter}
                  disabled={Boolean(busy)}
                  title="Send one token through the active writer"
                >
                  <RefreshCw className={`size-3.5 ${busy === 'writer-test' ? 'animate-spin' : ''}`} />
                  Test writer
                </Button>
                <Button
                  variant="ghost"
                  size="sm"
                  onClick={removeWriter}
                  disabled={Boolean(busy) || !current?.configured}
                  title="Forget the stored key"
                >
                  <Trash2 className="size-3.5" /> Remove
                </Button>
                {current?.docs ? (
                  <a
                    href={current.docs}
                    target="_blank"
                    rel="noreferrer"
                    className="ml-auto text-[12px] text-accent hover:underline"
                  >
                    Get a {current.label} key →
                  </a>
                ) : null}
              </div>
            </Section>

            {/* -------------------------------------------------- sender & journal */}
            <Section
              title="Sender & journal"
              icon={<User className="size-3.5" />}
              hint="Every draft is signed with this identity, and the invitation asks the researcher
                to submit to this journal. Leave the journal name blank to read as “our journal”."
            >
              <div className="grid gap-3 sm:grid-cols-2">
                <Field label="Your name">
                  <input
                    className={INPUT}
                    value={form.sender_name}
                    onChange={(event) => set('sender_name', event.target.value)}
                    placeholder="Dr Amara Nwosu"
                  />
                </Field>
                <Field label="Title">
                  <input
                    className={INPUT}
                    value={form.sender_title}
                    onChange={(event) => set('sender_title', event.target.value)}
                    placeholder="Editorial Office"
                  />
                </Field>
                <Field label="Sender address">
                  <input
                    className={INPUT}
                    type="email"
                    value={form.sender_email}
                    onChange={(event) => set('sender_email', event.target.value)}
                    placeholder="editorial@journal.example"
                  />
                </Field>
                <Field label="Hand replies to" hint="the human who answers">
                  <input
                    className={INPUT}
                    type="email"
                    value={form.handoff_email}
                    onChange={(event) => set('handoff_email', event.target.value)}
                    placeholder="you@example.edu"
                  />
                </Field>
                <Field label="Journal name">
                  <input
                    className={INPUT}
                    value={form.journal_name}
                    onChange={(event) => set('journal_name', event.target.value)}
                    placeholder="Journal of Applied Discovery"
                  />
                </Field>
                <Field label="Submission page">
                  <input
                    className={INPUT}
                    value={form.journal_url}
                    onChange={(event) => set('journal_url', event.target.value)}
                    placeholder="https://journal.example/submit"
                  />
                </Field>
                <Field label="Scope line" className="sm:col-span-2">
                  <input
                    className={INPUT}
                    value={form.journal_scope}
                    onChange={(event) => set('journal_scope', event.target.value)}
                    placeholder="one sentence on what you publish"
                  />
                </Field>
              </div>
              <div className="mt-3 flex flex-wrap items-center gap-1.5 border-t border-line pt-3">
                <ReadyBadge ready={Boolean(active)} label="AI writer" />
                <ReadyBadge ready={Boolean(form.handoff_email)} label="Human handoff" />
              </div>
            </Section>
          </div>

          <p className="text-[11.5px] leading-relaxed text-faint">
            Free/keyless sources stay free: searches never need a key. Mail accounts are connected in
            the Connectors tab, so no SMTP or IMAP passwords are needed here.
          </p>
        </>
      )}
    </div>
  )
}
