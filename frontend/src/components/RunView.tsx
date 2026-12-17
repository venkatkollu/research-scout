import { Fragment, useEffect, useMemo, useRef, useState } from 'react'
import { Check, Circle, Globe, Loader2, TriangleAlert } from 'lucide-react'
import { API, fetchJob } from '../api'
import { STAGE_LABELS, STAGE_ORDER, duration, num } from '../lib/format'
import type { Job, JobEvent } from '../types'
import { Button } from './ui'

/** How much of the visit stream stays in memory and on screen. */
const ACTIVITY_KEEP = 300
const ACTIVITY_TAIL = 40

type Visit = {
  seq: number
  method: string
  host: string
  path: string
  status: number | null
  ms: number | null
  cached: boolean
  error: string
  stage: string
  repeats: number
}

function readVisit(event: JobEvent): Visit {
  const data = event.data ?? {}
  return {
    seq: event.seq,
    method: typeof data.method === 'string' ? data.method : 'GET',
    host: typeof data.host === 'string' ? data.host : '',
    path: typeof data.path === 'string' ? data.path : '',
    status: typeof data.status === 'number' ? data.status : null,
    ms: typeof data.ms === 'number' ? data.ms : null,
    cached: Boolean(data.cached),
    error: typeof data.error === 'string' ? data.error : '',
    stage: typeof data.stage === 'string' ? data.stage : '',
    repeats: 1,
  }
}

/** What two visits have in common when they are the same visit: never the timing. */
function signature(visit: Visit): string {
  const outcomeKey = visit.error ? `error:${visit.error}` : visit.cached ? 'cached' : `${visit.status}`
  return `${visit.stage} ${visit.method} ${visit.host} ${visit.path} ${outcomeKey}`
}

/** One lookup repeated twelve times is one line with a counter, not twelve lines. */
function collapse(rows: Visit[]): Visit[] {
  const out: Visit[] = []
  for (const row of rows) {
    const last = out[out.length - 1]
    if (last && signature(last) === signature(row)) {
      last.repeats += 1
      continue
    }
    out.push(row)
  }
  return out
}

function tone(visit: Visit): string {
  if (visit.error) return 'text-bad'
  if (visit.cached) return 'text-faint'
  if (visit.status === null) return 'text-muted'
  if (visit.status >= 500) return 'text-bad'
  if (visit.status >= 400) return 'text-warn'
  if (visit.status >= 300) return 'text-accent'
  return 'text-good'
}

function outcome(visit: Visit): string {
  if (visit.error) return visit.error
  if (visit.cached) return 'cached'
  if (visit.status === null) return ''
  return `${visit.status}${visit.ms !== null ? ` · ${visit.ms}ms` : ''}`
}

