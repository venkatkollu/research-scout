import { useCallback, useEffect, useState } from 'react'
import { Activity, ArrowUpRight, Mail, Search, Send, UserCheck } from 'lucide-react'
import { fetchDashboard } from '../api'
import { num, timeAgo, dateTime, EVENT_DOTS, EVENT_LABELS } from '../lib/format'
import { Button, EmptyState } from './ui'
import type { DashboardStats } from '../types'

function Stat({
  label,
  value,
  hint,
  tone = 'ink',
  icon,
}: {
  label: string
  value: string | number
  hint?: string
  tone?: 'ink' | 'good' | 'warn' | 'bad'
  icon?: React.ReactNode
}) {
  const tones = {
    ink: 'text-ink',
    good: 'text-good',
    warn: 'text-warn',
    bad: 'text-bad',
  }
  return (
    <div className="card px-4 py-3">
      <div className="flex items-center gap-1.5 text-[11px] font-semibold uppercase tracking-[0.06em] text-muted">
        {icon}
        {label}
      </div>
      <div className={`num serif mt-1 text-[26px] leading-none ${tones[tone]}`}>{value}</div>
      {hint ? <div className="mt-1 text-[11.5px] leading-snug text-faint">{hint}</div> : null}
    </div>
  )
}

const FUNNEL: [keyof DashboardStats['funnel'], string][] = [
  ['contacts', 'Imported'],
  ['drafted', 'Drafted'],
  ['approved', 'Approved'],
  ['sent', 'Sent'],
  ['replied', 'Replied'],
]

