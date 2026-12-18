import { useCallback, useEffect, useState } from 'react'
import {
  ChevronDown,
  ChevronRight,
  Pause,
  Play,
  Plus,
  RefreshCw,
  Target,
  Trash2,
} from 'lucide-react'
import {
  advanceGoal,
  createGoal,
  deleteGoal,
  fetchGoal,
  fetchGoals,
  pauseGoal,
  resumeGoal,
} from '../api'
import type { Goal, GoalEvent } from '../api'
import { dateTime, timeAgo } from '../lib/format'
import { Button, EmptyState } from './ui'

const STAGES = ['search', 'score', 'enrich', 'draft', 'verify', 'approve', 'send', 'triage']

const LEVEL_HELP: Record<string, string> = {
  L0: 'L0 — draft only. Never sends.',
  L1: 'L1 — human approves batches. Default.',
  L2: 'L2 — auto-sends first emails above the threshold.',
  L3: 'L3 — L2 plus automatic follow-ups. Replies go to a human.',
}

const LEVEL_STYLES: Record<string, string> = {
  L0: 'border-line-strong bg-wash text-muted',
  L1: 'border-info-line bg-accent-soft text-accent',
  L2: 'border-warn-line bg-warn-soft text-warn',
  L3: 'border-bad-line bg-bad-soft text-bad',
}

const INPUT = 'field w-full py-1.5 text-[12.5px]'

function StateChip({ state }: { state: string }) {
  const tone =
    state === 'active'
      ? 'border-good-line bg-good-soft text-good'
      : state === 'paused'
        ? 'border-warn-line bg-warn-soft text-warn'
        : state === 'failed'
          ? 'border-bad-line bg-bad-soft text-bad'
          : 'border-line-strong bg-wash text-muted'
  return (
    <span className={`rounded-sm border px-1.5 py-0.5 text-[10.5px] font-medium ${tone}`}>
      {state}
    </span>
  )
}

