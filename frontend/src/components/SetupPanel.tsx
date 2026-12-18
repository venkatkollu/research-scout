import { useCallback, useEffect, useState } from 'react'
import {
  AlertTriangle,
  CheckCircle2,
  Database,
  Gauge,
  Save,
  ShieldCheck,
  Trash2,
} from 'lucide-react'
import {
  applyRetention,
  fetchBudgets,
  fetchSetupStatus,
  setBudget,
} from '../api'
import type { ApiBudget, RetentionResult, SetupStatus } from '../api'
import { Button } from './ui'

const INPUT = 'field w-full py-1.5 text-[12.5px]'

function CheckRow({
  ok,
  label,
  hint,
  warn,
}: {
  ok: boolean
  label: string
  hint?: string
  warn?: boolean
}) {
  const tone = ok
    ? 'border-good-line bg-good-soft text-good'
    : warn
      ? 'border-warn-line bg-warn-soft text-warn'
      : 'border-bad-line bg-bad-soft text-bad'
  return (
    <li className="flex items-start gap-2 py-2">
      <span className={`mt-0.5 grid size-5 shrink-0 place-items-center rounded-sm border ${tone}`}>
        {ok ? <CheckCircle2 className="size-3" /> : <AlertTriangle className="size-3" />}
      </span>
      <div className="min-w-0">
        <div className="text-[12.5px] text-ink">{label}</div>
        {hint ? <div className="text-[11.5px] leading-relaxed text-faint">{hint}</div> : null}
      </div>
    </li>
  )
}

