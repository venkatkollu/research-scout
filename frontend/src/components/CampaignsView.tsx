import { useCallback, useEffect, useState } from 'react'
import { ArrowUpRight, Mail, Plus, Send, Trash2, X } from 'lucide-react'
import { createCampaign, deleteCampaign, fetchCampaigns, fetchHistory } from '../api'
import {
  CAMPAIGN_STATUS_LABELS,
  CONTACT_STATUS_STYLES,
  CONTACT_STATUS_LABELS,
  num,
  timeAgo,
} from '../lib/format'
import { Button, EmptyState } from './ui'
import type { Campaign, Job } from '../types'

function Chip({ status, count }: { status: string; count: number }) {
  if (!count) return null
  return (
    <span
      className={`inline-flex items-center gap-1 rounded-sm border px-1.5 py-0.5 text-[10.5px] font-medium ${CONTACT_STATUS_STYLES[status] ?? 'border-line text-faint'}`}
    >
      {count} {CONTACT_STATUS_LABELS[status] ?? status}
    </span>
  )
}

function NewCampaignForm({
  jobs,
  onCreated,
  onClose,
  initialJobId,
}: {
  jobs: Job[]
  onCreated: (campaign: Campaign) => void
  onClose: () => void
  initialJobId?: string
}) {
  const ready = jobs.filter((job) => job.status === 'done' || job.status === 'partial')
  // The list arrives after mount, so the choice is derived until the user
  // overrides it — otherwise the select would stay stuck on an empty value.
  const [override, setOverride] = useState<string | null>(null)
  const jobId =
    override ??
    (ready.some((job) => job.id === initialJobId) ? initialJobId : ready[0]?.id) ??
    ''
  const [name, setName] = useState('')
  const [limit, setLimit] = useState(200)
  const [minCitations, setMinCitations] = useState(0)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)

  const submit = async () => {
    setError(null)
    setBusy(true)
    try {
      const campaign = await createCampaign({
        job_id: jobId,
        name: name.trim() || 'Untitled campaign',
        limit,
        min_citations: minCitations,
      })
      onCreated(campaign)
    } catch (err) {
      setError((err as Error).message)
    } finally {
      setBusy(false)
    }
  }

  if (!ready.length) {
    return (
      <div className="card">
        <EmptyState
          icon={<Mail className="size-6" />}
          title="No finished search yet"
          body={
            "Run a search first — a campaign is built from a finished run's researchers " +
            'who published an email address.'
          }
          action={<Button variant="outline" onClick={onClose}>Close</Button>}
        />
      </div>
    )
  }

  return (
    <div className="card p-4">
      <div className="flex items-center justify-between">
        <h2 className="serif text-[17px] text-ink">New outreach campaign</h2>
        <button onClick={onClose} className="btn btn-ghost btn-sm" aria-label="Close">
          <X className="size-3.5" />
        </button>
      </div>

      <div className="mt-3 grid gap-3 sm:grid-cols-2">
        <label className="block">
          <span className="mb-1 block text-[11.5px] font-medium text-muted">From search</span>
          <select
            value={jobId}
            onChange={(event) => setOverride(event.target.value)}
            className="field w-full"
          >
            {ready.map((job) => (
              <option key={job.id} value={job.id}>
                {job.topic} · {job.stats ? `${num(job.stats.authors)} researchers` : job.status}
              </option>
            ))}
          </select>
        </label>

        <label className="block">
          <span className="mb-1 block text-[11.5px] font-medium text-muted">Campaign name</span>
          <input
            value={name}
            onChange={(event) => setName(event.target.value)}
            placeholder="Spring 2026 invitations"
            className="field w-full"
          />
        </label>

        <label className="block">
          <span className="mb-1 block text-[11.5px] font-medium text-muted">
            Import limit <span className="text-faint">(0 = everyone with an email)</span>
          </span>
          <input
            type="number"
            min={0}
            value={limit}
            onChange={(event) => setLimit(Math.max(0, Number(event.target.value)))}
            className="field w-full"
          />
        </label>

        <label className="block">
          <span className="mb-1 block text-[11.5px] font-medium text-muted">
            Minimum citations <span className="text-faint">(0 = no floor)</span>
          </span>
          <input
            type="number"
            min={0}
            value={minCitations}
            onChange={(event) => setMinCitations(Math.max(0, Number(event.target.value)))}
            className="field w-full"
          />
        </label>
      </div>

      <p className="mt-3 text-[11.5px] leading-relaxed text-faint">
        Only researchers with a <strong>published</strong> email address are imported, most
        cited first. Nothing is sent until you review and approve each draft.
      </p>

      {error ? <p className="mt-2 text-[12px] text-bad">{error}</p> : null}

      <div className="mt-3 flex justify-end gap-2">
        <Button variant="ghost" onClick={onClose}>Cancel</Button>
        <Button onClick={submit} disabled={busy || !jobId}>
          {busy ? 'Creating…' : 'Create campaign'}
        </Button>
      </div>
    </div>
  )
}