/** Autonomous campaign goals: create, inspect stages, pause, resume and advance. */
export function GoalsPanel() {
  const [goals, setGoals] = useState<Goal[]>([])
  const [selected, setSelected] = useState<(Goal & { events: GoalEvent[] }) | null>(null)
  const [showForm, setShowForm] = useState(false)
  const [busy, setBusy] = useState<string | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [flash, setFlash] = useState<string | null>(null)

  const [name, setName] = useState('')
  const [topic, setTopic] = useState('')
  const [journal, setJournal] = useState('')
  const [countries, setCountries] = useState('')
  const [target, setTarget] = useState(50)
  const [dailyCap, setDailyCap] = useState(20)
  const [stopDate, setStopDate] = useState('')
  const [threshold, setThreshold] = useState(0.8)
  const [level, setLevel] = useState('L1')
  const [contactLimit, setContactLimit] = useState(0)

  const load = useCallback(() => {
    fetchGoals()
      .then((data) => {
        setGoals(data.goals)
        setError(null)
      })
      .catch((err) => setError((err as Error).message))
  }, [])

  useEffect(() => {
    load()
  }, [load])

  const openGoal = async (id: string) => {
    if (selected?.id === id) {
      setSelected(null)
      return
    }
    try {
      setSelected(await fetchGoal(id))
    } catch (err) {
      setError((err as Error).message)
    }
  }

  const run = async (label: string, fn: () => Promise<unknown>, done?: string) => {
    setBusy(label)
    setError(null)
    try {
      await fn()
      if (done) setFlash(done)
      load()
      if (selected) {
        try {
          setSelected(await fetchGoal(selected.id))
        } catch {
          /* goal may have been deleted */
        }
      }
    } catch (err) {
      setError((err as Error).message)
    } finally {
      setBusy(null)
    }
  }

  const submit = async () => {
    if (name.trim().length < 1 || topic.trim().length < 3) {
      setError('Add a name and a topic of at least 3 characters.')
      return
    }
    await run(
      'create',
      async () => {
        await createGoal({
          name: name.trim(),
          topic: topic.trim(),
          journal_name: journal.trim(),
          countries: countries
            .split(',')
            .map((code) => code.trim().toUpperCase())
            .filter(Boolean),
          target_invitations: Number(target),
          daily_cap: Number(dailyCap),
          stop_date: stopDate.trim(),
          relevance_threshold: Number(threshold),
          autonomy_level: level,
          contact_limit: Number(contactLimit),
        })
      },
      'Goal created. It will advance through its stages automatically.',
    )
    setShowForm(false)
    setName('')
    setTopic('')
    setJournal('')
    setCountries('')
    setStopDate('')
  }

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
              <Target className="size-3.5" /> Campaign goals
            </h2>
            <p className="mt-1 max-w-[640px] text-[11.5px] leading-relaxed text-faint">
              A goal runs search, scoring, drafting, verification, sending and reply triage in
              order. The safety controls above always apply: dry-run, kill switch, caps, country
              rules and do-not-contact.
            </p>
          </div>
          <div className="flex gap-2">
            <Button size="sm" variant="outline" onClick={load} disabled={Boolean(busy)}>
              <RefreshCw className="size-3.5" /> Refresh
            </Button>
            <Button size="sm" onClick={() => setShowForm((value) => !value)}>
              {showForm ? <ChevronDown className="size-3.5" /> : <Plus className="size-3.5" />}
              {showForm ? 'Close form' : 'New goal'}
            </Button>
          </div>
        </div>

        {showForm ? (
          <div className="mt-4 border-t border-line pt-4">
            <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
              <label className="block text-[11.5px] font-medium text-muted sm:col-span-2">
                Goal name
                <input
                  className={`${INPUT} mt-1`}
                  value={name}
                  onChange={(event) => setName(event.target.value)}
                  placeholder="Perovskite stability invitations"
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
              <label className="block text-[11.5px] font-medium text-muted sm:col-span-2">
                Journal name
                <input
                  className={`${INPUT} mt-1`}
                  value={journal}
                  onChange={(event) => setJournal(event.target.value)}
                  placeholder="Journal of Applied Discovery"
                />
              </label>
              <label className="block text-[11.5px] font-medium text-muted">
                Countries (ISO codes, optional)
                <input
                  className={`${INPUT} mt-1`}
                  value={countries}
                  onChange={(event) => setCountries(event.target.value)}
                  placeholder="US, GB, NL"
                />
              </label>
              <label className="block text-[11.5px] font-medium text-muted">
                Autonomy level
                <select
                  className={`${INPUT} mt-1`}
                  value={level}
                  onChange={(event) => setLevel(event.target.value)}
                >
                  {Object.keys(LEVEL_HELP).map((key) => (
                    <option key={key} value={key}>
                      {key}
                    </option>
                  ))}
                </select>
              </label>
              <label className="block text-[11.5px] font-medium text-muted">
                Target invitations
                <input
                  className={`${INPUT} mt-1`}
                  type="number"
                  min={0}
                  value={target}
                  onChange={(event) => setTarget(Number(event.target.value))}
                />
              </label>
              <label className="block text-[11.5px] font-medium text-muted">
                Daily cap
                <input
                  className={`${INPUT} mt-1`}
                  type="number"
                  min={0}
                  value={dailyCap}
                  onChange={(event) => setDailyCap(Number(event.target.value))}
                />
              </label>
              <label className="block text-[11.5px] font-medium text-muted">
                Relevance threshold (0–1)
                <input
                  className={`${INPUT} mt-1`}
                  type="number"
                  min={0}
                  max={1}
                  step={0.01}
                  value={threshold}
                  onChange={(event) => setThreshold(Number(event.target.value))}
                />
              </label>
              <label className="block text-[11.5px] font-medium text-muted">
                Contact limit (0 = all)
                <input
                  className={`${INPUT} mt-1`}
                  type="number"
                  min={0}
                  value={contactLimit}
                  onChange={(event) => setContactLimit(Number(event.target.value))}
                />
              </label>
              <label className="block text-[11.5px] font-medium text-muted">
                Stop date (optional)
                <input
                  className={`${INPUT} mt-1`}
                  type="date"
                  value={stopDate}
                  onChange={(event) => setStopDate(event.target.value)}
                />
              </label>
            </div>
            <p className="mt-2 text-[11.5px] text-faint">{LEVEL_HELP[level]}</p>
            <div className="mt-3 flex justify-end">
              <Button onClick={submit} disabled={busy === 'create'}>
                <Plus className="size-3.5" /> {busy === 'create' ? 'Creating…' : 'Create goal'}
              </Button>
            </div>
          </div>
        ) : null}
      </section>

      <section className="card p-4">
        <h2 className="text-[12px] font-semibold uppercase tracking-[0.06em] text-muted">
          Goals ({goals.length})
        </h2>
        {goals.length === 0 ? (
          <div className="mt-3">
            <EmptyState
              title="No goals yet"
              body="Create a goal to let Research Scout run a search, draft invitations and send within your limits."
            />
          </div>
        ) : (
          <ul className="mt-3 divide-y divide-line">
            {goals.map((goal) => {
              const isOpen = selected?.id === goal.id
              return (
                <li key={goal.id} className="py-3">
                  <div className="flex flex-wrap items-start gap-3">
                    <button
                      type="button"
                      onClick={() => openGoal(goal.id)}
                      className="flex min-w-0 flex-1 items-start gap-2 text-left"
                      aria-expanded={isOpen}
                    >
                      {isOpen ? (
                        <ChevronDown className="mt-0.5 size-4 shrink-0 text-faint" />
                      ) : (
                        <ChevronRight className="mt-0.5 size-4 shrink-0 text-faint" />
                      )}
                      <span className="min-w-0">
                        <span className="block truncate text-[13px] font-medium text-ink">
                          {goal.name}
                        </span>
                        <span className="mt-0.5 block truncate text-[11.5px] text-muted">
                          {goal.config.topic}
                          {goal.config.journal_name ? ` · ${goal.config.journal_name}` : ''}
                        </span>
                        <span className="mt-1 flex flex-wrap items-center gap-1.5">
                          <span
                            className={`rounded-sm border px-1.5 py-0.5 text-[10.5px] font-medium ${
                              LEVEL_STYLES[goal.autonomy_level] ?? LEVEL_STYLES.L1
                            }`}
                            title={LEVEL_HELP[goal.autonomy_level]}
                          >
                            {goal.autonomy_level}
                          </span>
                          <StateChip state={goal.state} />
                          <span className="text-[11px] text-faint">
                            stage {goal.stage} · target {goal.config.target_invitations} · updated{' '}
                            {timeAgo(goal.updated_at)}
                          </span>
                        </span>
                      </span>
                    </button>
                    <div className="flex flex-wrap gap-1.5">
                      {goal.state === 'active' ? (
                        <Button
                          size="sm"
                          variant="outline"
                          disabled={Boolean(busy)}
                          onClick={() =>
                            run(`advance-${goal.id}`, () => advanceGoal(goal.id, 8), 'Goal advanced.')
                          }
                          title="Run the next stage steps until it waits, needs review or finishes"
                        >
                          <Play className="size-3.5" /> Advance
                        </Button>
                      ) : null}
                      {goal.state === 'active' ? (
                        <Button
                          size="sm"
                          variant="outline"
                          disabled={Boolean(busy)}
                          onClick={() => run(`pause-${goal.id}`, () => pauseGoal(goal.id), 'Goal paused.')}
                        >
                          <Pause className="size-3.5" /> Pause
                        </Button>
                      ) : null}
                      {goal.state === 'paused' ? (
                        <Button
                          size="sm"
                          variant="outline"
                          disabled={Boolean(busy)}
                          onClick={() => run(`resume-${goal.id}`, () => resumeGoal(goal.id), 'Goal resumed.')}
                        >
                          <Play className="size-3.5" /> Resume
                        </Button>
                      ) : null}
                      <Button
                        size="sm"
                        variant="ghost"
                        disabled={Boolean(busy)}
                        onClick={() => {
                          if (!window.confirm(`Delete goal "${goal.name}"? Its campaign stays.`)) return
                          run(
                            `delete-${goal.id}`,
                            async () => {
                              await deleteGoal(goal.id)
                              if (selected?.id === goal.id) setSelected(null)
                            },
                            'Goal deleted.',
                          )
                        }}
                      >
                        <Trash2 className="size-3.5" /> Delete
                      </Button>
                    </div>
                  </div>

                  {goal.last_error ? (
                    <p className="mt-1.5 rounded-sm border border-bad-line bg-bad-soft px-2 py-1 text-[11.5px] text-bad">
                      {goal.last_error}
                    </p>
                  ) : null}

                  {isOpen && selected ? (
                    <div className="mt-3 space-y-3 rounded-sm border border-line bg-paper px-3 py-3">
                      <div>
                        <div className="flex flex-wrap gap-1">
                          {STAGES.map((stage) => {
                            const currentIndex = STAGES.indexOf(goal.stage)
                            const index = STAGES.indexOf(stage)
                            const tone =
                              index < currentIndex
                                ? 'border-good-line bg-good-soft text-good'
                                : index === currentIndex
                                  ? 'border-info-line bg-accent-soft text-accent'
                                  : 'border-line bg-surface text-faint'
                            return (
                              <span
                                key={stage}
                                className={`rounded-sm border px-1.5 py-0.5 text-[10.5px] font-medium ${tone}`}
                              >
                                {stage}
                              </span>
                            )
                          })}
                        </div>
                        <div className="mt-2 grid gap-1.5 text-[11.5px] text-muted sm:grid-cols-2 lg:grid-cols-4">
                          <span>Level: {goal.autonomy_level}</span>
                          <span>Countries: {goal.config.countries.join(', ') || 'any'}</span>
                          <span>Relevance ≥ {goal.config.relevance_threshold}</span>
                          <span>Daily cap: {goal.config.daily_cap}</span>
                          <span>Stop date: {goal.config.stop_date || 'none'}</span>
                          <span>Contact limit: {goal.config.contact_limit || 'all'}</span>
                          <span>Job: {goal.job_id || '—'}</span>
                          <span>Campaign: {goal.campaign_id || '—'}</span>
                        </div>
                      </div>
                      <div>
                        <h3 className="text-[11px] font-semibold uppercase tracking-[0.06em] text-muted">
                          Stage history ({selected.events.length})
                        </h3>
                        {selected.events.length === 0 ? (
                          <p className="mt-1 text-[11.5px] text-faint">No events yet.</p>
                        ) : (
                          <ol className="mt-1.5 space-y-1">
                            {selected.events
                              .slice()
                              .reverse()
                              .slice(0, 20)
                              .map((event) => (
                                <li key={event.seq} className="flex gap-2 text-[11.5px]">
                                  <span className="w-[112px] shrink-0 text-faint">
                                    {dateTime(event.ts)}
                                  </span>
                                  <span className="w-[64px] shrink-0 font-mono text-[10.5px] text-muted">
                                    {event.stage}
                                  </span>
                                  <span className="min-w-0 flex-1 break-words text-ink">
                                    {event.message}
                                  </span>
                                </li>
                              ))}
                          </ol>
                        )}
                      </div>
                    </div>
                  ) : null}
                </li>
              )
            })}
          </ul>
        )}
      </section>
    </div>
  )
}
