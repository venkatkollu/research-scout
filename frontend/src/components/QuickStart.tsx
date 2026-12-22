import { useEffect, useState } from 'react'
import {
  CheckCircle2,
  Circle,
  Eye,
  EyeOff,
  ListChecks,
  Search,
  Send,
  Settings2,
  Users,
} from 'lucide-react'
import { fetchConnectors, fetchSetupStatus } from '../api'
import type { SetupStatus } from '../api'
import type { Job } from '../types'

const STORAGE_KEY = 'researcher-atlas:quickstart'

function StatusRow({ label, ok }: { label: string; ok: boolean | null | undefined }) {
  const tone =
    ok === true ? 'text-good' : ok === false ? 'text-warn' : 'text-faint'
  return (
    <span className={`inline-flex items-center gap-1 text-[11px] ${tone}`}>
      {ok === true ? (
        <CheckCircle2 className="size-3.5" aria-hidden="true" />
      ) : (
        <Circle className="size-3.5" aria-hidden="true" />
      )}
      {label}
      <span className="sr-only">
        {ok === true ? ' ready' : ok === false ? ' not set' : ''}
      </span>
    </span>
  )
}

/**
 * Plain-language guide from a topic to reviewed invitations. Shown by default until
 * the user hides it; the choice is stored in localStorage.
 */
