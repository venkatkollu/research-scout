import { useCallback, useEffect, useMemo, useState } from 'react'
import {
  Activity,
  AlertTriangle,
  ArrowLeft,
  Bell,
  CalendarDays,
  CheckCheck,
  Download,
  FileText,
  Flag,
  Inbox,
  MessageSquare,
  Pencil,
  RefreshCw,
  Reply,
  RotateCw,
  UserPlus,
  Upload,
  Save,
  Search,
  Send,
  Sparkles,
  Table2,
  UserCheck,
  Users,
  X,
} from 'lucide-react'
import {
  approveMessages,
  campaignExportUrl,
  campaignToCalendar,
  draftReply,
  fetchActivity,
  fetchCampaign,
  fetchContacts,
  fetchMailStatus,
  fetchMessages,
  handoffReplies,
  importContacts,
  markMessageReview,
  notifyCampaign,
  patchCampaign,
  pollReplies,
  pushCampaignToSheets,
  sendReply,
  setContactStatus,
  startDraft,
  startFollowups,
  startSend,
  updateMessage,
} from '../api'
import {
  CAMPAIGN_STATUS_LABELS,
  CONTACT_STATUS_LABELS,
  CONTACT_STATUS_STYLES,
  EVENT_DOTS,
  EVENT_LABELS,
  MESSAGE_STATUS_LABELS,
  dateTime,
  num,
  timeAgo,
} from '../lib/format'
import { Button, EmptyState } from './ui'
import type {
  Campaign,
  CampaignEvent,
  CampaignMessage,
  Contact,
  ContactStatus,
  MailStatus,
} from '../types'

type Tab = 'contacts' | 'review' | 'activity'

const MSG_STYLES: Record<string, string> = {
  draft: 'border-info-line bg-accent-soft text-accent',
  approved: 'border-info-line bg-accent-soft text-accent',
  sending: 'border-warn-line bg-warn-soft text-warn',
  sent: 'border-good-line bg-good-soft text-good',
  failed: 'border-bad-line bg-bad-soft text-bad',
  skipped: 'border-line-strong bg-wash text-muted',
}

const CONTACT_STATUSES = Object.keys(CONTACT_STATUS_LABELS) as ContactStatus[]

const REPLY_CLASS_LABELS: Record<string, string> = {
  interested: 'Interested',
  later: 'Ask again later',
  declined: 'Declined',
  wrong_person: 'Wrong person',
  out_of_office: 'Out of office',
  bounce: 'Bounce',
  unsubscribe: 'Unsubscribe',
  question: 'Question',
  unclear: 'Unclear — read it',
}

const COMPONENT_LABELS: Record<string, string> = {
  topic_similarity: 'Topic match',
  recency: 'Recent papers',
  authorship_position: 'Authorship position',
  email_confidence: 'Email confidence',
}

function pct(value: unknown) {
  const n = Number(value)
  return Number.isFinite(n) ? `${Math.round(n * 100)}%` : '—'
}

function ReplyClassBadge({ replyClass, confidence }: { replyClass?: string | null; confidence?: number | null }) {
  if (!replyClass) return null
  const low = typeof confidence === 'number' && confidence < 0.6
  return (
    <span
      className={`inline-flex items-center gap-1 rounded-sm border px-1.5 py-0.5 text-[10.5px] font-medium ${
        low
          ? 'border-warn-line bg-warn-soft text-warn'
          : replyClass === 'interested'
            ? 'border-good-line bg-good-soft text-good'
            : replyClass === 'declined' || replyClass === 'unsubscribe'
              ? 'border-bad-line bg-bad-soft text-bad'
              : 'border-line-strong bg-wash text-muted'
      }`}
      title="Reply intent from the classifier. It never sends an automatic answer."
    >
      {REPLY_CLASS_LABELS[replyClass] ?? replyClass}
      {typeof confidence === 'number' ? ` · ${pct(confidence)}` : ''}
    </span>
  )
}

function StatusChip({ status }: { status: string }) {
  return (
    <span
      className={`inline-flex items-center whitespace-nowrap rounded-sm border px-1.5 py-0.5 text-[10.5px] font-medium ${
        CONTACT_STATUS_STYLES[status] ?? 'border-line text-faint'
      }`}
    >
      {CONTACT_STATUS_LABELS[status] ?? status}
    </span>
  )
}

function MessageChip({ status }: { status: string }) {
  return (
    <span
      className={`inline-flex items-center whitespace-nowrap rounded-sm border px-1.5 py-0.5 text-[10.5px] font-medium ${
        MSG_STYLES[status] ?? 'border-line text-faint'
      }`}
    >
      {MESSAGE_STATUS_LABELS[status] ?? status}
    </span>
  )
}

function MiniStat({
  label,
  value,
  hint,
  tone = 'ink',
}: {
  label: string
  value: string | number
  hint?: string
  tone?: 'ink' | 'good' | 'warn' | 'bad'
}) {
  const tones = { ink: 'text-ink', good: 'text-good', warn: 'text-warn', bad: 'text-bad' }
  return (
    <div className="card px-4 py-3">
      <div className="text-[11px] font-semibold uppercase tracking-[0.06em] text-muted">
        {label}
      </div>
      <div className={`num serif mt-1 text-[24px] leading-none ${tones[tone]}`}>{value}</div>
      {hint ? <div className="mt-1 text-[11px] leading-snug text-faint">{hint}</div> : null}
    </div>
  )
}

function kindLabel(message: CampaignMessage): string {
  if (message.kind === 'reply') return 'Reply'
  if (message.kind === 'followup') return `Follow-up #${message.step}`
  return message.step > 1 ? `Invitation #${message.step}` : 'Invitation'
}