export function DashboardView({ onOpenOutreach }: { onOpenOutreach: () => void }) {
  const [stats, setStats] = useState<DashboardStats | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [reload, setReload] = useState(0)

  const load = useCallback(() => setReload((value) => value + 1), [])

  useEffect(() => {
    let cancelled = false
    fetchDashboard()
      .then((data) => !cancelled && (setStats(data), setError(null)))
      .catch((err) => !cancelled && setError((err as Error).message))
    const timer = window.setInterval(load, 8000)
    return () => {
      cancelled = true
      window.clearInterval(timer)
    }
  }, [reload, load])

  if (error) {
    return (
      <div className="card">
        <EmptyState
          icon={<Activity className="size-6" />}
          title="Could not load the dashboard"
          body={error}
          action={<Button variant="outline" onClick={load}>Try again</Button>}
        />
      </div>
    )
  }

  if (!stats) {
    return (
      <div className="flex items-center justify-center gap-2 py-24 text-[13px] text-muted">
        Loading dashboard…
      </div>
    )
  }

  const funnelMax = Math.max(1, ...FUNNEL.map(([key]) => stats.funnel[key]))
  const withEmail = stats.funnel.contacts

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h1 className="serif text-[22px] leading-snug tracking-[-0.01em] text-ink">
            Outreach dashboard
          </h1>
          <p className="mt-0.5 max-w-2xl text-[13px] leading-relaxed text-muted">
            Every search, every campaign and every reply in one place. Response rate counts
            only people we actually reached — bounces and opt-outs never inflate it.
          </p>
        </div>
        <Button onClick={onOpenOutreach}>
          Open outreach <ArrowUpRight className="size-3.5" />
        </Button>
      </div>

      <div className="grid grid-cols-2 gap-3 md:grid-cols-3 xl:grid-cols-6">
        <Stat
          label="Searches"
          value={num(stats.searches.total)}
          hint={`${num(stats.searches.done)} finished · ${num(stats.searches.running)} running`}
          icon={<Search className="size-3" />}
        />
        <Stat
          label="Researchers"
          value={num(stats.searches.runs_with_results)}
          hint="across runs with saved results"
          icon={<UserCheck className="size-3" />}
        />
        <Stat
          label="Campaigns"
          value={num(stats.campaigns.total)}
          hint={`${num(stats.campaigns.active)} active · ${num(stats.campaigns.draft)} draft`}
        />
        <Stat
          label="Emails sent"
          value={num(stats.sent + stats.followups_sent)}
          hint={`${num(stats.sent)} invitations · ${num(stats.followups_sent)} follow-ups`}
          icon={<Send className="size-3" />}
        />
        <Stat
          label="Replies"
          value={num(stats.replied)}
          tone="good"
          hint={`${num(stats.handed_off)} handed to a person`}
          icon={<Mail className="size-3" />}
        />
        <Stat
          label="Response rate"
          value={`${stats.response_rate}%`}
          tone={stats.response_rate >= 10 ? 'good' : stats.response_rate > 0 ? 'warn' : 'ink'}
          hint={`${num(stats.bounced)} bounced · ${num(stats.opted_out)} opted out`}
        />
      </div>

      <div className="grid gap-3 lg:grid-cols-[minmax(0,1.15fr)_minmax(0,1fr)]">
        <section className="card p-4">
          <h2 className="text-[12px] font-semibold uppercase tracking-[0.06em] text-muted">
            Pipeline
          </h2>
          <p className="mt-0.5 text-[11.5px] text-faint">
            {num(withEmail)} contactable researchers imported from your searches
          </p>

          <div className="mt-4 space-y-2.5">
            {FUNNEL.map(([key, label]) => {
              const value = stats.funnel[key]
              const width = Math.max(value > 0 ? 3 : 0, Math.round((100 * value) / funnelMax))
              return (
                <div key={key}>
                  <div className="mb-1 flex items-baseline justify-between text-[12px]">
                    <span className="text-muted">{label}</span>
                    <span className="num font-medium text-ink">
                      {num(value)}
                      {value > 0 && withEmail ? (
                        <span className="ml-1.5 text-faint">
                          {Math.round((100 * value) / withEmail)}%
                        </span>
                      ) : null}
                    </span>
                  </div>
                  <div className="h-5 overflow-hidden rounded-sm bg-wash">
                    <div
                      className={`h-full rounded-sm transition-all duration-500 ${
                        key === 'replied' ? 'bg-good' : key === 'sent' ? 'bg-accent' : 'bg-accent/60'
                      }`}
                      style={{ width: `${width}%` }}
                    />
                  </div>
                </div>
              )
            })}
          </div>

          <div className="mt-4 grid grid-cols-3 gap-3 border-t border-line pt-3 text-[12px]">
            <div>
              <div className="num text-[17px] font-semibold text-ink">
                {num(stats.drafts_waiting)}
              </div>
              <div className="text-faint">drafts awaiting review</div>
            </div>
            <div>
              <div className="num text-[17px] font-semibold text-ink">
                {num(stats.approved_waiting)}
              </div>
              <div className="text-faint">approved, not sent</div>
            </div>
            <div>
              <div className="num text-[17px] font-semibold text-ink">
                {stats.last_sent_at ? timeAgo(stats.last_sent_at) : '—'}
              </div>
              <div className="text-faint">last send</div>
            </div>
          </div>
        </section>

        <section className="card flex flex-col p-4">
          <h2 className="text-[12px] font-semibold uppercase tracking-[0.06em] text-muted">
            Recent activity
          </h2>
          {stats.recent.length === 0 ? (
            <EmptyState
              icon={<Activity className="size-5" />}
              title="Nothing yet"
              body="Create a campaign from a finished search and its activity will appear here."
            />
          ) : (
            <ul className="mt-3 max-h-[420px] flex-1 space-y-2.5 overflow-y-auto pr-1">
              {stats.recent.slice(0, 25).map((event) => (
                <li key={event.seq} className="flex gap-2.5 text-[12.5px] leading-snug">
                  <span
                    className={`mt-1.5 size-1.5 shrink-0 rounded-full ${
                      EVENT_DOTS[event.kind] ?? 'bg-line-strong'
                    }`}
                  />
                  <span className="min-w-0 flex-1">
                    <span className="text-ink">{event.message}</span>
                    <span className="ml-1.5 whitespace-nowrap text-faint">
                      {EVENT_LABELS[event.kind] ?? event.kind} · {timeAgo(event.ts)}
                    </span>
                  </span>
                </li>
              ))}
            </ul>
          )}
          {stats.last_sent_at ? (
            <p className="mt-3 border-t border-line pt-2 text-[11px] text-faint">
              Last send {dateTime(stats.last_sent_at)}
            </p>
          ) : null}
        </section>
      </div>
    </div>
  )
}
