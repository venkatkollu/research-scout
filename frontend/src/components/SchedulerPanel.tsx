import { useCallback, useEffect, useState } from 'react'
import {
  CalendarClock,
  Play,
  Plus,
  RefreshCw,
  Save,
  Trash2,
} from 'lucide-react'
import {
  createSavedSearch,
  deleteScheduledJob,
  fetchScheduler,
  patchScheduledJob,
  tickScheduler,
} from '../api'
import type { ScheduledJob } from '../api'
import { dateTime, timeAgo } from '../lib/format'
import { Button, EmptyState } from './ui'

const KIND_LABELS: Record<string, string> = {
  poll_replies: 'Check replies and bounces',
  followups: 'Create due follow-ups',
  backup: 'Daily backup',
  saved_search: 'Saved search',
}

const DEFAULT_ORDER = ['poll_replies', 'followups', 'backup']

const INPUT = 'field w-full py-1.5 text-[12.5px]'

function jobTitle(job: ScheduledJob) {
  if (job.kind === 'saved_search') {
    const payload = job.payload as { name?: string; new_only?: boolean }
    return `${KIND_LABELS.saved_search}: ${payload.name || 'Untitled'}`
  }
  return KIND_LABELS[job.kind] || job.kind
}

function jobDetail(job: ScheduledJob) {
  const payload = job.payload as Record<string, unknown>
  if (job.kind === 'saved_search') {
    const search = (payload.search as Record<string, unknown> | undefined) || {}
    const topic = String(search.topic || '')
    return `Topic: ${topic || '—'} · ${payload.new_only === false ? 'all years' : 'new works only'}`
  }
  return ''
}

function resultSummary(value: unknown) {
  if (value === null || value === undefined || value === '') return ''
  try {
    const text = typeof value === 'string' ? value : JSON.stringify(value)
    return text.length > 180 ? `${text.slice(0, 180)}…` : text
  } catch {
    return String(value)
  }
}