export function CampaignsView({
  onOpen,
  onNewSearch,
  prefill,
}: {
  onOpen: (id: string) => void
  onNewSearch: () => void
  /** "Start outreach" from a finished run opens the form with that run selected. */
  prefill?: { jobId: string; nonce: number } | null
}) {
  const [campaigns, setCampaigns] = useState<Campaign[]>([])
  const [jobs, setJobs] = useState<Job[]>([])
  const [jobsLoaded, setJobsLoaded] = useState(false)
  const [creating, setCreating] = useState(Boolean(prefill))
  const [error, setError] = useState<string | null>(null)
  const [loading, setLoading] = useState(true)

  useEffect(() => {
    if (prefill) setCreating(true)
  }, [prefill])

  const load = useCallback(() => {
    fetchCampaigns()
      .then((data) => {
        setCampaigns(data.campaigns)
        setError(null)
      })
      .catch((err) => setError((err as Error).message))
      .finally(() => setLoading(false))
  }, [])

  useEffect(() => {
    load()
    fetchHistory()
      .then((data) => setJobs(data.jobs))
      .catch(() => undefined)
      .finally(() => setJobsLoaded(true))
    const timer = window.setInterval(load, 6000)
    return () => window.clearInterval(timer)
  }, [load])

  const remove = async (campaign: Campaign) => {
    if (!window.confirm(`Delete “${campaign.name}” and its contacts? This cannot be undone.`)) return
    try {
      await deleteCampaign(campaign.id)
      setCampaigns((rows) => rows.filter((row) => row.id !== campaign.id))
    } catch (err) {
      setError((err as Error).message)
    }
  }

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h1 className="serif text-[22px] leading-snug tracking-[-0.01em] text-ink">
            Outreach campaigns
          </h1>
          <p className="mt-0.5 max-w-2xl text-[13px] leading-relaxed text-muted">
            A campaign turns one finished search into a reviewed, rate-limited mail sequence
            with reply tracking and follow-ups.
          </p>
        </div>
        <div className="flex gap-2">
          <Button variant="outline" onClick={onNewSearch}>New search</Button>
          <Button onClick={() => setCreating(true)}>
            <Plus className="size-3.5" /> New campaign
          </Button>
        </div>
      </div>

      {creating ? (
        jobsLoaded ? (
          <NewCampaignForm
            jobs={jobs}
            initialJobId={prefill?.jobId}
            onClose={() => setCreating(false)}
            onCreated={(campaign) => {
              setCreating(false)
              onOpen(campaign.id)
            }}
          />
        ) : (
          <div className="card px-4 py-6 text-center text-[13px] text-muted">
            Loading your searches…
          </div>
        )
      ) : null}

      {error ? (
        <div className="card border-bad/40 px-4 py-3 text-[12.5px] text-bad">{error}</div>
      ) : null}

      {loading ? (
        <div className="flex items-center justify-center gap-2 py-24 text-[13px] text-muted">
          Loading campaigns…
        </div>
      ) : !campaigns.length && !creating ? (
        <div className="card">
          <EmptyState
            icon={<Send className="size-6" />}
            title="No campaigns yet"
            body={
              'Finish a search, then create a campaign to draft, review and send ' +
              'tailored invitations to the researchers it found.'
            }
            action={<Button onClick={() => setCreating(true)}>Create the first one</Button>}
          />
        </div>
      ) : (
        <div className="card divide-y divide-line overflow-hidden">
          {campaigns.map((campaign) => {
            const stats = campaign.stats
            return (
              <div key={campaign.id} className="flex flex-wrap items-center gap-3 px-4 py-3">
                <button
                  onClick={() => onOpen(campaign.id)}
                  className="group min-w-[240px] flex-1 text-left"
                >
                  <span className="flex items-center gap-2">
                    <span
                      className={`rounded-sm border px-1.5 py-px text-[10px] font-semibold uppercase tracking-[0.04em] ${
                        campaign.status === 'active'
                          ? 'border-good-line bg-good-soft text-good'
                          : campaign.status === 'paused'
                            ? 'border-warn-line bg-warn-soft text-warn'
                            : 'border-line-strong bg-paper text-muted'
                      }`}
                    >
                      {CAMPAIGN_STATUS_LABELS[campaign.status] ?? campaign.status}
                    </span>
                    <span className="truncate text-[14px] font-medium text-ink group-hover:text-accent">
                      {campaign.name}
                    </span>
                  </span>
                  <span className="mt-0.5 block truncate text-[11.5px] text-faint">
                    {campaign.job_topic || 'unknown search'} · created {timeAgo(campaign.created_at)}
                    {stats?.last_sent_at ? ` · last send ${timeAgo(stats.last_sent_at)}` : ''}
                  </span>
                </button>

                <div className="flex flex-wrap items-center gap-1.5">
                  {stats ? (
                    <>
                      <Chip status="pending" count={stats.by_status.pending} />
                      <Chip status="drafted" count={stats.by_status.drafted} />
                      <Chip status="approved" count={stats.by_status.approved} />
                      <Chip status="sent" count={stats.by_status.sent} />
                      <Chip status="replied" count={stats.by_status.replied} />
                      <Chip status="bounced" count={stats.by_status.bounced} />
                    </>
                  ) : null}
                  {stats && stats.due_followups > 0 ? (
                    <span className="rounded-sm border border-warn-line bg-warn-soft px-1.5 py-0.5 text-[10.5px] font-medium text-warn">
                      {stats.due_followups} follow-up due
                    </span>
                  ) : null}
                </div>

                <div className="flex items-center gap-1">
                  <button
                    onClick={() => onOpen(campaign.id)}
                    className="btn btn-sm"
                    title="Open campaign"
                  >
                    Open <ArrowUpRight className="size-3.5" />
                  </button>
                  <button
                    onClick={() => remove(campaign)}
                    className="btn btn-ghost btn-sm"
                    title="Delete campaign"
                    aria-label={`Delete ${campaign.name}`}
                  >
                    <Trash2 className="size-3.5" />
                  </button>
                </div>
              </div>
            )
          })}
        </div>
      )}
    </div>
  )
}
