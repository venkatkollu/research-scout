import { useCallback, useEffect, useState } from 'react'
import {
  ArrowUpRight,
  Clock,
  FileText,
  LayoutDashboard,
  Menu,
  Plus,
  Search,
  Send,
  Settings as SettingsIcon,
  X,
} from 'lucide-react'
import { createJob, fetchAccount, fetchHistory, fetchJob, logoutAccount } from './api'
import { CampaignDetail } from './components/CampaignDetail'
import { LoginGate } from './components/LoginGate'
import { CampaignsView } from './components/CampaignsView'
import { DashboardView } from './components/DashboardView'
import { ProviderDots } from './components/ProviderDots'
import { QuickStart } from './components/QuickStart'
import { ResultsView } from './components/ResultsView'
import { RunView } from './components/RunView'
import { SearchForm } from './components/SearchForm'
import { SettingsView } from './components/SettingsView'
import { TemplatesView } from './components/TemplatesView'
import { num, timeAgo } from './lib/format'
import type { AccountState, Job, JobRequest } from './types'

type Screen = 'home' | 'run' | 'results' | 'dashboard' | 'outreach' | 'templates' | 'settings'

const MAIN_NAV: [Screen, string, typeof Search][] = [
  ['home', 'Search', Search],
  ['dashboard', 'Dashboard', LayoutDashboard],
  ['outreach', 'Outreach', Send],
]

const STATUS_DOT: Record<Job['status'], string> = {
  done: 'bg-good',
  partial: 'bg-warn',
  failed: 'bg-bad',
  running: 'bg-accent',
  queued: 'bg-line-strong',
}

const STATUS_TEXT: Record<Job['status'], string> = {
  done: 'done',
  partial: 'partial',
  failed: 'failed',
  running: 'running',
  queued: 'queued',
}

