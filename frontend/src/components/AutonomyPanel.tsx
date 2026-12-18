import { useCallback, useEffect, useState } from 'react'
import {
  AlertTriangle,
  CalendarClock,
  ListChecks,
  RefreshCw,
  Save,
  ShieldAlert,
  Target,
} from 'lucide-react'
import {
  fetchAudit,
  fetchAutonomyHealth,
  fetchAutonomySettings,
  recoverOutbox,
  saveAutonomySettings,
  setKillSwitch,
} from '../api'
import type { AuditEntry, AutonomyPolicy } from '../api'
import { dateTime } from '../lib/format'
import { Button, EmptyState } from './ui'
import { GoalsPanel } from './GoalsPanel'
import { SchedulerPanel } from './SchedulerPanel'
import { SetupPanel } from './SetupPanel'

/** Safety controls, outbox recovery, health summary and the audit log. */
export function AutonomyPanel() {
  const [policy, setPolicy] = useState<AutonomyPolicy | null>(null)
  const [health, setHealth] = useState<Record<string, unknown> | null>(null)
  const [audit, setAudit] = useState<AuditEntry[]>([])
  const [error, setError] = useState<string | null>(null)
  const [flash, setFlash] = useState<string | null>(null)
  const [busy, setBusy] = useState<string | null>(null)
  const [tab, setTab] = useState<'safety' | 'goals' | 'schedules' | 'setup'>('safety')

  const load = useCallback(() => {
    Promise.all([fetchAutonomySettings(), fetchAudit(60), fetchAutonomyHealth()])
      .then(([settings, auditData, healthData]) => {
        setPolicy(settings)
        setAudit(auditData.entries)
        setHealth(healthData)
        setError(null)
      })
      .catch((err) => setError((err as Error).message))
  }, [])

  useEffect(() => {
    load()
  }, [load])

  const toggleKill = async () => {
    if (!policy) return
    setBusy('kill')
    setError(null)
    try {
      const data = await setKillSwitch(!policy.kill_switch)
      setPolicy({ ...policy, kill_switch: data.kill_switch })
      setFlash(data.kill_switch ? 'Kill switch is ON — no mail will be sent.' : 'Kill switch is OFF.')
      load()
    } catch (err) {
      setError((err as Error).message)
    } finally {
      setBusy(null)
    }
  }

  const save = async () => {
    if (!policy) return
    setBusy('save')
    setError(null)
    try {
      const updated = await saveAutonomySettings({
        dry_run: policy.dry_run,
        daily_cap: Number(policy.daily_cap),
        per_domain_cap: Number(policy.per_domain_cap),
        warmup_enabled: policy.warmup_enabled,
        cooldown_days: Number(policy.cooldown_days),
        bounce_rate_threshold: Number(policy.bounce_rate_threshold),
        warmup_schedule: (policy.warmup_schedule ?? [10, 20, 40, 80, 160, 320, 640])
          .map((value) => Number(value))
          .filter((value) => Number.isFinite(value) && value > 0),
        min_sends_for_bounce_rate: Number(policy.min_sends_for_bounce_rate ?? 50),
        consecutive_bounce_limit: Number(policy.consecutive_bounce_limit ?? 3),
        manual_review_countries: (policy.manual_review_countries ?? ['DE'])
          .map((code) => code.trim().toUpperCase())
          .filter(Boolean),
        blocked_countries: (policy.blocked_countries ?? [])
          .map((code) => code.trim().toUpperCase())
          .filter(Boolean),
      })
      setPolicy(updated)
      setFlash('Autonomy settings saved.')
      load()
    } catch (err) {
      setError((err as Error).message)
    } finally {
      setBusy(null)
    }
  }

  const recover = async () => {
    setBusy('recover')
    setError(null)
    try {
      const result = await recoverOutbox()
      setFlash(
        `Checked ${result.checked} uncertain send(s): ${result.found} already sent, ` +
          `${result.needs_review} need review. Nothing was resent.`,
      )
      load()
    } catch (err) {
      setError((err as Error).message)
    } finally {
      setBusy(null)
    }
  }

  if (!policy) {
    return (
      <div className="card p-6 text-[13px] text-muted">
        {error ? `Could not load autonomy settings: ${error}` : 'Loading autonomy settings…'}
      </div>
    )
  }

  const queue = (health?.queue as Record<string, number> | undefined) ?? {}
  const outbox = (health?.outbox as Record<string, number> | undefined) ?? {}
  const goals = (health?.goals as Record<string, number> | undefined) ?? {}

  const parseCodes = (value: string) =>
    value
      .split(',')
      .map((code) => code.trim().toUpperCase())
      .filter(Boolean)

  const parseNumbers = (value: string) =>
    value
      .split(',')
      .map((part) => Number(part.trim()))
      .filter((part) => Number.isFinite(part) && part > 0)

  return (
    <div className="space-y-4">
      <div className="flex items-center gap-1 border-b border-line" role="tablist" aria-label="Autonomy sections">
        {([
          ['safety', 'Safety', ShieldAlert],
          ['goals', 'Goals', Target],
          ['schedules', 'Schedules', CalendarClock],
          ['setup', 'Setup & data', ListChecks],
        ] as const).map(([key, label, Icon]) => (
          <button
            key={key}
            type="button"
            role="tab"
            aria-selected={tab === key}
            onClick={() => setTab(key)}
            className={`-mb-px flex items-center gap-1.5 border-b-2 px-3 py-2 text-[13px] transition ${
              tab === key
                ? 'border-accent font-medium text-ink'
                : 'border-transparent text-muted hover:text-ink'
            }`}
          >
            <Icon className="size-3.5" />
            {label}
          </button>
        ))}
      </div>

      {tab === 'goals' ? (
        <GoalsPanel />
      ) : tab === 'schedules' ? (
        <SchedulerPanel />
      ) : tab === 'setup' ? (
        <SetupPanel />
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

      <section className="card p-4">
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div>
            <h2 className="flex items-center gap-1.5 text-[12px] font-semibold uppercase tracking-[0.06em] text-muted">
              <ShieldAlert className="size-3.5" /> Safety controls
            </h2>
            <p className="mt-1 max-w-[620px] text-[11.5px] leading-relaxed text-faint">
              Dry-run is the safe default: approved mail is logged but not sent. The kill switch
              stops every send at once, including campaigns and goals.
            </p>
          </div>
          <Button
            variant={policy.kill_switch ? 'primary' : 'outline'}
            onClick={toggleKill}
            disabled={Boolean(busy)}
          >
            <AlertTriangle className="size-3.5" />
            {policy.kill_switch ? 'Kill switch is ON — turn off' : 'Turn kill switch on'}
          </Button>
        </div>

        <div className="mt-4 grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
          <label className="flex items-center gap-2 text-[12.5px]">
            <input
              type="checkbox"
              checked={policy.dry_run}
              onChange={(e) => setPolicy({ ...policy, dry_run: e.target.checked })}
            />
            Dry-run mode (do not send)
          </label>
          <label className="flex items-center gap-2 text-[12.5px]">
            <input
              type="checkbox"
              checked={policy.warmup_enabled}
              onChange={(e) => setPolicy({ ...policy, warmup_enabled: e.target.checked })}
            />
            Warm-up schedule
          </label>
          <label className="block text-[11.5px] font-medium text-muted">
            Daily cap
            <input
              type="number"
              min={0}
              className="field mt-1 w-full py-1.5 text-[12.5px]"
              value={policy.daily_cap}
              onChange={(e) => setPolicy({ ...policy, daily_cap: Number(e.target.value) })}
            />
          </label>
          <label className="block text-[11.5px] font-medium text-muted">
            Per-domain cap (per day)
            <input
              type="number"
              min={0}
              className="field mt-1 w-full py-1.5 text-[12.5px]"
              value={policy.per_domain_cap}
              onChange={(e) => setPolicy({ ...policy, per_domain_cap: Number(e.target.value) })}
            />
          </label>
          <label className="block text-[11.5px] font-medium text-muted">
            Cooldown between campaigns (days)
            <input
              type="number"
              min={0}
              className="field mt-1 w-full py-1.5 text-[12.5px]"
              value={policy.cooldown_days}
              onChange={(e) => setPolicy({ ...policy, cooldown_days: Number(e.target.value) })}
            />
          </label>
          <label className="block text-[11.5px] font-medium text-muted">
            Auto-pause bounce rate (0–1)
            <input
              type="number"
              min={0}
              max={1}
              step={0.01}
              className="field mt-1 w-full py-1.5 text-[12.5px]"
              value={policy.bounce_rate_threshold}
              onChange={(e) =>
                setPolicy({ ...policy, bounce_rate_threshold: Number(e.target.value) })
              }
            />
          </label>
          <label className="block text-[11.5px] font-medium text-muted">
            Min sends before bounce-rate pause
            <input
              type="number"
              min={1}
              className="field mt-1 w-full py-1.5 text-[12.5px]"
              value={policy.min_sends_for_bounce_rate ?? 50}
              onChange={(e) =>
                setPolicy({ ...policy, min_sends_for_bounce_rate: Number(e.target.value) })
              }
            />
          </label>
          <label className="block text-[11.5px] font-medium text-muted">
            Consecutive hard bounces before pause
            <input
              type="number"
              min={1}
              className="field mt-1 w-full py-1.5 text-[12.5px]"
              value={policy.consecutive_bounce_limit ?? 3}
              onChange={(e) =>
                setPolicy({ ...policy, consecutive_bounce_limit: Number(e.target.value) })
              }
            />
          </label>
          <label className="block text-[11.5px] font-medium text-muted sm:col-span-2">
            Warm-up daily schedule (comma-separated)
            <input
              className="field mt-1 w-full py-1.5 text-[12.5px]"
              value={(policy.warmup_schedule ?? [10, 20, 40, 80, 160, 320, 640]).join(', ')}
              onChange={(e) => setPolicy({ ...policy, warmup_schedule: parseNumbers(e.target.value) })}
            />
          </label>
          <label className="block text-[11.5px] font-medium text-muted">
            Manual-review country codes
            <input
              className="field mt-1 w-full py-1.5 text-[12.5px]"
              value={(policy.manual_review_countries ?? ['DE']).join(', ')}
              onChange={(e) =>
                setPolicy({ ...policy, manual_review_countries: parseCodes(e.target.value) })
              }
              placeholder="DE"
            />
          </label>
          <label className="block text-[11.5px] font-medium text-muted">
            Blocked country codes
            <input
              className="field mt-1 w-full py-1.5 text-[12.5px]"
              value={(policy.blocked_countries ?? []).join(', ')}
              onChange={(e) =>
                setPolicy({ ...policy, blocked_countries: parseCodes(e.target.value) })
              }
              placeholder="none"
            />
          </label>
        </div>
        <p className="mt-2 text-[11px] leading-relaxed text-faint">
          Unknown countries go to manual review. Germany (DE) is on manual review by default.
          Warm-up steps cap daily sends until the schedule ends.
        </p>

        {policy.paused_campaigns.length ? (
          <div className="mt-3 rounded-md border border-warn-line bg-warn-soft px-3 py-2 text-[12px] text-warn">
            <strong>Paused campaigns:</strong>{' '}
            {policy.paused_campaigns
              .map((item) => `${item.name} (${item.reason})`)
              .join(' · ')}
          </div>
        ) : null}

        <div className="mt-4 flex flex-wrap gap-2">
          <Button onClick={save} disabled={Boolean(busy)}>
            <Save className="size-3.5" /> {busy === 'save' ? 'Saving…' : 'Save controls'}
          </Button>
          <Button variant="outline" onClick={recover} disabled={Boolean(busy)}>
            <RefreshCw className="size-3.5" /> Check uncertain sends
          </Button>
          <Button variant="ghost" onClick={load} disabled={Boolean(busy)}>
            <RefreshCw className="size-3.5" /> Refresh
          </Button>
        </div>
      </section>

      <section className="card p-4">
        <h2 className="text-[12px] font-semibold uppercase tracking-[0.06em] text-muted">
          Runtime health
        </h2>
        <div className="mt-3 grid gap-2 text-[12.5px] sm:grid-cols-2 lg:grid-cols-4">
          <div>
            <span className="text-faint">Queue</span>
            <div>
              {Object.entries(queue)
                .map(([key, value]) => `${value} ${key}`)
                .join(' · ') || 'idle'}
            </div>
          </div>
          <div>
            <span className="text-faint">Outbox</span>
            <div>
              {Object.entries(outbox)
                .map(([key, value]) => `${value} ${key}`)
                .join(' · ') || 'empty'}
            </div>
          </div>
          <div>
            <span className="text-faint">Goals</span>
            <div>
              {Object.entries(goals)
                .map(([key, value]) => `${value} ${key}`)
                .join(' · ') || 'none'}
            </div>
          </div>
          <div>
            <span className="text-faint">Storage</span>
            <div>{String(health?.backend ?? 'sqlite')}</div>
          </div>
        </div>
      </section>

      <section className="card p-4">
        <h2 className="text-[12px] font-semibold uppercase tracking-[0.06em] text-muted">
          Recent automated decisions
        </h2>
        <div className="mt-3 max-h-[420px] overflow-auto">
          {audit.length === 0 ? (
            <EmptyState title="No decisions yet" body="Sends, approvals and scheduler ticks appear here." />
          ) : (
            <table className="w-full text-left text-[12px]">
              <thead className="text-faint">
                <tr>
                  <th className="py-1 pr-2 font-medium">When</th>
                  <th className="py-1 pr-2 font-medium">Action</th>
                  <th className="py-1 pr-2 font-medium">Decision</th>
                  <th className="py-1 font-medium">Reason</th>
                </tr>
              </thead>
              <tbody>
                {audit.map((entry) => (
                  <tr key={entry.seq} className="border-t border-line align-top">
                    <td className="whitespace-nowrap py-1.5 pr-2 text-faint">
                      {dateTime(entry.ts)}
                    </td>
                    <td className="py-1.5 pr-2 font-mono text-[11px]">{entry.action}</td>
                    <td className="py-1.5 pr-2">{entry.decision}</td>
                    <td className="py-1.5 text-muted">{entry.reason}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </div>
      </section>
        </>
      )}
    </div>
  )
}