/** Recurring jobs (reply checks, follow-ups, backups, saved searches). */
export function SchedulerPanel() {
  const [jobs, setJobs] = useState<ScheduledJob[]>([])
  const [hours, setHours] = useState<Record<string, string>>({})
  const [busy, setBusy] = useState<string | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [flash, setFlash] = useState<string | null>(null)

  const [showForm, setShowForm] = useState(false)
  const [name, setName] = useState('')
  const [topic, setTopic] = useState('')
  const [days, setDays] = useState(7)
  const [newOnly, setNewOnly] = useState(true)

  const load = useCallback(() => {
    fetchScheduler()
      .then((data) => {
        setJobs(data.jobs)
        setHours(
          Object.fromEntries(
            data.jobs.map((job) => [
              job.id,
              String(Math.round((Number(job.schedule_seconds) / 3600) * 100) / 100),
            ]),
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

  const saveSchedule = (job: ScheduledJob) =>
    run(
      `save-${job.id}`,
      () => {
        const parsed = Number(hours[job.id])
        if (!Number.isFinite(parsed) || parsed <= 0) {
          throw new Error('Frequency must be a positive number of hours.')
        }
        return patchScheduledJob(job.id, {
          schedule_seconds: Math.max(60, Math.round(parsed * 3600)),
        })
      },
      'Schedule saved.',
    )

  const submit = async () => {
    if (!name.trim() || topic.trim().length < 3) {
      setError('Add a name and a topic of at least 3 characters.')
      return
    }
    await run(
      'create',
      () =>
        createSavedSearch({
          name: name.trim(),
          topic: topic.trim(),
          schedule_seconds: Math.max(1, Number(days) || 7) * 86400,
          new_only: newOnly,
          search: { topic: topic.trim() },
        }),
      'Saved search created.',
    )
    setShowForm(false)
    setName('')
    setTopic('')
  }

  const ordered = [...jobs].sort((a, b) => {
    const aIndex = DEFAULT_ORDER.indexOf(a.kind)
    const bIndex = DEFAULT_ORDER.indexOf(b.kind)
    return (aIndex < 0 ? 99 : aIndex) - (bIndex < 0 ? 99 : bIndex)
  })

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
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div>
            <h2 className="flex items-center gap-1.5 text-[12px] font-semibold uppercase tracking-[0.06em] text-muted">
              <CalendarClock className="size-3.5" /> Scheduler
            </h2>
            <p className="mt-1 max-w-[640px] text-[11.5px] leading-relaxed text-faint">
              Recurring jobs run in the background while the app is open. Saved searches repeat
              at the chosen interval and only keep recent years when “new works only” is on.
            </p>
          </div>
          <div className="flex flex-wrap gap-2">
            <Button size="sm" variant="outline" onClick={load} disabled={Boolean(busy)}>
              <RefreshCw className="size-3.5" /> Refresh
            </Button>
            <Button
              size="sm"
              variant="outline"
              onClick={() => run('tick', tickScheduler, 'Due jobs were run.')}
              disabled={Boolean(busy)}
              title="Run every due job once, now"
            >
              <Play className="size-3.5" /> Run due now
            </Button>
            <Button size="sm" onClick={() => setShowForm((value) => !value)}>
              <Plus className="size-3.5" /> Saved search
            </Button>
          </div>
        </div>

        {showForm ? (
          <div className="mt-4 border-t border-line pt-4">
            <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
              <label className="block text-[11.5px] font-medium text-muted">
                Name
                <input
                  className={`${INPUT} mt-1`}
                  value={name}
                  onChange={(event) => setName(event.target.value)}
                  placeholder="Weekly perovskite watch"
                />
              </label>
              <label className="block text-[11.5px] font-medium text-muted sm:col-span-2">
                Topic
                <input
                  className={`${INPUT} mt-1`}
                  value={topic}
                  onChange={(event) => setTopic(event.target.value)}
                  placeholder="perovskite solar cell stability"
                />
              </label>
              <label className="block text-[11.5px] font-medium text-muted">
                Repeat every (days)
                <input
                  className={`${INPUT} mt-1`}
                  type="number"
                  min={1}
                  value={days}
                  onChange={(event) => setDays(Number(event.target.value))}
                />
              </label>
            </div>
            <label className="mt-3 flex items-center gap-2 text-[12.5px]">
              <input
                type="checkbox"
                checked={newOnly}
                onChange={(event) => setNewOnly(event.target.checked)}
              />
              New works only (limit to this year and last year)
            </label>
            <div className="mt-3 flex justify-end">
              <Button onClick={submit} disabled={busy === 'create'}>
                <Plus className="size-3.5" /> {busy === 'create' ? 'Creating…' : 'Create saved search'}
              </Button>
            </div>
          </div>
        ) : null}
      </section>

      <section className="card p-4">
        <h2 className="text-[12px] font-semibold uppercase tracking-[0.06em] text-muted">
          Recurring jobs ({ordered.length})
        </h2>
        {ordered.length === 0 ? (
          <div className="mt-3">
            <EmptyState title="No scheduled jobs" body="Default jobs appear after the app starts." />
          </div>
        ) : (
          <ul className="mt-3 divide-y divide-line">
            {ordered.map((job) => {
              const enabled = Boolean(job.enabled)
              const summary = resultSummary(job.last_result)
              return (
                <li key={job.id} className="py-3">
                  <div className="flex flex-wrap items-start gap-3">
                    <div className="min-w-0 flex-1">
                      <div className="flex flex-wrap items-center gap-2">
                        <span className="text-[13px] font-medium text-ink">{jobTitle(job)}</span>
                        <span
                          className={`rounded-sm border px-1.5 py-0.5 text-[10.5px] font-medium ${
                            enabled
                              ? 'border-good-line bg-good-soft text-good'
                              : 'border-line-strong bg-wash text-muted'
                          }`}
                        >
                          {enabled ? 'enabled' : 'paused'}
                        </span>
                        <span className="text-[11px] text-faint">{job.kind}</span>
                      </div>
                      {jobDetail(job) ? (
                        <p className="mt-0.5 text-[11.5px] text-muted">{jobDetail(job)}</p>
                      ) : null}
                      <p className="mt-1 text-[11.5px] text-faint">
                        {enabled ? `Next run ${dateTime(job.next_run_at)}` : 'Will not run'} ·{' '}
                        {job.last_run_at ? `last ran ${timeAgo(job.last_run_at)}` : 'never ran'}
                      </p>
                      {summary ? (
                        <p className="mt-1 break-words font-mono text-[10.5px] text-faint">
                          Last result: {summary}
                        </p>
                      ) : null}
                    </div>
                    <div className="flex flex-wrap items-center gap-1.5">
                      <Button
                        size="sm"
                        variant="outline"
                        disabled={Boolean(busy)}
                        onClick={() =>
                          run(
                            `toggle-${job.id}`,
                            () => patchScheduledJob(job.id, { enabled: !enabled }),
                            enabled ? 'Job paused.' : 'Job enabled.',
                          )
                        }
                      >
                        {enabled ? 'Pause' : 'Enable'}
                      </Button>
                      {job.kind !== 'backup' ? (
                        <label className="flex items-center gap-1 text-[11.5px] text-muted">
                          <input
                            className="field w-[68px] px-2 py-1 text-[12px]"
                            type="number"
                            min={0.01}
                            step={0.25}
                            value={hours[job.id] ?? ''}
                            onChange={(event) =>
                              setHours((previous) => ({
                                ...previous,
                                [job.id]: event.target.value,
                              }))
                            }
                            aria-label="Repeat every N hours"
                          />
                          h
                        </label>
                      ) : null}
                      {job.kind !== 'backup' ? (
                        <Button
                          size="sm"
                          variant="outline"
                          disabled={Boolean(busy)}
                          onClick={() => saveSchedule(job)}
                          title="Save the repeat interval in hours"
                        >
                          <Save className="size-3.5" />
                        </Button>
                      ) : null}
                      {job.kind === 'saved_search' ? (
                        <Button
                          size="sm"
                          variant="ghost"
                          disabled={Boolean(busy)}
                          onClick={() => {
                            if (!window.confirm('Delete this saved search?')) return
                            run(
                              `delete-${job.id}`,
                              () => deleteScheduledJob(job.id),
                              'Saved search deleted.',
                            )
                          }}
                        >
                          <Trash2 className="size-3.5" />
                        </Button>
                      ) : null}
                    </div>
                  </div>
                </li>
              )
            })}
          </ul>
        )}
      </section>
    </div>
  )
}