export function CampaignDetail({
  campaignId,
  onBack,
  onOpenSettings,
}: {
  campaignId: string
  onBack: () => void
  onOpenSettings?: () => void
}) {
  const [campaign, setCampaign] = useState<Campaign | null>(null)
  const [reload, setReload] = useState(0)
  const [tab, setTab] = useState<Tab>('contacts')
  const [error, setError] = useState<string | null>(null)
  const [flash, setFlash] = useState<string | null>(null)
  const [busy, setBusy] = useState<string | null>(null)
  const [mail, setMail] = useState<MailStatus | null>(null)

  // contacts
  const [statusFilter, setStatusFilter] = useState<string>('all')
  const [queryInput, setQueryInput] = useState('')
  const [query, setQuery] = useState('')
  const [sort, setSort] = useState('created_at')
  const [rows, setRows] = useState<Contact[]>([])
  const [total, setTotal] = useState(0)
  const [contactsReload, setContactsReload] = useState(0)
  const [contactMap, setContactMap] = useState<Record<string, Contact>>({})
  const [selected, setSelected] = useState<Contact | null>(null)
  const [statusDraft, setStatusDraft] = useState<string>('pending')
  const [note, setNote] = useState('')
  const [addOpen, setAddOpen] = useState(false)
  const [addText, setAddText] = useState('')
  const [addError, setAddError] = useState<string | null>(null)
  const [replySubject, setReplySubject] = useState('')
  const [replyBody, setReplyBody] = useState('')
  const [replyVia, setReplyVia] = useState<string>('')
  const [replyFeedback, setReplyFeedback] = useState<string | null>(null)

  // review
  const [messages, setMessages] = useState<CampaignMessage[]>([])
  const [edits, setEdits] = useState<Record<string, { subject: string; body: string }>>({})
  const [showSent, setShowSent] = useState(false)

  // activity
  const [events, setEvents] = useState<CampaignEvent[]>([])

  const bump = useCallback(() => setReload((value) => value + 1), [])

  const run = useCallback(
    async (label: string, fn: () => Promise<unknown>) => {
      setBusy(label)
      setError(null)
      try {
        await fn()
        bump()
      } catch (err) {
        setError((err as Error).message)
      } finally {
        setBusy(null)
      }
    },
    [bump],
  )

  // ------------------------------------------------------------- polling
  const running = Boolean(campaign?.draft_state?.running || campaign?.send_state?.running)

  useEffect(() => {
    let cancelled = false
    fetchCampaign(campaignId)
      .then((data) => {
        if (!cancelled) {
          setCampaign(data)
          setError(null)
        }
      })
      .catch((err) => !cancelled && setError((err as Error).message))
    const timer = window.setInterval(bump, running ? 3000 : 9000)
    return () => {
      cancelled = true
      window.clearInterval(timer)
    }
  }, [campaignId, reload, bump, running])

  useEffect(() => {
    fetchMailStatus()
      .then(setMail)
      .catch(() => undefined)
  }, [])

  useEffect(() => {
    if (!flash) return
    const timer = window.setTimeout(() => setFlash(null), 4500)
    return () => window.clearTimeout(timer)
  }, [flash])

  const mergeContacts = useCallback((incoming: Contact[]) => {
    if (!incoming.length) return
    setContactMap((previous) => {
      const next = { ...previous }
      for (const row of incoming) next[row.id] = row
      return next
    })
  }, [])

  // Defer the query so typing does not fire a request per keystroke.
  useEffect(() => {
    const timer = window.setTimeout(() => setQuery(queryInput.trim()), 300)
    return () => window.clearTimeout(timer)
  }, [queryInput])

  useEffect(() => {
    let cancelled = false
    const load = () => {
      fetchContacts(campaignId, {
        status: statusFilter === 'all' ? [] : [statusFilter],
        q: query,
        sort,
        order: 'desc',
        limit: 1000,
      })
        .then((data) => {
          if (cancelled) return
          setRows(data.rows)
          setTotal(data.total)
          mergeContacts(data.rows)
        })
        .catch((err) => !cancelled && setError((err as Error).message))
    }
    load()
    const timer = window.setInterval(load, 7000)
    return () => {
      cancelled = true
      window.clearInterval(timer)
    }
  }, [campaignId, statusFilter, query, sort, contactsReload, mergeContacts])

  useEffect(() => {
    if (tab !== 'review') return
    let cancelled = false
    const load = () => {
      fetchMessages(campaignId)
        .then((data) => !cancelled && setMessages(data.messages))
        .catch(() => undefined)
    }
    load()
    const timer = window.setInterval(load, 6000)
    return () => {
      cancelled = true
      window.clearInterval(timer)
    }
  }, [tab, campaignId, reload])

  useEffect(() => {
    if (tab !== 'activity') return
    let cancelled = false
    const load = () => {
      fetchActivity(campaignId, 200)
        .then((data) => !cancelled && setEvents(data.events))
        .catch(() => undefined)
    }
    load()
    const timer = window.setInterval(load, 8000)
    return () => {
      cancelled = true
      window.clearInterval(timer)
    }
  }, [tab, campaignId, reload])

  // The contact panel keeps its own copy of the message thread.
  const [thread, setThread] = useState<CampaignMessage[]>([])
  useEffect(() => {
    if (!selected) {
      setThread([])
      return
    }
    let cancelled = false
    fetchMessages(campaignId, selected.id)
      .then((data) => !cancelled && setThread(data.messages))
      .catch(() => undefined)
    setStatusDraft(selected.status)
    setNote('')
    setReplySubject('')
    setReplyBody('')
    setReplyVia('')
    setReplyFeedback(null)
    return () => {
      cancelled = true
    }
  }, [campaignId, selected])

  // ------------------------------------------------------------- derived
  const stats = campaign?.stats
  const draftState = campaign?.draft_state
  const sendState = campaign?.send_state
  const handoffEmail = campaign?.config.handoff_email || mail?.handoff_email || ''

  const drafts = useMemo(() => messages.filter((m) => m.status === 'draft'), [messages])
  const approved = useMemo(() => messages.filter((m) => m.status === 'approved'), [messages])
  const sent = useMemo(
    () => messages.filter((m) => m.status === 'sent').slice(0, 40),
    [messages],
  )

  const editFor = (message: CampaignMessage) =>
    edits[message.id] ?? { subject: message.subject, body: message.body }
  const isDirty = (message: CampaignMessage) => {
    const edit = edits[message.id]
    if (!edit) return false
    return edit.subject !== message.subject || edit.body !== message.body
  }
  const setEdit = (message: CampaignMessage, patch: Partial<{ subject: string; body: string }>) =>
    setEdits((previous) => ({ ...previous, [message.id]: { ...editFor(message), ...patch } }))

  // ------------------------------------------------------------- actions
  const changeStatus = (status: string) => {
    if (!campaign) return
    run('status', () => patchCampaign(campaignId, { status }))
  }

  const approveAll = () =>
    run('approve', async () => {
      const result = await approveMessages(campaignId)
      setFlash(
        result.approved
          ? `${result.approved} message(s) approved for sending.`
          : 'No drafts are waiting — every message is already approved or sent.',
      )
    })

  const sendApproved = () => {
    if (!stats) return
    const count = stats.approved_waiting
    const ok = window.confirm(
      `Send ${count} approved message(s) now?\n\nThey leave immediately through your ` +
        `configured mail transport, rate-limited by the daily cap of ${campaign?.config.daily_cap ?? 0}. ` +
        `This cannot be undone.`,
    )
    if (!ok) return
    run('send', () => startSend(campaignId, 0))
  }

  const draftFollowups = () =>
    run('followups', async () => {
      const state = await startFollowups(campaignId)
      setFlash(state.note ?? `Follow-up drafting started for ${state.total ?? 0} contact(s).`)
    })

  const checkReplies = () =>
    run('poll', async () => {
      const state = await pollReplies(campaignId)
      const read = state.total ?? 0
      setFlash(
        state.error
          ? String(state.error)
          : read
            ? `Mailbox checked — ${read} new message(s) matched to contacts.`
            : 'Mailbox checked — no new replies.',
      )
    })

  const handoff = () => {
    if (!handoffEmail) {
      setError('No handoff address yet — set one in Settings so replies reach a person.')
      onOpenSettings?.()
      return
    }
    const pending = (stats?.replied ?? 0) - (stats?.handed_off ?? 0)
    const ok = window.confirm(
      `Forward ${Math.max(pending, 0)} unhandled repl${pending === 1 ? 'y' : 'ies'} to ` +
        `${handoffEmail}?\n\nEach gets an email quoting the researcher's message and your ` +
        `campaign history, and the contact is marked handed over.`,
    )
    if (!ok) return
    run('handoff', async () => {
      const result = await handoffReplies(campaignId)
      setFlash(
        `Handed off ${result.handed_off} repl${result.handed_off === 1 ? 'y' : 'ies'}` +
          (result.failed ? ` · ${result.failed} failed` : ''),
      )
    })
  }

  const saveEdit = (message: CampaignMessage) =>
    run(`save-${message.id}`, async () => {
      const edit = edits[message.id]
      if (!edit) return
      const saved = await updateMessage(campaignId, message.id, edit)
      setEdits((previous) => {
        const next = { ...previous }
        delete next[message.id]
        return next
      })
      // Reflect the save at once — the poll would otherwise revert the fields
      // for a few seconds and look like the edit was lost.
      setMessages((previous) =>
        previous.map((row) => (row.id === saved.id ? saved : row)),
      )
      setFlash('Draft saved.')
    })

  const approveOne = (message: CampaignMessage) =>
    run(`approve-${message.id}`, async () => {
      const result = await approveMessages(campaignId, [message.id])
      if (result.approved) {
        setMessages((previous) =>
          previous.map((row) =>
            row.id === message.id ? { ...row, status: 'approved' as const } : row,
          ),
        )
        setFlash('Message approved.')
      } else {
        setFlash('Nothing changed.')
      }
    })

  const regenerate = (message: CampaignMessage) =>
    run(`regen-${message.id}`, () =>
      startDraft(campaignId, { kind: message.kind, contact_ids: [message.contact_id] }),
    )

  const toggleReview = (message: CampaignMessage) => {
    const flag = !message.needs_review
    let note = message.review_note || ''
    if (flag) {
      const input = window.prompt('What needs verification?', note)
      if (input === null) return
      note = input
    }
    run(`review-${message.id}`, async () => {
      const updated = await markMessageReview(campaignId, message.id, flag, note)
      setMessages((previous) => previous.map((row) => (row.id === updated.id ? updated : row)))
      setFlash(flag ? 'Draft marked for review.' : 'Review flag cleared.')
    })
  }

  const syncSheet = () =>
    run('sheet', async () => {
      const result = await pushCampaignToSheets(campaignId)
      setFlash(`${result.rows} contacts synced to Google Sheets — ${result.url}`)
    })

  const addReminders = () =>
    run('calendar', async () => {
      const result = await campaignToCalendar(campaignId)
      setFlash(`${result.created} follow-up / review reminder(s) added to Google Calendar.`)
    })

  const notifySlack = () =>
    run('notify', async () => {
      await notifyCampaign(campaignId, 'slack')
      setFlash('Campaign summary sent to Slack.')
    })

  const applyContactStatus = () => {
    if (!selected) return
    run(`contact-${selected.id}`, async () => {
      const updated = await setContactStatus(campaignId, selected.id, statusDraft, note.trim())
      setSelected(updated)
      mergeContacts([updated])
      setContactsReload((value) => value + 1)
      setFlash(`${updated.name} marked ${CONTACT_STATUS_LABELS[updated.status] ?? updated.status}.`)
    })
  }

  const submitAddContacts = async () => {
    if (!addText.trim()) {
      setAddError('Paste rows or choose a CSV file first.')
      return
    }
    setBusy('add-contacts')
    setAddError(null)
    try {
      const result = await importContacts(campaignId, addText)
      setAddOpen(false)
      setAddText('')
      setContactsReload((value) => value + 1)
      setFlash(
        `Added ${result.added} contact(s)` +
          (result.skipped ? ` · ${result.skipped} skipped (duplicate or incomplete)` : '') +
          (result.suppressed ? ` · ${result.suppressed} on the do-not-contact list` : '') +
          '.',
      )
      bump()
    } catch (err) {
      setAddError((err as Error).message)
    } finally {
      setBusy(null)
    }
  }

  const loadReplyDraft = () => {
    if (!selected) return
    setReplyFeedback(null)
    run(`reply-draft-${selected.id}`, async () => {
      const draft = await draftReply(campaignId, selected.id)
      setReplySubject(draft.subject)
      setReplyBody(draft.body)
      setReplyVia(
        draft.via === 'llm' ? 'Written by the AI writer' : 'Template reply — edit before sending',
      )
      if (draft.error) setReplyFeedback(`AI writer fallback: ${draft.error}`)
    })
  }

  const sendContactReply = () => {
    if (!selected) return
    if (!replySubject.trim() || !replyBody.trim()) {
      setReplyFeedback('Add a subject and a message before sending.')
      return
    }
    const ok = window.confirm(`Send this reply to ${selected.name} <${selected.email}> now?`)
    if (!ok) return
    setReplyFeedback(null)
    run(`reply-send-${selected.id}`, async () => {
      await sendReply(campaignId, selected.id, {
        subject: replySubject.trim(),
        body: replyBody,
      })
      const data = await fetchMessages(campaignId, selected.id)
      setThread(data.messages)
      setReplySubject('')
      setReplyBody('')
      setReplyVia('')
      setReplyFeedback('Reply sent and saved in the thread.')
      setContactsReload((value) => value + 1)
      setFlash(`Reply sent to ${selected.name}.`)
    })
  }

  if (!campaign) {
    return (
      <div className="flex items-center justify-center gap-2 py-24 text-[13px] text-muted">
        {error ? (
          <span className="text-bad">
            {error}{' '}
            <button onClick={onBack} className="underline">
              Back to campaigns
            </button>
          </span>
        ) : (
          'Loading campaign…'
        )}
      </div>
    )
  }

  const sendReady = mail?.transport ? Boolean(mail.transport.send) : Boolean(mail?.smtp?.ready)
  const readReady = mail?.transport ? Boolean(mail.transport.read) : Boolean(mail?.imap?.ready)
  const missing = [
    mail && !sendReady ? 'Mail sending' : null,
    mail && !readReady ? 'Reply reading' : null,
  ].filter(Boolean) as string[]

  const byStatus = stats?.by_status
  const chipStatuses = CONTACT_STATUSES.filter((status) => (byStatus?.[status] ?? 0) > 0)

  return (
    <div className="space-y-4">
      {/* ------------------------------------------------------------ header */}
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="flex min-w-0 items-start gap-3">
          <button
            onClick={onBack}
            className="btn btn-ghost btn-sm mt-1"
            title="Back to campaigns"
            aria-label="Back to campaigns"
          >
            <ArrowLeft className="size-3.5" />
          </button>
          <div className="min-w-0">
            <div className="flex flex-wrap items-center gap-2">
              <h1 className="serif truncate text-[22px] leading-snug tracking-[-0.01em] text-ink">
                {campaign.name}
              </h1>
              <select
                value={campaign.status}
                onChange={(event) => changeStatus(event.target.value)}
                className="field py-1 text-[11.5px] font-medium"
                title="Campaign status — a paused campaign never sends"
                aria-label="Campaign status"
              >
                {Object.entries(CAMPAIGN_STATUS_LABELS).map(([value, label]) => (
                  <option key={value} value={value}>
                    {label}
                  </option>
                ))}
              </select>
            </div>
            <p className="mt-0.5 truncate text-[13px] text-muted">
              {campaign.job_topic || 'unknown search'} · created {timeAgo(campaign.created_at)}
              {stats ? ` · ${num(stats.contacts)} contacts` : ''}
              {stats?.last_sent_at ? ` · last send ${timeAgo(stats.last_sent_at)}` : ''}
            </p>
          </div>
        </div>

        <div className="grid w-full gap-2 lg:grid-cols-[minmax(0,1fr)_auto]">
          <div className="rounded-md border border-line bg-wash/40 p-2">
            <div className="mb-1.5 px-1 text-[10px] font-semibold uppercase tracking-[0.07em] text-faint">Email workflow</div>
            <div className="flex flex-wrap items-center gap-2">
          <Button
            variant="outline"
            size="sm"
            onClick={() => run('draft', () => startDraft(campaignId, { kind: 'initial' }))}
            disabled={Boolean(busy)}
            title="Write an invitation for everyone who does not have one yet"
          >
            <Sparkles className="size-3.5" /> Generate drafts
          </Button>
          <Button
            variant="outline"
            size="sm"
            onClick={approveAll}
            disabled={Boolean(busy) || !stats?.drafts_waiting}
            title="Approve every drafted message so it may be sent"
          >
            <CheckCheck className="size-3.5" /> Approve all
            {stats?.drafts_waiting ? ` (${stats.drafts_waiting})` : ''}
          </Button>
          <Button
            size="sm"
            onClick={sendApproved}
            disabled={Boolean(busy) || !stats?.approved_waiting || campaign.status === 'paused'}
            title={
              campaign.status === 'paused'
                ? 'This campaign is paused — resume it first'
                : 'Send the approved messages now'
            }
          >
            <Send className="size-3.5" /> Send
            {stats?.approved_waiting ? ` (${stats.approved_waiting})` : ''}
          </Button>
          <Button
            variant="outline"
            size="sm"
            onClick={draftFollowups}
            disabled={Boolean(busy)}
            title="Draft the follow-ups that are due today"
          >
            <RotateCw className="size-3.5" /> Follow-ups
            {stats?.due_followups ? ` (${stats.due_followups})` : ''}
          </Button>
          <Button
            variant="outline"
            size="sm"
            onClick={checkReplies}
            disabled={Boolean(busy)}
            title="Poll the mailbox for replies and bounces now"
          >
            <RefreshCw className="size-3.5" /> Check replies
          </Button>
            </div>
          </div>
          <div className="rounded-md border border-line p-2">
            <div className="mb-1.5 px-1 text-[10px] font-semibold uppercase tracking-[0.07em] text-faint">Tools</div>
            <div className="flex flex-wrap items-center gap-2">
          <Button
            variant="outline"
            size="sm"
            onClick={syncSheet}
            disabled={Boolean(busy)}
            title="Sync this campaign's contact tracker to Google Sheets"
          >
            <Table2 className="size-3.5" /> Sheet
          </Button>
          <Button
            variant="outline"
            size="sm"
            onClick={addReminders}
            disabled={Boolean(busy)}
            title="Add follow-up and review reminders to Google Calendar"
          >
            <CalendarDays className="size-3.5" /> Reminders
          </Button>
          <Button
            variant="outline"
            size="sm"
            onClick={notifySlack}
            disabled={Boolean(busy)}
            title="Post a campaign summary to Slack"
          >
            <Bell className="size-3.5" /> Notify
          </Button>
          <Button
            variant="outline"
            size="sm"
            onClick={handoff}
            disabled={Boolean(busy)}
            title="Forward detected replies to the human who will answer them"
          >
            <UserCheck className="size-3.5" /> Hand off
          </Button>
          <a
            href={campaignExportUrl(campaignId)}
            className="btn btn-sm"
            title="Download every contact with status and reply history as CSV"
          >
            <Download className="size-3.5" /> Export
          </a>
            </div>
          </div>
        </div>
      </div>

      {/* ---------------------------------------------------------- notices */}
      {missing.length ? (
        <div className="card flex flex-wrap items-center justify-between gap-3 border-warn-line bg-warn-soft px-4 py-3">
          <p className="flex items-center gap-2 text-[12.5px] text-warn">
            <AlertTriangle className="size-4 shrink-0" />
            {missing.join(' and ')} {missing.length > 1 ? 'are' : 'is'} not configured —
            {missing.includes('Mail sending')
              ? ' approved messages cannot be sent yet. Connect Gmail or Outlook in Settings → Connectors.'
              : ' replies will not be detected automatically. Connect Gmail or Outlook in Settings → Connectors.'}
          </p>
          <Button variant="outline" size="sm" onClick={onOpenSettings}>
            Open Settings
          </Button>
        </div>
      ) : null}

      {error ? (
        <div className="card flex items-center justify-between gap-3 border-bad/40 px-4 py-3 text-[12.5px] text-bad">
          <span className="min-w-0 break-words">{error}</span>
          <button
            onClick={() => setError(null)}
            className="shrink-0 rounded-sm p-1 hover:bg-wash"
            aria-label="Dismiss"
          >
            <X className="size-3.5" />
          </button>
        </div>
      ) : null}

      {flash ? (
        <div className="card border-good-line bg-good-soft px-4 py-2.5 text-[12.5px] text-good">
          {flash}
        </div>
      ) : null}

      {draftState?.running || sendState?.running || draftState?.error || sendState?.error ? (
        <div className="card space-y-2 px-4 py-3">
          {draftState?.running ? (
            <div>
              <div className="flex items-center gap-2 text-[12.5px] text-ink">
                <RefreshCw className="size-3.5 animate-spin text-accent" />
                <strong className="font-medium">Writing drafts</strong>
                <span className="num text-muted">
                  {draftState.done ?? 0}/{draftState.total ?? 0}
                </span>
                <span className="text-faint">
                  {draftState.llm ?? 0} via LLM · {draftState.template ?? 0} via template
                </span>
              </div>
              <div className="mt-1.5 h-1.5 overflow-hidden rounded-full bg-wash">
                <div
                  className="h-full rounded-full bg-accent transition-all duration-500"
                  style={{
                    width: `${draftState.total ? Math.round((100 * (draftState.done ?? 0)) / draftState.total) : 0}%`,
                  }}
                />
              </div>
            </div>
          ) : null}
          {sendState?.running ? (
            <div>
              <div className="flex flex-wrap items-center gap-2 text-[12.5px] text-ink">
                <RefreshCw className="size-3.5 animate-spin text-warn" />
                <strong className="font-medium">Sending</strong>
                <span className="num text-muted">
                  {sendState.done ?? 0}/{sendState.total ?? 0}
                </span>
                <span className="text-good">{sendState.sent ?? 0} sent</span>
                {sendState.failed ? <span className="text-bad">{sendState.failed} failed</span> : null}
                {sendState.skipped ? (
                  <span className="text-faint">{sendState.skipped} skipped</span>
                ) : null}
              </div>
              <div className="mt-1.5 h-1.5 overflow-hidden rounded-full bg-wash">
                <div
                  className="h-full rounded-full bg-warn transition-all duration-500"
                  style={{
                    width: `${sendState.total ? Math.round((100 * (sendState.done ?? 0)) / sendState.total) : 0}%`,
                  }}
                />
              </div>
            </div>
          ) : null}
          {!draftState?.running && !sendState?.running ? (
            <p className="flex items-center gap-2 text-[12.5px] text-bad">
              <AlertTriangle className="size-3.5" />
              {draftState?.error || sendState?.error}
            </p>
          ) : null}
        </div>
      ) : null}

      {/* -------------------------------------------------------------- stats */}
      {stats ? (
        <div className="grid grid-cols-2 gap-3 md:grid-cols-3 xl:grid-cols-6">
          <MiniStat label="Contacts" value={num(stats.contacts)} hint="imported from the search" />
          <MiniStat
            label="Awaiting review"
            value={num(stats.drafts_waiting)}
            hint={
              stats.needs_review
                ? `${num(stats.needs_review)} flagged for verification`
                : 'drafts you have not approved'
            }
            tone={stats.drafts_waiting ? 'warn' : 'ink'}
          />
          <MiniStat
            label="Approved"
            value={num(stats.approved_waiting)}
            hint="ready to send"
            tone={stats.approved_waiting ? 'good' : 'ink'}
          />
          <MiniStat
            label="Sent"
            value={num(stats.initial_sent)}
            hint={`${num(stats.followup_sent)} follow-ups`}
          />
          <MiniStat
            label="Replies"
            value={num(stats.replied)}
            tone={stats.replied ? 'good' : 'ink'}
            hint={`${num(stats.handed_off)} handed off · ${num(stats.bounced)} bounced`}
          />
          <MiniStat
            label="Response rate"
            value={`${stats.response_rate}%`}
            tone={stats.response_rate >= 10 ? 'good' : stats.response_rate > 0 ? 'warn' : 'ink'}
            hint={`${num(stats.opted_out)} opted out`}
          />
        </div>
      ) : null}

      {/* --------------------------------------------------------------- tabs */}
      <div className="flex items-center gap-1 border-b border-line" role="tablist" aria-label="Campaign views">
        {(
          [
            ['contacts', `Contacts (${num(total)})`, Users],
            ['review', `Review (${num((stats?.drafts_waiting ?? 0) + (stats?.approved_waiting ?? 0))})`, FileText],
            ['activity', 'Activity', Activity],
          ] as [Tab, string, typeof Users][]
        ).map(([key, label, Icon]) => (
          <button
            key={key}
            type="button"
            role="tab"
            aria-selected={tab === key}
            onClick={() => setTab(key)}
            className={`-mb-px flex items-center gap-1.5 border-b-2 px-3 py-2.5 text-[13px] transition ${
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
      <p className="-mt-2 text-[11.5px] text-faint">
        {tab === 'contacts'
          ? 'Find people, track each contact’s status, and open a record to view the full email thread.'
          : tab === 'review'
            ? 'Edit and approve invitation or follow-up drafts here. Only approved messages can be sent.'
            : 'A chronological log of drafts, sends, replies, follow-ups, and campaign changes.'}
      </p>

      {/* ----------------------------------------------------------- contacts */}
      {tab === 'contacts' ? (
        <div className="space-y-3">
          <div className="flex flex-wrap items-center gap-2">
            <div className="flex flex-wrap items-center gap-1.5">
              <button
                onClick={() => setStatusFilter('all')}
                className={`rounded-sm border px-2 py-1 text-[11.5px] font-medium transition ${
                  statusFilter === 'all'
                    ? 'border-accent bg-accent-soft text-accent'
                    : 'border-line text-muted hover:text-ink'
                }`}
              >
                All ({num(total)})
              </button>
              {chipStatuses.map((status) => (
                <button
                  key={status}
                  onClick={() => setStatusFilter(status)}
                  className={`rounded-sm border px-2 py-1 text-[11.5px] font-medium transition ${
                    statusFilter === status
                      ? 'border-accent bg-accent-soft text-accent'
                      : 'border-line text-muted hover:text-ink'
                  }`}
                >
                  {CONTACT_STATUS_LABELS[status]} ({num(byStatus?.[status] ?? 0)})
                </button>
              ))}
            </div>

            <div className="ml-auto flex flex-wrap items-center gap-2">
              <Button
                variant="outline"
                size="sm"
                onClick={() => {
                  setAddError(null)
                  setAddOpen(true)
                }}
                title="Add contacts by hand or import a CSV"
              >
                <UserPlus className="size-3.5" /> Add contacts
              </Button>
              <label className="relative">
                <Search className="pointer-events-none absolute left-2 top-1/2 size-3.5 -translate-y-1/2 text-faint" />
                <input
                  value={queryInput}
                  onChange={(event) => setQueryInput(event.target.value)}
                  placeholder="Name, email, institution…"
                  className="field w-[210px] py-1.5 pl-7 text-[12.5px]"
                  aria-label="Search contacts"
                />
              </label>
              <select
                value={sort}
                onChange={(event) => setSort(event.target.value)}
                className="field py-1.5 text-[12.5px]"
                aria-label="Sort contacts"
              >
                <option value="created_at">Newest first</option>
                <option value="citation_count">Most cited</option>
                <option value="last_sent_at">Last contacted</option>
              </select>
            </div>
          </div>

          {rows.length === 0 ? (
            <div className="card">
              <EmptyState
                icon={<Users className="size-6" />}
                title={query || statusFilter !== 'all' ? 'Nothing matches' : 'No contacts yet'}
                body={
                  query || statusFilter !== 'all'
                    ? 'Clear the filter to see the whole list again.'
                    : 'Contacts are imported when the campaign is created.'
                }
              />
            </div>
          ) : (
            <div className="card overflow-x-auto">
              <table className="w-full min-w-[720px] text-left text-[12.5px]">
                <thead>
                  <tr className="border-b border-line text-[11px] uppercase tracking-[0.05em] text-muted">
                    <th className="px-4 py-2.5 font-semibold">Researcher</th>
                    <th className="hidden px-3 py-2.5 font-semibold md:table-cell">Institution</th>
                    <th className="hidden px-3 py-2.5 font-semibold sm:table-cell">Country</th>
                    <th className="px-3 py-2.5 font-semibold">Status</th>
                    <th className="px-3 py-2.5 text-right font-semibold">FU</th>
                    <th className="px-3 py-2.5 font-semibold">Last send</th>
                    <th className="px-4 py-2.5 font-semibold">Reply</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-line">
                  {rows.map((contact) => (
                    <tr
                      key={contact.id}
                      onClick={() => setSelected(contact)}
                      className="cursor-pointer transition hover:bg-wash"
                    >
                      <td className="px-4 py-2.5">
                        <div className="font-medium text-ink">{contact.name}</div>
                        <div className="truncate font-mono text-[11.5px] text-faint">
                          {contact.email}
                        </div>
                      </td>
                      <td className="hidden max-w-[220px] truncate px-3 py-2.5 text-muted md:table-cell">
                        {contact.institution || '—'}
                      </td>
                      <td className="hidden whitespace-nowrap px-3 py-2.5 text-muted sm:table-cell">
                        {contact.country || contact.country_code || '—'}
                      </td>
                      <td className="px-3 py-2.5">
                        <StatusChip status={contact.status} />
                      </td>
                      <td className="num px-3 py-2.5 text-right text-muted">
                        {contact.followups_sent}
                      </td>
                      <td className="whitespace-nowrap px-3 py-2.5 text-faint">
                        {contact.last_sent_at ? timeAgo(contact.last_sent_at) : '—'}
                      </td>
                      <td className="max-w-[200px] px-4 py-2.5">
                        {contact.reply_at ? (
                          <span className="block truncate text-good" title={contact.reply_snippet ?? ''}>
                            ✓ {contact.reply_snippet || dateTime(contact.reply_at)}
                          </span>
                        ) : contact.bounced_at ? (
                          <span className="text-bad">bounced</span>
                        ) : contact.handed_off_at ? (
                          <span className="text-muted">handed off</span>
                        ) : (
                          <span className="text-line-strong">—</span>
                        )}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
              {total > rows.length ? (
                <p className="border-t border-line px-4 py-2 text-[11.5px] text-faint">
                  Showing the {num(rows.length)} most recent of {num(total)} — narrow the filter to
                  reach the rest.
                </p>
              ) : null}
            </div>
          )}
        </div>
      ) : null}

      {/* ------------------------------------------------------------- review */}
      {tab === 'review' ? (
        <div className="space-y-3">
          {messages.length === 0 ? (
            <div className="card">
              <EmptyState
                icon={<FileText className="size-6" />}
                title="No messages yet"
                body={
                  'Generate drafts first — every invitation then waits here for your review. ' +
                  'Nothing is sent until you approve it and press Send.'
                }
                action={
                  <Button onClick={() => run('draft', () => startDraft(campaignId, { kind: 'initial' }))}>
                    <Sparkles className="size-3.5" /> Generate drafts
                  </Button>
                }
              />
            </div>
          ) : (
            <>
              <div className="flex flex-wrap items-center justify-between gap-3">
                <p className="text-[13px] text-muted">
                  <strong className="num text-ink">{num(drafts.length)}</strong> draft
                  {drafts.length === 1 ? '' : 's'} to review ·{' '}
                  <strong className="num text-ink">{num(approved.length)}</strong> approved and
                  waiting. Reviewing is where you edit, approve or regenerate — the send button is
                  the only thing that delivers mail.
                </p>
                <div className="flex gap-2">
                  <Button
                    variant="outline"
                    size="sm"
                    onClick={approveAll}
                    disabled={Boolean(busy) || drafts.length === 0}
                  >
                    <CheckCheck className="size-3.5" /> Approve all
                  </Button>
                  <Button
                    size="sm"
                    onClick={sendApproved}
                    disabled={Boolean(busy) || approved.length === 0 || campaign.status === 'paused'}
                  >
                    <Send className="size-3.5" /> Send {approved.length || ''}
                  </Button>
                </div>
              </div>

              {drafts.length === 0 && approved.length === 0 ? (
                <div className="card px-4 py-6 text-center text-[13px] text-muted">
                  Every message has been sent or skipped. Use Follow-ups to draft the next round.
                </div>
              ) : null}

              {[...drafts, ...approved].map((message) => {
                const contact = contactMap[message.contact_id]
                const edit = editFor(message)
                const dirty = isDirty(message)
                return (
                  <article key={message.id} className="card overflow-hidden">
                    <header className="flex flex-wrap items-center gap-2 border-b border-line px-4 py-2.5">
                      <span className="text-[13px] font-medium text-ink">
                        {contact?.name ?? 'Unknown contact'}
                      </span>
                      <span className="truncate font-mono text-[11.5px] text-faint">
                        {contact?.email ?? ''}
                      </span>
                      <span className="ml-auto flex items-center gap-1.5">
                        <span className="rounded-sm border border-line px-1.5 py-px text-[10px] font-semibold uppercase tracking-[0.04em] text-muted">
                          {kindLabel(message)}
                        </span>
                        <span className="rounded-sm border border-line px-1.5 py-px text-[10px] font-semibold uppercase tracking-[0.04em] text-muted">
                          {message.generated_by}
                        </span>
                        {message.needs_review ? (
                          <span className="rounded-sm border border-warn-line bg-warn-soft px-1.5 py-px text-[10px] font-semibold uppercase tracking-[0.04em] text-warn">
                            Needs review
                          </span>
                        ) : null}
                        <MessageChip status={message.status} />
                      </span>
                    </header>
                    {message.needs_review && message.review_note ? (
                      <p className="border-b border-line bg-warn-soft px-4 py-1.5 text-[11.5px] text-warn">
                        Verification note: {message.review_note}
                      </p>
                    ) : null}

                    <div className="space-y-2 px-4 py-3">
                      <label className="block">
                        <span className="mb-1 block text-[11px] font-semibold uppercase tracking-[0.05em] text-muted">
                          Subject
                        </span>
                        <input
                          value={edit.subject}
                          onChange={(event) => setEdit(message, { subject: event.target.value })}
                          className="field w-full text-[13px]"
                        />
                      </label>
                      <label className="block">
                        <span className="mb-1 block text-[11px] font-semibold uppercase tracking-[0.05em] text-muted">
                          Body
                        </span>
                        <textarea
                          value={edit.body}
                          onChange={(event) => setEdit(message, { body: event.target.value })}
                          rows={Math.min(18, Math.max(8, edit.body.split('\n').length + 2))}
                          className="field w-full resize-y font-mono text-[12.5px] leading-relaxed"
                        />
                      </label>
                      {message.error ? (
                        <p className="text-[11.5px] text-bad">{message.error}</p>
                      ) : null}
                    </div>

                    <footer className="flex flex-wrap items-center gap-2 border-t border-line px-4 py-2.5">
                      <span className="text-[11.5px] text-faint">
                        {contact ? `${num(contact.citation_count)} citations · ${contact.institution || 'institution unknown'}` : ''}
                      </span>
                      <span className="ml-auto flex flex-wrap gap-2">
                        <Button
                          variant="ghost"
                          size="sm"
                          onClick={() => toggleReview(message)}
                          disabled={Boolean(busy)}
                          title={
                            message.needs_review
                              ? 'Clear the review flag'
                              : 'Flag this draft for verification before it can be approved'
                          }
                        >
                          <Flag className="size-3.5" />
                          {message.needs_review ? 'Clear review' : 'Mark for review'}
                        </Button>
                        <Button
                          variant="ghost"
                          size="sm"
                          onClick={() => regenerate(message)}
                          disabled={Boolean(busy)}
                          title="Rewrite this draft with the LLM (falls back to the template)"
                        >
                          <RotateCw className="size-3.5" /> Regenerate
                        </Button>
                        <Button
                          variant="outline"
                          size="sm"
                          onClick={() => saveEdit(message)}
                          disabled={Boolean(busy) || !dirty}
                          title={dirty ? 'Save your edits' : 'No unsaved changes'}
                        >
                          <Save className="size-3.5" /> Save
                        </Button>
                        <Button
                          size="sm"
                          onClick={() => approveOne(message)}
                          disabled={Boolean(busy) || dirty || message.status === 'approved'}
                          title={
                            dirty
                              ? 'Save your edits first — approval covers the exact text'
                              : 'Approve this message for sending'
                          }
                        >
                          <CheckCheck className="size-3.5" /> Approve
                        </Button>
                      </span>
                    </footer>
                  </article>
                )
              })}

              {sent.length ? (
                <section>
                  <button
                    onClick={() => setShowSent((value) => !value)}
                    className="flex items-center gap-1.5 text-[12.5px] font-medium text-muted transition hover:text-ink"
                  >
                    <Inbox className="size-3.5" />
                    Recently sent ({num(sent.length)}) {showSent ? '▴' : '▾'}
                  </button>
                  {showSent ? (
                    <div className="card mt-2 divide-y divide-line">
                      {sent.map((message) => (
                        <div key={message.id} className="px-4 py-2.5 text-[12.5px]">
                          <div className="flex flex-wrap items-center gap-2">
                            <span className="font-medium text-ink">
                              {contactMap[message.contact_id]?.name ?? 'Unknown contact'}
                            </span>
                            <span className="text-faint">{kindLabel(message)}</span>
                            <span className="ml-auto flex items-center gap-2">
                              <MessageChip status={message.status} />
                              <span className="whitespace-nowrap text-faint">
                                {message.sent_at ? dateTime(message.sent_at) : '—'}
                              </span>
                            </span>
                          </div>
                          <div className="mt-0.5 truncate text-muted">{message.subject}</div>
                        </div>
                      ))}
                    </div>
                  ) : null}
                </section>
              ) : null}
            </>
          )}
        </div>
      ) : null}

      {/* ----------------------------------------------------------- activity */}
      {tab === 'activity' ? (
        events.length === 0 ? (
          <div className="card">
            <EmptyState
              icon={<Activity className="size-6" />}
              title="No activity yet"
              body="Drafting, approvals, sends, replies and hand-offs are logged here as they happen."
            />
          </div>
        ) : (
          <div className="card p-4">
            <ul className="space-y-3">
              {events.map((event) => (
                <li key={event.seq} className="flex gap-3 text-[12.5px] leading-snug">
                  <span
                    className={`mt-1.5 size-1.5 shrink-0 rounded-full ${
                      EVENT_DOTS[event.kind] ?? 'bg-line-strong'
                    }`}
                  />
                  <span className="min-w-0 flex-1">
                    <span className="text-ink">{event.message}</span>
                    <span className="ml-2 whitespace-nowrap text-faint">
                      {EVENT_LABELS[event.kind] ?? event.kind} · {timeAgo(event.ts)}
                    </span>
                  </span>
                  {event.contact_id && contactMap[event.contact_id] ? (
                    <button
                      onClick={() => {
                        setSelected(contactMap[event.contact_id as string])
                        setTab('contacts')
                      }}
                      className="shrink-0 text-accent hover:underline"
                    >
                      {contactMap[event.contact_id as string].name}
                    </button>
                  ) : null}
                </li>
              ))}
            </ul>
          </div>
        )
      ) : null}

      {/* ----------------------------------------------------- add contacts */}
      {addOpen ? (
        <div className="fixed inset-0 z-[65] flex items-center justify-center p-4">
          <button
            aria-label="Close add contacts"
            onClick={() => setAddOpen(false)}
            className="absolute inset-0 bg-ink/45 backdrop-blur-sm"
          />
          <div
            role="dialog"
            aria-modal="true"
            aria-label="Add contacts"
            className="relative w-full max-w-[560px] rounded-md border border-line bg-surface p-5 shadow-xl"
          >
            <div className="flex items-start justify-between gap-3">
              <div>
                <h2 className="serif text-[19px] leading-snug text-ink">Add contacts</h2>
                <p className="mt-1 text-[12px] leading-relaxed text-muted">
                  Paste a CSV or one person per line. Columns:{' '}
                  <code className="font-mono text-[11.5px]">Name, Email, Institution, Country, Topic</code>.
                  A header row is optional. People already in this campaign or on the
                  do-not-contact list are skipped.
                </p>
              </div>
              <button
                onClick={() => setAddOpen(false)}
                className="rounded-sm p-1.5 text-muted transition hover:bg-wash hover:text-ink"
                aria-label="Close"
              >
                <X className="size-4" />
              </button>
            </div>

            <label className="btn btn-sm mt-3 inline-flex cursor-pointer">
              <Upload className="size-3.5" /> Choose a .csv file
              <input
                type="file"
                accept=".csv,.tsv,.txt,text/csv"
                className="hidden"
                onChange={(event) => {
                  const file = event.target.files?.[0]
                  if (!file) return
                  const reader = new FileReader()
                  reader.onload = () => setAddText(String(reader.result || ''))
                  reader.readAsText(file)
                  event.target.value = ''
                }}
              />
            </label>

            <textarea
              value={addText}
              onChange={(event) => setAddText(event.target.value)}
              rows={9}
              placeholder={'Name, Email, Institution, Country, Topic\nAda Okonkwo, ada@example.edu, Example University, Nigeria, Perovskite'}
              aria-label="Contacts CSV"
              className="field mt-3 h-auto w-full resize-y py-2 font-mono text-[12px] leading-relaxed"
            />

            {addError ? <p className="mt-2 text-[12px] text-bad">{addError}</p> : null}

            <div className="mt-3 flex justify-end gap-2">
              <Button variant="ghost" size="sm" onClick={() => setAddOpen(false)}>
                Cancel
              </Button>
              <Button
                size="sm"
                onClick={submitAddContacts}
                disabled={Boolean(busy) || !addText.trim()}
              >
                <UserPlus className="size-3.5" />{' '}
                {busy === 'add-contacts' ? 'Adding…' : 'Add to campaign'}
              </Button>
            </div>
          </div>
        </div>
      ) : null}

      {/* ----------------------------------------------------- contact panel */}
      {selected ? (
        <div className="fixed inset-0 z-[60] flex">
          <button
            aria-label="Close contact"
            onClick={() => setSelected(null)}
            className="absolute inset-0 bg-ink/45 backdrop-blur-sm"
          />
          <aside className="slide-in relative flex h-full w-full flex-col overflow-hidden bg-surface">
            <header className="flex items-start justify-between gap-4 border-b border-line bg-surface px-4 py-4 sm:px-8 lg:px-12">
              <div className="min-w-0">
                <h2 className="serif truncate text-[22px] font-normal text-ink sm:text-[26px]">{selected.name}</h2>
                <a
                  href={`mailto:${selected.email}`}
                  className="mt-0.5 block truncate font-mono text-[12.5px] text-accent hover:underline"
                >
                  {selected.email}
                </a>
                <p className="mt-0.5 truncate text-[12.5px] text-muted">
                  {selected.institution || 'Institution unknown'}
                  {selected.country ? ` · ${selected.country}` : ''}
                </p>
              </div>
              <button
                onClick={() => setSelected(null)}
                className="rounded-lg p-2 text-muted transition hover:bg-wash hover:text-ink"
                aria-label="Close"
              >
                <X className="size-5" />
              </button>
            </header>

            <div className="flex-1 space-y-5 overflow-y-auto px-4 py-6 sm:px-8 lg:px-12">
              <div className="grid grid-cols-3 gap-3 text-center">
                <div>
                  <div className="num text-[17px] font-semibold text-ink">
                    {num(selected.citation_count)}
                  </div>
                  <div className="text-[11px] text-faint">citations</div>
                </div>
                <div>
                  <div className="num text-[17px] font-semibold text-ink">
                    {num(selected.paper_count)}
                  </div>
                  <div className="text-[11px] text-faint">papers</div>
                </div>
                <div>
                  <div className="num text-[17px] font-semibold text-ink">
                    {selected.followups_sent}
                  </div>
                  <div className="text-[11px] text-faint">follow-ups sent</div>
                </div>
              </div>

              <section className="rounded-sm border border-line bg-paper px-3 py-3">
                <div className="flex flex-wrap items-center gap-2">
                  <h3 className="text-[11px] font-semibold uppercase tracking-[0.06em] text-muted">
                    Quality and checks
                  </h3>
                  {selected.relevance_score !== null && selected.relevance_score !== undefined ? (
                    <span
                      className="ml-auto font-mono text-[12px] text-ink"
                      title="Relevance score from 0 to 1. The goal threshold is shown in Settings → Autonomy."
                    >
                      relevance {pct(selected.relevance_score)}
                    </span>
                  ) : null}
                  {selected.verified === 1 || selected.verified === true ? (
                    <span className="rounded-sm border border-good-line bg-good-soft px-1.5 py-0.5 text-[10.5px] font-medium text-good">
                      Draft verified
                    </span>
                  ) : selected.verified === 0 || selected.verified === false ? (
                    <span className="rounded-sm border border-warn-line bg-warn-soft px-1.5 py-0.5 text-[10.5px] font-medium text-warn">
                      Needs review
                    </span>
                  ) : (
                    <span className="rounded-sm border border-line-strong bg-wash px-1.5 py-0.5 text-[10.5px] font-medium text-muted">
                      Not verified yet
                    </span>
                  )}
                </div>
                {selected.relevance_components &&
                Object.keys(selected.relevance_components).length ? (
                  <div className="mt-2 flex flex-wrap gap-x-4 gap-y-1 text-[11.5px] text-muted">
                    {Object.entries(selected.relevance_components).map(([key, value]) => (
                      <span key={key}>
                        {COMPONENT_LABELS[key] ?? key}:{' '}
                        <span className="font-mono text-ink">{pct(value)}</span>
                      </span>
                    ))}
                  </div>
                ) : (
                  <p className="mt-1.5 text-[11.5px] text-faint">
                    Not scored yet. Goals score contacts before drafting.
                  </p>
                )}
                {selected.email_checks && Object.keys(selected.email_checks).length ? (
                  <div className="mt-2 border-t border-line pt-2 text-[11.5px]">
                    <div className="text-[10.5px] font-semibold uppercase tracking-[0.06em] text-faint">
                      Email checks
                    </div>
                    <div className="mt-1 flex flex-wrap gap-x-4 gap-y-1 text-muted">
                      <span>
                        Syntax:{' '}
                        <span className={selected.email_checks.syntax ? 'text-good' : 'text-bad'}>
                          {selected.email_checks.syntax ? 'valid' : 'invalid'}
                        </span>
                      </span>
                      <span>
                        MX record:{' '}
                        <span
                          className={
                            selected.email_checks.mx === true
                              ? 'text-good'
                              : selected.email_checks.mx === false
                                ? 'text-bad'
                                : 'text-warn'
                          }
                        >
                          {selected.email_checks.mx === true
                            ? 'found'
                            : selected.email_checks.mx === false
                              ? 'missing'
                              : 'unknown'}
                        </span>
                      </span>
                      {selected.email_checks.source_age_days !== undefined &&
                      selected.email_checks.source_age_days !== null ? (
                        <span>
                          Email source age:{' '}
                          <span className="font-mono text-ink">
                            {String(selected.email_checks.source_age_days)} days
                          </span>
                        </span>
                      ) : null}
                    </div>
                    {Array.isArray(selected.email_checks.reasons) &&
                    selected.email_checks.reasons.length ? (
                      <p className="mt-1 text-[11.5px] text-warn">
                        {selected.email_checks.reasons.map(String).join(' · ')}
                      </p>
                    ) : null}
                  </div>
                ) : null}
              </section>

              {selected.reply_at ? (
                <div className="rounded-sm border border-good-line bg-good-soft px-3 py-2.5">
                  <div className="flex items-center gap-2 text-[12px] font-semibold text-good">
                    <MessageSquare className="size-3.5" />
                    Replied {timeAgo(selected.reply_at)}
                    {selected.reply_from ? (
                      <span className="font-normal text-muted">from {selected.reply_from}</span>
                    ) : null}
                  </div>
                  <div className="mt-1.5 flex flex-wrap items-center gap-1.5">
                    <ReplyClassBadge
                      replyClass={selected.reply_class}
                      confidence={selected.reply_confidence}
                    />
                    {selected.reply_class &&
                    (selected.reply_confidence ?? 1) < 0.6 ? (
                      <span className="text-[11px] text-warn">
                        Low confidence — read the reply yourself.
                      </span>
                    ) : null}
                  </div>
                  {selected.reply_snippet ? (
                    <p className="mt-1 text-[12.5px] leading-relaxed text-ink">
                      “{selected.reply_snippet}”
                    </p>
                  ) : null}
                  {selected.handed_off_at ? (
                    <p className="mt-1.5 text-[11.5px] text-muted">
                      Handed to {selected.handed_off_to || 'a person'} {timeAgo(selected.handed_off_at)}
                    </p>
                  ) : (
                    <p className="mt-1.5 text-[11.5px] text-warn">Not handed off yet</p>
                  )}
                </div>
              ) : null}

              {selected.reply_at &&
              !['opted_out', 'do_not_contact', 'bounced'].includes(selected.status) ? (
                <section className="rounded-sm border border-line bg-paper px-3 py-3">
                  <div className="flex flex-wrap items-center gap-2">
                    <h3 className="flex items-center gap-1.5 text-[11px] font-semibold uppercase tracking-[0.06em] text-muted">
                      <Reply className="size-3.5" /> Answer this reply
                    </h3>
                    <Button
                      variant="outline"
                      size="sm"
                      className="ml-auto"
                      onClick={loadReplyDraft}
                      disabled={Boolean(busy)}
                      title="Suggest a subject and body using the campaign identity and writer"
                    >
                      <Sparkles className="size-3.5" />{' '}
                      {busy === `reply-draft-${selected.id}` ? 'Writing…' : 'Draft reply'}
                    </Button>
                  </div>
                  <p className="mt-1 text-[11.5px] leading-relaxed text-faint">
                    Draft a reply, edit it, then send it in the same mail thread. Nothing is sent
                    until you press Send reply.
                  </p>
                  {replyVia ? (
                    <p className="mt-1.5 text-[11.5px] text-accent">{replyVia}</p>
                  ) : null}
                  {replyFeedback ? (
                    <p className="mt-1.5 text-[11.5px] text-good">{replyFeedback}</p>
                  ) : null}
                  <input
                    value={replySubject}
                    onChange={(event) => setReplySubject(event.target.value)}
                    placeholder="Subject"
                    aria-label="Reply subject"
                    className="field mt-2 w-full py-1.5 text-[12.5px]"
                  />
                  <textarea
                    value={replyBody}
                    onChange={(event) => setReplyBody(event.target.value)}
                    placeholder="Write your reply, or press Draft reply for a starting point."
                    aria-label="Reply body"
                    rows={7}
                    className="field mt-2 h-auto w-full resize-y py-2 text-[12.5px] leading-relaxed"
                  />
                  <div className="mt-2 flex justify-end">
                    <Button
                      size="sm"
                      onClick={sendContactReply}
                      disabled={Boolean(busy) || !replySubject.trim() || !replyBody.trim()}
                    >
                      <Send className="size-3.5" />{' '}
                      {busy === `reply-send-${selected.id}` ? 'Sending…' : 'Send reply'}
                    </Button>
                  </div>
                </section>
              ) : null}

              {selected.bounced_at ? (
                <div className="rounded-sm border border-bad-line bg-bad-soft px-3 py-2.5 text-[12.5px] text-bad">
                  This address bounced {timeAgo(selected.bounced_at)} — do not send more mail to it.
                </div>
              ) : null}

              <section>
                <h3 className="mb-2 text-[11px] font-semibold uppercase tracking-[0.06em] text-muted">
                  Status
                </h3>
                <div className="flex flex-wrap items-center gap-2">
                  <select
                    value={statusDraft}
                    onChange={(event) => setStatusDraft(event.target.value)}
                    className="field py-1.5 text-[12.5px]"
                    aria-label="Contact status"
                  >
                    {CONTACT_STATUSES.map((status) => (
                      <option key={status} value={status}>
                        {CONTACT_STATUS_LABELS[status]}
                      </option>
                    ))}
                  </select>
                  <input
                    value={note}
                    onChange={(event) => setNote(event.target.value)}
                    placeholder="Note (optional)"
                    className="field min-w-[140px] flex-1 py-1.5 text-[12.5px]"
                  />
                  <Button
                    size="sm"
                    variant="outline"
                    onClick={applyContactStatus}
                    disabled={Boolean(busy) || statusDraft === selected.status}
                  >
                    Apply
                  </Button>
                </div>
                <p className="mt-1.5 text-[11.5px] leading-relaxed text-faint">
                  Marking a reply, opt-out, bounce or do-not-contact cancels every message still
                  waiting for this person.
                </p>
              </section>

              <section>
                <h3 className="mb-2 text-[11px] font-semibold uppercase tracking-[0.06em] text-muted">
                  Thread ({thread.length})
                </h3>
                {thread.length === 0 ? (
                  <p className="text-[12.5px] text-faint">Nothing has been drafted yet.</p>
                ) : (
                  <ol className="space-y-2">
                    {thread.map((message) => (
                      <li key={message.id} className="rounded-sm border border-line bg-paper px-3 py-2.5">
                        <div className="flex flex-wrap items-center gap-2 text-[11.5px]">
                          <span className="font-semibold uppercase tracking-[0.04em] text-muted">
                            {kindLabel(message)}
                          </span>
                          <MessageChip status={message.status} />
                          <span className="ml-auto text-faint">
                            {message.sent_at
                              ? dateTime(message.sent_at)
                              : timeAgo(message.created_at)}
                          </span>
                        </div>
                        <p className="mt-1 text-[13px] font-medium text-ink">{message.subject}</p>
                        <pre className="mt-1 max-h-[220px] overflow-y-auto whitespace-pre-wrap font-sans text-[12.5px] leading-relaxed text-muted">
                          {message.body}
                        </pre>
                        {message.status === 'draft' || message.status === 'approved' ? (
                          <button
                            onClick={() => {
                              setTab('review')
                              setSelected(null)
                            }}
                            className="mt-1.5 flex items-center gap-1 text-[11.5px] text-accent hover:underline"
                          >
                            <Pencil className="size-3" /> Edit in Review
                          </button>
                        ) : null}
                      </li>
                    ))}
                  </ol>
                )}
              </section>

              <section className="border-t border-line pt-3 text-[11.5px] text-faint">
                Topic: {selected.topic || '—'}
                {selected.orcid ? (
                  <>
                    {' · '}
                    <a
                      href={`https://orcid.org/${selected.orcid}`}
                      target="_blank"
                      rel="noreferrer"
                      className="text-accent hover:underline"
                    >
                      ORCID {selected.orcid}
                    </a>
                  </>
                ) : null}
                <div className="mt-1">
                  Imported {timeAgo(selected.created_at)} · updated {timeAgo(selected.updated_at)}
                </div>
              </section>
            </div>
          </aside>
        </div>
      ) : null}
    </div>
  )
}