/** Setup checklist, API daily budgets and manual data retention. */
export function SetupPanel() {
  const [setup, setSetup] = useState<SetupStatus | null>(null)
  const [budgets, setBudgets] = useState<ApiBudget[]>([])
  const [limits, setLimits] = useState<Record<string, string>>({})
  const [newSource, setNewSource] = useState('')
  const [newLimit, setNewLimit] = useState(1000)
  const [days, setDays] = useState(365)
  const [preview, setPreview] = useState<RetentionResult | null>(null)
  const [applied, setApplied] = useState<RetentionResult | null>(null)
  const [busy, setBusy] = useState<string | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [flash, setFlash] = useState<string | null>(null)

  const load = useCallback(() => {
    Promise.all([fetchSetupStatus(), fetchBudgets()])
      .then(([setupData, budgetData]) => {
        setSetup(setupData)
        setBudgets(budgetData.budgets)
        setLimits(
          Object.fromEntries(
            budgetData.budgets.map((budget) => [budget.source, String(budget.limit_per_day)]),
          ),
        )
        setError(null)
      })
      .catch((err) => setError((err as Error).message))
  }, [])

  useEffect(() => {
    load()
  }, [load])

  const run = async (label: string, fn: () => Promise<unknown>, done?: string) => {
    setBusy(label)
    setError(null)
    try {
      await fn()
      if (done) setFlash(done)
      load()
    } catch (err) {
      setError((err as Error).message)
    } finally {
      setBusy(null)
    }
  }

  const saveBudget = (source: string) =>
    run(
      `budget-${source}`,
      () => {
        const value = Number(limits[source])
        if (!Number.isFinite(value) || value < 0) {
          throw new Error('Daily limit must be 0 or more (0 = unlimited).')
        }
        return setBudget(source, Math.round(value))
      },
      'API budget saved.',
    )

  const addBudget = async () => {
    if (!newSource.trim()) {
      setError('Enter an API host or source name.')
      return
    }
    await run(
      'budget-new',
      () => setBudget(newSource.trim(), Math.max(0, Math.round(Number(newLimit) || 0))),
      'API budget added.',
    )
    setNewSource('')
  }

  const checkRetention = async () => {
    setBusy('retention-preview')
    setError(null)
    setApplied(null)
    try {
      setPreview(await applyRetention(Number(days), true))
    } catch (err) {
      setError((err as Error).message)
    } finally {
      setBusy(null)
    }
  }

  const runRetention = async () => {
    if (
      !window.confirm(
        `Delete finished searches older than ${days} days, with their campaigns and exports? This cannot be undone.`,
      )
    )
      return
    setBusy('retention-delete')
    setError(null)
    try {
      const result = await applyRetention(Number(days), false)
      setApplied(result)
      setPreview(null)
      setFlash(`Deleted ${result.jobs.length} old run(s) and ${result.exports.length} export file(s).`)
    } catch (err) {
      setError((err as Error).message)
    } finally {
      setBusy(null)
    }
  }

  if (!setup) {
    return (
      <div className="card p-6 text-[13px] text-muted">
        {error ? `Could not load setup status: ${error}` : 'Loading setup status…'}
      </div>
    )
  }

  const auth = setup.email_auth
  const items = [
    {
      ok: setup.sender_identity_set,
      label: 'Sender identity',
      hint: setup.sender_email
        ? `Sending as ${setup.sender_email}. Set name and address in Settings → AI writer.`
        : 'Set your name and sender address in Settings → AI writer.',
      warn: false,
    },
    {
      ok: setup.journal_set,
      label: 'Journal identity',
      hint: 'Journal name, scope and submission page appear in drafts.',
      warn: false,
    },
    {
      ok: setup.smtp_configured || setup.imap_configured,
      label: 'Mail transport',
      hint:
        setup.smtp_configured || setup.imap_configured
          ? 'SMTP or IMAP settings are stored, or use a connected mailbox in Connectors.'
          : 'Connect Gmail or Outlook in Connectors, or store SMTP/IMAP settings.',
      warn: true,
    },
    {
      ok: setup.writer_configured,
      label: 'AI writer',
      hint: 'Optional. Without a key, drafts use the built-in template.',
      warn: true,
    },
    {
      ok: setup.openalex_key,
      label: 'OpenAlex API key',
      hint: 'Optional. A free key raises rate limits and unlocks cursor paging.',
      warn: true,
    },
    {
      ok: !setup.dry_run,
      label: setup.dry_run ? 'Dry-run is ON' : 'Dry-run is OFF',
      hint: setup.dry_run
        ? 'Approved mail is logged but not sent. Turn it off in Safety when you are ready.'
        : 'Approved mail can be sent, within caps and the kill switch.',
      warn: true,
    },
    {
      ok: !setup.kill_switch,
      label: setup.kill_switch ? 'Kill switch is ON' : 'Kill switch is OFF',
      hint: setup.kill_switch
        ? 'No mail is sent until you turn the kill switch off in Safety.'
        : 'No global stop is active.',
      warn: true,
    },
  ]

  return (
    <div className="space-y-4">
      {error ? (
        <div className="card border-bad/40 px-4 py-3 text-[12.5px] text-bad">{error}</div>
      ) : null}
      {flash ? (
        <div className="card border-good-line bg-good-soft px-4 py-2.5 text-[12.5px] text-good">
          {flash}
        </div>
      ) : null}

      <section className="card p-4">
        <h2 className="flex items-center gap-1.5 text-[12px] font-semibold uppercase tracking-[0.06em] text-muted">
          <ShieldCheck className="size-3.5" /> Setup checklist
        </h2>
        <ul className="mt-2 divide-y divide-line">
          {items.map((item) => (
            <CheckRow key={item.label} {...item} />
          ))}
        </ul>
        {auth ? (
          <div className="mt-3 rounded-sm border border-line bg-paper px-3 py-2.5">
            <h3 className="text-[11.5px] font-semibold text-ink">
              Email authentication for {auth.domain}
            </h3>
            <div className="mt-1 grid gap-1 text-[11.5px] sm:grid-cols-3">
              <span className={auth.spf_ok ? 'text-good' : 'text-warn'}>
                SPF: {auth.spf_ok ? 'found' : 'not found'}
              </span>
              <span className={auth.dmarc_ok ? 'text-good' : 'text-warn'}>
                DMARC: {auth.dmarc_ok ? 'found' : 'not found'}
              </span>
              <span className={auth.dkim?.found ? 'text-good' : 'text-warn'}>
                DKIM:{' '}
                {auth.dkim?.found ? `found (${auth.dkim.selector})` : 'no common selector found'}
              </span>
            </div>
            {auth.spf ? (
              <p className="mt-1 break-all font-mono text-[10.5px] text-faint">SPF: {auth.spf}</p>
            ) : null}
            {auth.dmarc ? (
              <p className="mt-0.5 break-all font-mono text-[10.5px] text-faint">
                DMARC: {auth.dmarc}
              </p>
            ) : null}
            <p className="mt-1 text-[11px] leading-relaxed text-faint">
              {auth.note ||
                'Publishing SPF, DKIM and DMARC records for your sender domain improves delivery.'}
            </p>
          </div>
        ) : (
          <p className="mt-3 text-[11.5px] text-faint">
            Set a sender address to check SPF, DKIM and DMARC records.
          </p>
        )}
      </section>

      <section className="card p-4">
        <h2 className="flex items-center gap-1.5 text-[12px] font-semibold uppercase tracking-[0.06em] text-muted">
          <Gauge className="size-3.5" /> API daily budgets
        </h2>
        <p className="mt-1 max-w-[640px] text-[11.5px] leading-relaxed text-faint">
          Limit how many requests each external host may use per day. 0 means unlimited. A host
          that reaches its limit waits until the next UTC day.
        </p>
        <div className="mt-3 space-y-2">
          {budgets.length === 0 ? (
            <p className="text-[12px] text-faint">No API budgets yet. All hosts are unlimited.</p>
          ) : (
            budgets.map((budget) => (
              <div key={budget.source} className="flex flex-wrap items-center gap-2">
                <span className="min-w-[180px] flex-1 truncate font-mono text-[12px] text-ink">
                  {budget.source}
                </span>
                <span className="text-[11.5px] text-faint">
                  used {budget.used_today}
                  {budget.remaining === null ? ' · unlimited' : ` · ${budget.remaining} left today`}
                </span>
                <input
                  className="field w-[84px] px-2 py-1 text-[12px]"
                  type="number"
                  min={0}
                  value={limits[budget.source] ?? String(budget.limit_per_day)}
                  onChange={(event) =>
                    setLimits((previous) => ({ ...previous, [budget.source]: event.target.value }))
                  }
                  aria-label={`Daily limit for ${budget.source}`}
                />
                <Button
                  size="sm"
                  variant="outline"
                  disabled={Boolean(busy)}
                  onClick={() => saveBudget(budget.source)}
                >
                  <Save className="size-3.5" /> Save
                </Button>
              </div>
            ))
          )}
        </div>
        <div className="mt-3 flex flex-wrap items-end gap-2 border-t border-line pt-3">
          <label className="block text-[11.5px] font-medium text-muted">
            Source or host
            <input
              className={`${INPUT} mt-1 w-[220px]`}
              value={newSource}
              onChange={(event) => setNewSource(event.target.value)}
              placeholder="api.openalex.org"
            />
          </label>
          <label className="block text-[11.5px] font-medium text-muted">
            Requests per day
            <input
              className={`${INPUT} mt-1 w-[130px]`}
              type="number"
              min={0}
              value={newLimit}
              onChange={(event) => setNewLimit(Number(event.target.value))}
            />
          </label>
          <Button size="sm" onClick={addBudget} disabled={Boolean(busy)}>
            + Add budget
          </Button>
        </div>
      </section>

      <section className="card p-4">
        <h2 className="flex items-center gap-1.5 text-[12px] font-semibold uppercase tracking-[0.06em] text-muted">
          <Database className="size-3.5" /> Data retention
        </h2>
        <p className="mt-1 max-w-[640px] text-[11.5px] leading-relaxed text-faint">
          Preview or delete finished search runs older than a number of days. Deletion also
          removes their campaigns and CSV exports, plus old audit rows. This never runs
          automatically.
        </p>
        <div className="mt-3 flex flex-wrap items-end gap-2">
          <label className="block text-[11.5px] font-medium text-muted">
            Older than (days)
            <input
              className={`${INPUT} mt-1 w-[130px]`}
              type="number"
              min={1}
              value={days}
              onChange={(event) => {
                setDays(Number(event.target.value))
                setPreview(null)
                setApplied(null)
              }}
            />
          </label>
          <Button
            variant="outline"
            size="sm"
            onClick={checkRetention}
            disabled={Boolean(busy)}
          >
            Preview
          </Button>
          <Button
            variant="outline"
            size="sm"
            onClick={runRetention}
            disabled={Boolean(busy) || !preview || preview.jobs.length + preview.exports.length + preview.audit_rows === 0}
            title="Delete the rows shown in the preview"
          >
            <Trash2 className="size-3.5" /> Delete old data
          </Button>
        </div>
        {preview ? (
          <div className="mt-3 rounded-sm border border-line bg-paper px-3 py-2.5 text-[12px] text-ink">
            <strong>Preview:</strong> {preview.jobs.length} job(s), {preview.exports.length} export
            file(s), {preview.audit_rows} audit row(s) are older than {preview.days} days.
            {preview.jobs.length ? (
              <span className="ml-1 font-mono text-[11px] text-faint">
                ({preview.jobs.slice(0, 6).join(', ')}
                {preview.jobs.length > 6 ? ', …' : ''})
              </span>
            ) : null}
          </div>
        ) : null}
        {applied ? (
          <div className="mt-3 rounded-sm border border-good-line bg-good-soft px-3 py-2 text-[12px] text-good">
            Deleted {applied.jobs.length} job(s), {applied.exports.length} export file(s) and{' '}
            {applied.audit_rows} audit row(s).
          </div>
        ) : null}
      </section>
    </div>
  )
}