export default function App() {
  const [screen, setScreen] = useState<Screen>('home')
  const [jobId, setJobId] = useState<string | null>(null)
  const [campaignId, setCampaignId] = useState<string | null>(null)
  const [prefill, setPrefill] = useState<{ jobId: string; nonce: number } | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const [history, setHistory] = useState<Job[]>([])
  const [historyKey, setHistoryKey] = useState(0)
  const [account, setAccount] = useState<AccountState | null>(null)
  const [accountReady, setAccountReady] = useState(false)
  const [showGate, setShowGate] = useState(false)
  const [sidebarOpen, setSidebarOpen] = useState(false)
  const [savedNotice, setSavedNotice] = useState<string | null>(null)
  const [refreshing, setRefreshing] = useState<{ sourceId: string; refreshId: string } | null>(null)

  useEffect(() => {
    fetchAccount()
      .then((state) => setAccount(state))
      .catch(() => setAccount({ signed_in: false, skipped: true, user: null }))
      .finally(() => setAccountReady(true))
  }, [])

  const signOut = async () => {
    try {
      setAccount(await logoutAccount())
      setShowGate(false)
    } catch {
      /* keep the current account */
    }
  }

  // A run is shareable/reloadable via ?job=<id>.
  useEffect(() => {
    const id = new URLSearchParams(window.location.search).get('job')
    if (!id) return
    setJobId(id)
    fetchJob(id)
      .then((job) => setScreen(job.status === 'done' || job.status === 'partial' ? 'results' : 'run'))
      .catch(() => setScreen('home'))
  }, [])

  useEffect(() => {
    let cancelled = false
    fetchHistory()
      .then((response) => !cancelled && setHistory(response.jobs))
      .catch(() => undefined)
    return () => {
      cancelled = true
    }
  }, [historyKey])

  const start = async (payload: JobRequest) => {
    setError(null)
    setBusy(true)
    try {
      const result = await createJob(payload)
      setJobId(result.id)
      setRefreshing(null)
      if (result.cached) {
        setScreen('results')
        if (result.stale && result.refresh_id) {
          setSavedNotice(
            `Showing saved results from ${timeAgo(result.finished_at ?? 0)}. Refreshing in the background…`,
          )
          setRefreshing({ sourceId: result.id, refreshId: result.refresh_id })
        } else {
          setSavedNotice(
            `Showing saved results from ${timeAgo(result.finished_at ?? 0)} — same search, no new run.`,
          )
        }
      } else {
        setSavedNotice(null)
        setScreen('run')
      }
      window.history.replaceState(null, '', `?job=${result.id}`)
      setHistoryKey((value) => value + 1)
    } catch (err) {
      setError((err as Error).message)
    } finally {
      setBusy(false)
    }
  }

  // A stale saved result opens at once; when its background refresh finishes, swap
  // the view to the fresh run.
  useEffect(() => {
    if (!refreshing) return
    let cancelled = false
    const check = async () => {
      try {
        const next = await fetchJob(refreshing.refreshId)
        if (cancelled) return
        if (next.status === 'done' || next.status === 'partial') {
          const onSource = jobId === refreshing.sourceId
          setRefreshing(null)
          setHistoryKey((value) => value + 1)
          if (onSource) {
            setSavedNotice('Results refreshed just now.')
            setJobId(refreshing.refreshId)
            setScreen('results')
            window.history.replaceState(null, '', `?job=${refreshing.refreshId}`)
          }
        } else if (next.status === 'failed') {
          setRefreshing(null)
          if (jobId === refreshing.sourceId) {
            setSavedNotice('Showing saved results. A background refresh did not complete.')
          }
        }
      } catch {
        /* transient network error; try again on the next tick */
      }
    }
    void check()
    const timer = window.setInterval(check, 3000)
    return () => {
      cancelled = true
      window.clearInterval(timer)
    }
  }, [refreshing, jobId])

  const openRun = useCallback((job: Job) => {
    setJobId(job.id)
    setSavedNotice(null)
    setRefreshing(null)
    setScreen(job.status === 'done' || job.status === 'partial' ? 'results' : 'run')
    window.history.replaceState(null, '', `?job=${job.id}`)
  }, [])

  const home = useCallback(() => {
    setScreen('home')
    setJobId(null)
    setCampaignId(null)
    setSavedNotice(null)
    setRefreshing(null)
    setHistoryKey((value) => value + 1)
    window.history.replaceState(null, '', window.location.pathname)
  }, [])

  const go = (target: Screen) => {
    setSidebarOpen(false)
    if (target === 'home') {
      home()
      return
    }
    setScreen(target)
    if (target !== 'outreach') setCampaignId(null)
    if (target !== 'run' && target !== 'results') {
      window.history.replaceState(null, '', window.location.pathname)
    }
  }

  const startOutreach = () => {
    if (!jobId) return
    setCampaignId(null)
    // A fresh nonce reopens the create form even if it was dismissed earlier.
    setPrefill({ jobId, nonce: Date.now() })
    setScreen('outreach')
    window.history.replaceState(null, '', window.location.pathname)
  }

  const navActive = (key: Screen) =>
    key === 'home'
      ? screen === 'home' || screen === 'run' || screen === 'results'
      : screen === key

  if (!accountReady) {
    return (
      <div className="flex min-h-screen items-center justify-center bg-paper text-[13px] text-muted">
        Loading…
      </div>
    )
  }

  const gateOpen = showGate || !account || (!account.signed_in && !account.skipped)
  if (gateOpen) {
    return (
      <LoginGate
        onDone={(state) => {
          setAccount(state)
          setShowGate(false)
        }}
        onSkip={(state) => {
          setAccount(state)
          setShowGate(false)
        }}
      />
    )
  }

  const user = account?.signed_in ? account.user : null

  const sidebarBody = (onNavigate?: () => void) => (
    <div className="flex h-full flex-col">
      <div className="flex items-center justify-between gap-2 px-4 pb-3 pt-4">
        <button
          onClick={() => {
            go('home')
            onNavigate?.()
          }}
          className="group flex min-w-0 items-center gap-2.5 text-left"
        >
          <span
            aria-hidden="true"
            className="grid size-7 shrink-0 place-items-center rounded-sm border-[1.5px] border-accent text-[11px] font-bold leading-none tracking-[0.04em] text-accent"
          >
            RS
          </span>
          <span className="min-w-0">
            <span className="serif block truncate text-[17px] tracking-[-0.01em] text-ink">
              Research Scout
            </span>
            <span className="block truncate text-[10px] uppercase tracking-[0.06em] text-faint">
              Topic discovery
            </span>
          </span>
        </button>
        {onNavigate ? (
          <button
            onClick={onNavigate}
            aria-label="Close menu"
            className="rounded-sm p-1.5 text-muted transition hover:bg-wash hover:text-ink"
          >
            <X className="size-4" />
          </button>
        ) : null}
      </div>

      <div className="px-3 pb-3">
        <button
          onClick={() => {
            go('home')
            onNavigate?.()
          }}
          className="btn w-full justify-start"
        >
          <Plus className="size-4" /> New search
        </button>
      </div>

      <nav className="flex-1 space-y-0.5 overflow-y-auto px-3 py-1" aria-label="Sections">
        {MAIN_NAV.map(([key, label, Icon]) => (
          <button
            key={key}
            onClick={() => {
              go(key)
              onNavigate?.()
            }}
            title={label}
            aria-current={navActive(key) ? 'page' : undefined}
            className={`flex w-full items-center gap-2.5 rounded-md px-2.5 py-2 text-left text-[13px] transition ${
              navActive(key)
                ? 'bg-accent-soft font-medium text-accent'
                : 'text-ink-soft hover:bg-wash hover:text-ink'
            }`}
          >
            <Icon className="size-4 shrink-0" />
            <span>{label}</span>
          </button>
        ))}
      </nav>

      <div className="space-y-2 border-t border-line px-3 py-3">
        <button
          onClick={() => {
            go('templates')
            onNavigate?.()
          }}
          title="Email templates"
          aria-current={screen === 'templates' ? 'page' : undefined}
          className={`flex w-full items-center gap-2.5 rounded-md px-2.5 py-2 text-left text-[13px] transition ${
            screen === 'templates'
              ? 'bg-accent-soft font-medium text-accent'
              : 'text-ink-soft hover:bg-wash hover:text-ink'
          }`}
        >
          <FileText className="size-4 shrink-0" />
          <span>Templates</span>
        </button>

        <button
          onClick={() => {
            go('settings')
            onNavigate?.()
          }}
          title="Settings"
          aria-current={screen === 'settings' ? 'page' : undefined}
          className={`flex w-full items-center gap-2.5 rounded-md px-2.5 py-2 text-left text-[13px] transition ${
            screen === 'settings'
              ? 'bg-accent-soft font-medium text-accent'
              : 'text-ink-soft hover:bg-wash hover:text-ink'
          }`}
        >
          <SettingsIcon className="size-4 shrink-0" />
          <span>Settings</span>
        </button>

        {user ? (
          <div className="flex items-center gap-2 rounded-md px-2 py-1.5">
            {user.picture ? (
              <img
                src={user.picture}
                alt=""
                referrerPolicy="no-referrer"
                className="size-6 shrink-0 rounded-full border border-line"
              />
            ) : (
              <span className="grid size-6 shrink-0 place-items-center rounded-full bg-accent-soft text-[10px] font-semibold text-accent">
                {(user.name || user.email || '?').slice(0, 1).toUpperCase()}
              </span>
            )}
            <span className="min-w-0 flex-1 truncate text-[11.5px] text-muted" title={user.email}>
              {user.email}
            </span>
            <button
              type="button"
              onClick={signOut}
              title="Sign out of Google"
              className="shrink-0 text-[11px] text-faint transition hover:text-ink"
            >
              Sign out
            </button>
          </div>
        ) : (
          <button
            type="button"
            onClick={() => setShowGate(true)}
            className="flex w-full items-center justify-center rounded-md border border-line-strong bg-surface px-2.5 py-1.5 text-[12px] font-medium text-ink transition hover:bg-wash"
          >
            Sign in
          </button>
        )}

        <ProviderDots />
      </div>
    </div>
  )

  return (
    <div className="flex min-h-screen bg-paper text-ink">
      {/* Desktop sidebar */}
      <aside className="sticky top-0 hidden h-screen w-[232px] shrink-0 border-r border-line bg-surface lg:block">
        {sidebarBody()}
      </aside>

      {/* Mobile sidebar */}
      {sidebarOpen ? (
        <div className="fixed inset-0 z-[70] flex lg:hidden">
          <button
            aria-label="Close menu"
            onClick={() => setSidebarOpen(false)}
            className="absolute inset-0 bg-ink/35 backdrop-blur-[1px]"
          />
          <aside className="slide-in relative h-full w-[260px] max-w-[85vw] border-r border-line bg-surface">
            {sidebarBody(() => setSidebarOpen(false))}
          </aside>
        </div>
      ) : null}

      <div className="flex min-w-0 flex-1 flex-col">
        {/* Mobile top bar */}
        <div className="sticky top-0 z-40 flex h-12 items-center gap-2.5 border-b border-line bg-surface px-3 lg:hidden">
          <button
            type="button"
            onClick={() => setSidebarOpen(true)}
            aria-label="Open menu"
            className="rounded-sm p-1.5 text-muted transition hover:bg-wash hover:text-ink"
          >
            <Menu className="size-4.5" />
          </button>
          <span
            aria-hidden="true"
            className="grid size-6 place-items-center rounded-sm border-[1.5px] border-accent text-[10px] font-bold leading-none tracking-[0.04em] text-accent"
          >
            RS
          </span>
          <span className="serif truncate text-[15px] tracking-[-0.01em] text-ink">
            Research Scout
          </span>
        </div>

        <div className="flex-1">
          {screen === 'home' ? (
            <main className="w-full px-4 py-7 sm:px-6 lg:px-8">
              <div className="mb-4">
                <h1 className="serif text-[22px] font-normal leading-snug tracking-[-0.01em] text-ink">
                  Find the people behind a topic.
                </h1>
                <p className="mt-1 max-w-2xl text-[13px] leading-relaxed text-muted">
                  One query across free scholarly databases. Every researcher comes with their papers,
                  institution, institution country and any published email — each field traceable,
                  nothing inferred from a name.
                </p>
              </div>

              <SearchForm onSubmit={start} busy={busy} error={error} />

              <QuickStart
                history={history}
                onOpenJob={openRun}
                onOpenSettings={() => go('settings')}
                onOpenOutreach={() => go('outreach')}
                onFocusTopic={() => {
                  const input = document.getElementById('topic-input')
                  input?.scrollIntoView({ behavior: 'smooth', block: 'center' })
                  input?.focus()
                }}
              />

              {history.length ? (
                <section className="mt-6">
                  <div className="mb-2 flex items-center gap-1.5 text-[11px] font-semibold uppercase tracking-[0.06em] text-muted">
                    <Clock className="size-3.5" /> Recent runs
                  </div>
                  <div className="card divide-y divide-line overflow-hidden">
                    {history.map((job) => (
                      <button
                        key={job.id}
                        onClick={() => openRun(job)}
                        className="flex w-full items-center gap-3 px-4 py-2.5 text-left transition hover:bg-wash"
                      >
                        <span className={`size-1.5 shrink-0 rounded-full ${STATUS_DOT[job.status]}`} />
                        <span className="min-w-0 flex-1">
                          <span className="block truncate text-[13px] text-ink">{job.topic}</span>
                          <span className="num block text-[11px] text-faint">
                            {timeAgo(job.created_at)} · {STATUS_TEXT[job.status]}
                            {job.stats
                              ? ` · ${num(job.stats.authors)} researchers · ${num(job.stats.works)} works`
                              : ''}
                          </span>
                        </span>
                        <ArrowUpRight className="size-3.5 text-line-strong" />
                      </button>
                    ))}
                  </div>
                </section>
              ) : null}
            </main>
          ) : screen === 'run' && jobId ? (
            <RunView jobId={jobId} onDone={() => setScreen('results')} onBack={home} />
          ) : screen === 'results' && jobId ? (
            <ResultsView
              jobId={jobId}
              onNewSearch={home}
              onStartOutreach={startOutreach}
              savedNotice={savedNotice}
            />
          ) : screen === 'dashboard' ? (
            <main className="w-full px-4 py-7 sm:px-6 lg:px-8">
              <DashboardView onOpenOutreach={() => go('outreach')} />
            </main>
          ) : screen === 'outreach' ? (
            <main className="w-full px-4 py-7 sm:px-6 lg:px-8">
              {campaignId ? (
                <CampaignDetail
                  campaignId={campaignId}
                  onBack={() => setCampaignId(null)}
                  onOpenSettings={() => go('settings')}
                />
              ) : (
                <CampaignsView
                  onOpen={setCampaignId}
                  onNewSearch={home}
                  prefill={prefill}
                />
              )}
            </main>
          ) : screen === 'templates' ? (
            <TemplatesView onOpenSettings={() => go('settings')} />
          ) : screen === 'settings' ? (
            <main className="w-full px-4 py-7 sm:px-6 lg:px-8">
              <SettingsView />
            </main>
          ) : null}
        </div>

        <footer className="w-full border-t border-line px-4 py-5 text-[11.5px] leading-relaxed text-faint sm:px-6 lg:px-8">
          <div className="flex flex-wrap justify-between gap-3">
            <p className="max-w-[1100px]">
              Country means the country of a researcher's institution, not their nationality. Unresolved
              fields stay blank rather than guessed. Metadata from OpenAlex (CC0), Crossref, PubMed, Europe
              PMC, DOAJ, HAL, Semantic Scholar and arXiv — thank you to arXiv for use of its open access
              interoperability.
            </p>
            <p className="whitespace-nowrap">No API keys required · results cached on disk</p>
          </div>
        </footer>
      </div>
    </div>
  )
}