export function QuickStart({
  history,
  onOpenJob,
  onOpenSettings,
  onOpenOutreach,
  onFocusTopic,
}: {
  history: Job[]
  onOpenJob: (job: Job) => void
  onOpenSettings: () => void
  onOpenOutreach: () => void
  onFocusTopic: () => void
}) {
  const [setup, setSetup] = useState<SetupStatus | null>(null)
  const [mailSend, setMailSend] = useState<boolean | null>(null)
  const [manual, setManual] = useState<'open' | 'closed' | null>(() => {
    const saved = window.localStorage.getItem(STORAGE_KEY)
    return saved === 'open' || saved === 'closed' ? saved : null
  })

  useEffect(() => {
    let cancelled = false
    fetchSetupStatus()
      .then((value) => !cancelled && setSetup(value))
      .catch(() => undefined)
    fetchConnectors()
      .then((value) => !cancelled && setMailSend(Boolean(value.transport?.send)))
      .catch(() => undefined)
    return () => {
      cancelled = true
    }
  }, [])

  const mailReady = mailSend === true || (mailSend === null && Boolean(setup?.smtp_configured))
  const open = manual !== 'closed'

  const setOpen = (next: boolean) => {
    setManual(next ? 'open' : 'closed')
    window.localStorage.setItem(STORAGE_KEY, next ? 'open' : 'closed')
  }

  if (!open) {
    return (
      <div className="mt-4 flex justify-end">
        <button
          type="button"
          onClick={() => setOpen(true)}
          className="inline-flex items-center gap-1.5 text-[12px] text-muted transition hover:text-ink"
        >
          <ListChecks className="size-3.5" aria-hidden="true" />
          How to use Research Scout
        </button>
      </div>
    )
  }

  const latest = history[0]
  const senderOk = setup ? setup.sender_identity_set : null
  const journalOk = setup ? setup.journal_set : null
  const mailOk = setup || mailSend !== null ? mailReady : null

  return (
    <section className="card mt-5 p-5" aria-label="How to use Research Scout">
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div>
          <h2 className="serif text-[18px] leading-snug text-ink">How it works</h2>
          <p className="mt-0.5 max-w-2xl text-[12.5px] leading-relaxed text-muted">
            Four short steps from a topic to reviewed invitations. You can change every
            choice later.
          </p>
        </div>
        <button
          type="button"
          onClick={() => setOpen(false)}
          className="inline-flex items-center gap-1.5 text-[12px] text-muted transition hover:text-ink"
        >
          <EyeOff className="size-3.5" aria-hidden="true" />
          Hide guide
        </button>
      </div>

      <ol className="mt-4 grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
        <li className="flex flex-col rounded-sm border border-line bg-paper p-3.5">
          <span className="flex items-center gap-2 text-[11px] font-semibold uppercase tracking-[0.05em] text-muted">
            <span className="grid size-5 place-items-center rounded-full bg-accent-soft text-[11px] text-accent">
              1
            </span>
            Search a topic
          </span>
          <p className="mt-2 flex-1 text-[12.5px] leading-relaxed text-ink-soft">
            Type a subject, such as “perovskite stability”, and press{' '}
            <span className="font-medium text-ink">Find researchers</span>. Free scholarly
            databases are searched for you.
          </p>
          <button
            type="button"
            onClick={onFocusTopic}
            className="btn btn-sm mt-3 w-fit"
          >
            <Search className="size-3.5" aria-hidden="true" />
            Go to the topic box
          </button>
        </li>

        <li className="flex flex-col rounded-sm border border-line bg-paper p-3.5">
          <span className="flex items-center gap-2 text-[11px] font-semibold uppercase tracking-[0.05em] text-muted">
            <span className="grid size-5 place-items-center rounded-full bg-accent-soft text-[11px] text-accent">
              2
            </span>
            Review the people
          </span>
          <p className="mt-2 flex-1 text-[12.5px] leading-relaxed text-ink-soft">
            Click a name to see papers, institution, country and any published email.
            Each detail shows where it came from.
          </p>
          {latest ? (
            <button
              type="button"
              onClick={() => onOpenJob(latest)}
              className="btn btn-sm mt-3 w-fit"
            >
              <Users className="size-3.5" aria-hidden="true" />
              Open last search
            </button>
          ) : (
            <p className="mt-3 text-[11px] text-faint">
              Results open here after your first search.
            </p>
          )}
        </li>

        <li className="flex flex-col rounded-sm border border-line bg-paper p-3.5">
          <span className="flex items-center gap-2 text-[11px] font-semibold uppercase tracking-[0.05em] text-muted">
            <span className="grid size-5 place-items-center rounded-full bg-accent-soft text-[11px] text-accent">
              3
            </span>
            Add sending details
          </span>
          <p className="mt-2 text-[12.5px] leading-relaxed text-ink-soft">
            Add your name, journal and an email connection. Gmail or your own mail server
            both work.
          </p>
          <div className="mt-2 flex flex-wrap gap-x-3 gap-y-1">
            <StatusRow label="Your name" ok={senderOk} />
            <StatusRow label="Journal" ok={journalOk} />
            <StatusRow label="Email" ok={mailOk} />
          </div>
          <button
            type="button"
            onClick={onOpenSettings}
            className="btn btn-sm mt-3 w-fit"
          >
            <Settings2 className="size-3.5" aria-hidden="true" />
            Open settings
          </button>
        </li>

        <li className="flex flex-col rounded-sm border border-line bg-paper p-3.5">
          <span className="flex items-center gap-2 text-[11px] font-semibold uppercase tracking-[0.05em] text-muted">
            <span className="grid size-5 place-items-center rounded-full bg-accent-soft text-[11px] text-accent">
              4
            </span>
            Send invitations
          </span>
          <p className="mt-2 flex-1 text-[12.5px] leading-relaxed text-ink-soft">
            On a results page, press{' '}
            <span className="font-medium text-ink">Start outreach</span>. Read and edit
            every draft before you approve and send.
          </p>
          <button
            type="button"
            onClick={onOpenOutreach}
            className="btn btn-sm mt-3 w-fit"
          >
            <Send className="size-3.5" aria-hidden="true" />
            Open outreach
          </button>
        </li>
      </ol>

      <p className="mt-3 flex items-center gap-1.5 text-[11px] text-faint">
        <Eye className="size-3.5" aria-hidden="true" />
        Nothing is sent without your approval. An AI writer is optional; drafts fall back
        to your saved template.
      </p>
    </section>
  )
}