export function RunView({
  jobId,
  onDone,
  onBack,
}: {
  jobId: string
  onDone: (job: Job) => void
  onBack: () => void
}) {
  const [job, setJob] = useState<Job | null>(null)
  const [events, setEvents] = useState<JobEvent[]>([])
  const [activity, setActivity] = useState<JobEvent[]>([])
  const [visits, setVisits] = useState(0)
  const [seconds, setSeconds] = useState(0)
  const finished = useRef(false)
  const feedRef = useRef<HTMLDivElement>(null)

  useEffect(() => {
    let cancelled = false
    const load = async () => {
      try {
        const next = await fetchJob(jobId)
        if (!cancelled) setJob(next)
      } catch {
        /* transient network errors are fine while a run is in flight */
      }
    }
    void load()
    const poll = window.setInterval(load, 1200)
    const clock = window.setInterval(() => setSeconds((value) => value + 1), 1000)
    const source = new EventSource(`${API}/api/jobs/${jobId}/events`)
    source.onmessage = (message) => {
      try {
        const event = JSON.parse(message.data) as JobEvent
        if (event.stage === 'activity') {
          setVisits((total) => total + 1)
          setActivity((current) => {
            const next = current.length >= ACTIVITY_KEEP ? current.slice(1) : current.slice()
            next.push(event)
            return next
          })
          return
        }
        setEvents((current) => (current.some((item) => item.seq === event.seq) ? current : [...current, event]))
      } catch {
        /* ignore malformed frames */
      }
    }
    return () => {
      cancelled = true
      window.clearInterval(poll)
      window.clearInterval(clock)
      source.close()
    }
  }, [jobId])

  useEffect(() => {
    if (!job || finished.current) return
    if (job.status === 'done' || job.status === 'partial') {
      finished.current = true
      const timer = window.setTimeout(() => onDone(job), 650)
      return () => window.clearTimeout(timer)
    }
  }, [job, onDone])

  // The feed follows the newest visit, the way a terminal follows its last line.
  useEffect(() => {
    const element = feedRef.current
    if (element) element.scrollTop = element.scrollHeight
  }, [activity.length])

  const stageIndex = job ? STAGE_ORDER.indexOf(job.stage) : 0
  const failed = job?.status === 'failed'

  const messages = useMemo(() => {
    const map = new Map<string, JobEvent>()
    for (const event of events) map.set(event.stage, event)
    return map
  }, [events])

  const counters = useMemo(() => {
    let harvested = 0
    let unique = 0
    for (const event of events) {
      const data = event.data as Record<string, unknown> | null
      if (event.stage === 'harvesting' && data && Array.isArray(data.sources)) {
        harvested = (data.sources as { returned?: number }[]).reduce((sum, item) => sum + (item.returned ?? 0), 0)
      }
      if (event.stage === 'deduping' && data && typeof data.dedupe === 'object' && data.dedupe) {
        unique = (data.dedupe as { unique?: number }).unique ?? 0
      }
    }
    return { harvested, unique, authors: job?.stats?.authors ?? 0 }
  }, [events, job])

  const tail = useMemo(
    () => collapse(activity.slice(-ACTIVITY_TAIL).map(readVisit)),
    [activity],
  )

  const hostCounts = useMemo(() => {
    const counts = new Map<string, number>()
    for (const event of activity) {
      const host = typeof event.data?.host === 'string' ? event.data.host : ''
      if (host) counts.set(host, (counts.get(host) ?? 0) + 1)
    }
    return [...counts.entries()].sort((a, b) => b[1] - a[1]).slice(0, 4)
  }, [activity])

  // The stage row shows the newest visit *that this stage* made, never a stale one.
  const activeVisit = useMemo(() => {
    const stage = job?.stage ?? ''
    for (let index = tail.length - 1; index >= 0; index -= 1) {
      if (tail[index].stage === stage) return tail[index]
    }
    return null
  }, [tail, job?.stage])

  const progress = job?.progress ?? 4

  return (
    <main className="w-full px-4 py-10 sm:px-6 lg:px-8">
      <p className="text-[11px] font-semibold uppercase tracking-[0.08em] text-muted">Run in progress</p>
      <h1 className="serif mt-1.5 text-[22px] font-normal tracking-[-0.01em] text-ink">
        {job?.topic ?? 'Working…'}
      </h1>

      <div className="mt-7">
        <div className="h-1 w-full overflow-hidden rounded-full bg-line">
          <div
            className="h-full rounded-full bg-accent transition-all duration-500"
            style={{ width: `${Math.max(4, progress)}%` }}
          />
        </div>
        <div className="mt-2 flex items-center justify-between text-[11px] text-muted">
          <span className="num">{Math.round(progress)}%</span>
          <span className="num">
            {seconds}s elapsed{job?.stats ? ` · ${duration(job.stats.duration_ms)} total` : ''}
          </span>
        </div>
      </div>

      <ol className="card mt-6 divide-y divide-line overflow-hidden">
        {STAGE_ORDER.map((stage, index) => {
          const state =
            failed && index === stageIndex
              ? 'failed'
              : index < stageIndex || job?.status === 'done' || job?.status === 'partial'
                ? 'done'
                : index === stageIndex
                  ? 'active'
                  : 'idle'
          const event = messages.get(stage)
          return (
            <li key={stage} className={`flex items-start gap-3 px-4 py-2.5 ${state === 'active' ? 'bg-wash' : ''}`}>
              <span className="mt-0.5 flex size-4 shrink-0 items-center justify-center">
                {state === 'done' ? (
                  <Check className="size-4 text-good" />
                ) : state === 'active' ? (
                  <Loader2 className="size-4 animate-spin text-accent" />
                ) : state === 'failed' ? (
                  <TriangleAlert className="size-4 text-bad" />
                ) : (
                  <Circle className="size-3 text-line-strong" />
                )}
              </span>
              <div className="min-w-0 flex-1">
                <div className={`text-[13px] ${state === 'idle' ? 'text-faint' : 'text-ink'}`}>
                  {STAGE_LABELS[stage] ?? stage}
                </div>
                {event ? <div className="mt-0.5 truncate text-[12px] text-muted">{event.message}</div> : null}
                {state === 'active' && activeVisit ? (
                  <div className="mt-0.5 truncate font-mono text-[11px] text-accent" title={activeVisit.host + activeVisit.path}>
                    → {activeVisit.host}
                    {activeVisit.path}
                  </div>
                ) : null}
              </div>
            </li>
          )
        })}
      </ol>

      {activity.length ? (
        <section className="card mt-4 overflow-hidden">
          <header className="flex flex-wrap items-center justify-between gap-x-3 gap-y-2 border-b border-line px-4 py-2.5">
            <div className="flex shrink-0 items-center gap-2 whitespace-nowrap">
              <Globe className="size-3.5 shrink-0 text-accent" />
              <span className="text-[12.5px] font-medium text-ink">Visiting resources</span>
              <span className="num text-[11px] text-muted">
                {num(visits)} {visits === 1 ? 'request' : 'requests'}
              </span>
            </div>
            <div className="flex min-w-0 flex-wrap justify-end gap-1.5">
              {hostCounts.slice(0, 5).map(([host, count]) => (
                <span
                  key={host}
                  title={`${count} ${count === 1 ? 'request' : 'requests'} to ${host}`}
                  className="rounded-sm border border-line bg-wash px-1.5 py-0.5 font-mono text-[10px] text-muted"
                >
                  {host} <span className="num text-faint">{count}</span>
                </span>
              ))}
            </div>
          </header>

          <div
            ref={feedRef}
            className="max-h-[240px] min-h-[76px] overflow-y-auto px-4 py-2.5 font-mono text-[11px] leading-[1.75]"
          >
            {tail.map((visit, index) => {
              const previous = index > 0 ? tail[index - 1].stage : null
              const showStage = index === 0 || visit.stage !== previous
              const label = visit.stage ? STAGE_LABELS[visit.stage] ?? visit.stage : ''
              const text = outcome(visit)
              return (
                <Fragment key={visit.seq}>
                  {showStage && label ? (
                    <div className="mt-1 mb-0.5 flex items-center gap-2 first:mt-0">
                      <span className="shrink-0 text-[9.5px] font-semibold uppercase tracking-[0.08em] text-faint">
                        {label}
                      </span>
                      <span className="h-px flex-1 bg-line" />
                    </div>
                  ) : null}
                  <div
                    className="flex items-center gap-2"
                    title={`${visit.method} https://${visit.host}${visit.path}${text ? ` — ${text}` : ''}${visit.repeats > 1 ? ` (×${visit.repeats})` : ''}`}
                  >
                    <span className="w-[38px] shrink-0 text-faint">{visit.method}</span>
                    <span className="max-w-[38%] shrink-0 truncate text-ink">{visit.host}</span>
                    <span className="min-w-0 flex-1 truncate text-muted">{visit.path}</span>
                    {visit.repeats > 1 ? (
                      <span
                        title={`${visit.repeats} identical requests`}
                        className="shrink-0 rounded-sm border border-line px-1 text-[10px] text-faint"
                      >
                        ×{visit.repeats}
                      </span>
                    ) : null}
                    <span className={`shrink-0 ${tone(visit)}`}>{text}</span>
                  </div>
                </Fragment>
              )
            })}
          </div>
        </section>
      ) : null}

      <div className="card mt-4 grid grid-cols-3 divide-x divide-line">
        <div className="px-4 py-3">
          <div className="num text-[18px] font-semibold text-ink">{num(counters.harvested)}</div>
          <div className="text-[11px] uppercase tracking-[0.06em] text-muted">records</div>
        </div>
        <div className="px-4 py-3">
          <div className="num text-[18px] font-semibold text-ink">{num(counters.unique)}</div>
          <div className="text-[11px] uppercase tracking-[0.06em] text-muted">unique works</div>
        </div>
        <div className="px-4 py-3">
          <div className="num text-[18px] font-semibold text-ink">{num(counters.authors)}</div>
          <div className="text-[11px] uppercase tracking-[0.06em] text-muted">researchers</div>
        </div>
      </div>

      {failed ? (
        <div className="mt-5 rounded-sm border border-bad-line bg-bad-soft p-4">
          <p className="text-[13px] font-semibold text-bad">The run could not finish</p>
          <p className="mt-1 text-[13px] leading-relaxed text-bad/80">{job?.error}</p>
          <div className="mt-3">
            <Button variant="outline" size="sm" onClick={onBack}>
              Back to search
            </Button>
          </div>
        </div>
      ) : null}

      {events.length ? (
        <details className="mt-6">
          <summary className="cursor-pointer text-[12px] text-muted hover:text-ink">
            Event log ({events.length})
          </summary>
          <div className="mt-3 space-y-1 rounded-sm border border-line bg-surface p-3 font-mono text-[11px] leading-relaxed text-muted">
            {events.map((event) => (
              <div key={event.seq} className="flex gap-3">
                <span className="shrink-0 text-faint">{new Date(event.ts * 1000).toLocaleTimeString()}</span>
                <span className="shrink-0 text-accent/70">{event.stage}</span>
                <span className="text-ink-soft">{event.message}</span>
              </div>
            ))}
          </div>
        </details>
      ) : null}
    </main>
  )
}
