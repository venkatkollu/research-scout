import { useEffect, useMemo, useRef, useState, type ReactNode } from 'react'
import {
  ArrowDown,
  ArrowUp,
  ArrowUpDown,
  BookOpen,
  Copy,
  Download,
  ExternalLink,
  FileText,
  Globe2,
  History,
  Loader2,
  Mail,
  MailPlus,
  MailX,
  Search,
  Send,
  Table2,
  X,
} from 'lucide-react'
import {
  exportUrl,
  fetchEmailFinder,
  fetchJob,
  fetchResults,
  fetchVenues,
  pushJobToSheets,
  startEmailFinder,
  type EmailFinderStatus,
} from '../api'
import {
  duration,
  nameKey,
  num,
  OA_STATUS_LABELS,
  ordinal,
  sourceLabel,
  splitList,
  VENUE_TYPE_LABELS,
  VENUE_URL_SOURCE_LABELS,
} from '../lib/format'
import { copyText } from '../lib/brief'
import type { Coverage, Job, Paper, Researcher, Venue, VenueRef } from '../types'
import { Badge, Button, CountryCell, EmailCell, EmptyState } from './ui'
import { CoveragePanel } from './CoveragePanel'
import { EvidenceDrawer } from './EvidenceDrawer'
import { VenueDrawer } from './VenueDrawer'

type Tab = 'researchers' | 'papers' | 'venues' | 'coverage'
type ResearcherSortKey = 'full_name' | 'paper_count' | 'citation_count' | 'country'
type PaperSortKey = 'title' | 'year' | 'citation_count'
type VenueSortKey = 'display_name' | 'papers_in_run' | 'works_count' | 'cited_by_count' | 'h_index'

const PAGE_SIZES = [25, 50, 100]

/** Outreach batch sizes: 300 × 10 or 600 × 5 over a 3,000-person run. */
const BATCH_SIZES = [100, 300, 500, 600, 1000]
const DEFAULT_BATCH_SIZE = 300
const BATCH_SIZE_KEY = 'researcher-atlas:batch-size'
const EMAIL_FIRST_KEY = 'researcher-atlas:email-first'

const SORT_LABELS: Record<string, string> = {
  full_name: 'name',
  paper_count: 'papers',
  citation_count: 'citations',
  country: 'country',
  title: 'title',
  year: 'year',
  display_name: 'venue',
  papers_in_run: 'papers in run',
  works_count: 'works',
  cited_by_count: 'citations',
  h_index: 'h-index',
}

const sortPhrase = (key: string, direction: 'asc' | 'desc') => {
  if (key === 'full_name' || key === 'title' || key === 'country' || key === 'display_name') {
    return direction === 'asc' ? 'A–Z' : 'Z–A'
  }
  return direction === 'desc' ? 'highest first' : 'lowest first'
}

function Pagination({
  page,
  pageSize,
  total,
  onPage,
  onPageSize,
}: {
  page: number
  pageSize: number
  total: number
  onPage: (page: number) => void
  onPageSize: (size: number) => void
}) {
  const totalPages = Math.max(1, Math.ceil(total / pageSize))
  const start = total === 0 ? 0 : (page - 1) * pageSize + 1
  const end = Math.min(page * pageSize, total)

  const pages: (number | '…')[] = []
  for (let index = 1; index <= totalPages; index += 1) {
    if (index === 1 || index === totalPages || Math.abs(index - page) <= 1) pages.push(index)
    else if (pages[pages.length - 1] !== '…') pages.push('…')
  }

  return (
    <div className="flex flex-wrap items-center justify-between gap-3 px-1 pt-3 text-[12px] text-muted">
      <div className="flex items-center gap-3">
        <span className="num">
          {start}–{end} of {num(total)}
        </span>
        <label className="flex items-center gap-1.5">
          <span className="text-faint">Rows</span>
          <select
            value={pageSize}
            onChange={(event) => onPageSize(Number(event.target.value))}
            className="field h-7 px-1.5 text-[12px]"
            aria-label="Rows per page"
          >
            {PAGE_SIZES.map((size) => (
              <option key={size} value={size}>
                {size}
              </option>
            ))}
          </select>
        </label>
      </div>

      <div className="flex items-center gap-1">
        <button
          type="button"
          onClick={() => onPage(page - 1)}
          disabled={page <= 1}
          className="h-7 min-w-7 rounded-sm border border-line-strong bg-surface px-1.5 text-[12px] text-ink transition hover:bg-wash disabled:cursor-not-allowed disabled:opacity-40"
          aria-label="Previous page"
        >
          ‹
        </button>
        {pages.map((item, index) =>
          item === '…' ? (
            <span key={`gap-${index}`} className="px-1 text-muted">
              …
            </span>
          ) : (
            <button
              key={item}
              type="button"
              onClick={() => onPage(item)}
              aria-current={item === page ? 'page' : undefined}
              className={`h-7 min-w-7 rounded-sm border px-1.5 text-[12px] transition ${
                item === page
                  ? 'border-accent bg-accent text-white'
                  : 'border-line-strong bg-surface text-ink hover:bg-wash'
              }`}
            >
              {item}
            </button>
          ),
        )}
        <button
          type="button"
          onClick={() => onPage(page + 1)}
          disabled={page >= totalPages}
          className="h-7 min-w-7 rounded-sm border border-line-strong bg-surface px-1.5 text-[12px] text-ink transition hover:bg-wash disabled:cursor-not-allowed disabled:opacity-40"
          aria-label="Next page"
        >
          ›
        </button>
      </div>
    </div>
  )
}

function BatchBar({
  batch,
  batchCount,
  batchSize,
  total,
  batchRows,
  withEmail,
  missing,
  filteredWithEmail,
  fullSets,
  emailFirst,
  finder,
  finderError,
  copiedEmails,
  onBatch,
  onBatchSize,
  onEmailFirst,
  onCopyEmails,
  onCsv,
  onFindEmails,
  onFindEmailsAll,
}: {
  batch: number
  batchCount: number
  batchSize: number
  total: number
  batchRows: Researcher[]
  withEmail: number
  missing: number
  filteredWithEmail: number
  fullSets: number
  emailFirst: boolean
  finder: EmailFinderStatus | null
  finderError: string | null
  copiedEmails: boolean
  onBatch: (batch: number) => void
  onBatchSize: (size: number) => void
  onEmailFirst: () => void
  onCopyEmails: () => void
  onCsv: () => void
  onFindEmails: () => void
  onFindEmailsAll: () => void
}) {
  const start = (batch - 1) * batchSize
  const end = start + batchRows.length
  const gained = finder && finder.after != null && finder.before != null ? finder.after - finder.before : 0
  const lastLog = finder?.log?.length ? finder.log[finder.log.length - 1] : ''

  return (
    <div className="flex flex-wrap items-center gap-x-4 gap-y-2 px-1 pt-3 text-[12px] text-muted">
      <div className="flex items-center gap-1.5">
        <span className="text-faint">Batch</span>
        <button
          type="button"
          onClick={() => onBatch(batch - 1)}
          disabled={batch <= 1}
          className="h-7 min-w-7 rounded-sm border border-line-strong bg-surface px-1.5 text-[12px] transition hover:bg-wash disabled:cursor-not-allowed disabled:opacity-40"
          aria-label="Previous batch"
        >
          ‹
        </button>
        <select
          value={batch}
          onChange={(event) => onBatch(Number(event.target.value))}
          className="field h-7 px-1.5 text-[12px]"
          aria-label="Jump to batch"
        >
          {Array.from({ length: batchCount }, (_, index) => index + 1).map((item) => (
            <option key={item} value={item}>
              {item} / {batchCount}
            </option>
          ))}
        </select>
        <button
          type="button"
          onClick={() => onBatch(batch + 1)}
          disabled={batch >= batchCount}
          className="h-7 min-w-7 rounded-sm border border-line-strong bg-surface px-1.5 text-[12px] transition hover:bg-wash disabled:cursor-not-allowed disabled:opacity-40"
          aria-label="Next batch"
        >
          ›
        </button>
        <span className="num">
          {num(start + 1)}–{num(end)} of {num(total)}
        </span>
      </div>

      <label className="flex items-center gap-1.5">
        <span className="text-faint">Batch size</span>
        <select
          value={batchSize}
          onChange={(event) => onBatchSize(Number(event.target.value))}
          className="field h-7 px-1.5 text-[12px]"
          aria-label="Researchers per batch"
        >
          {BATCH_SIZES.map((size) => (
            <option key={size} value={size}>
              {size}
            </option>
          ))}
        </select>
      </label>

      <button
        type="button"
        onClick={onEmailFirst}
        aria-pressed={emailFirst}
        title="Keep everyone with a published email ahead of everyone without, so each full batch is contactable"
        className={`inline-flex h-7 items-center gap-1.5 rounded-sm border px-2 text-[12px] transition ${
          emailFirst
            ? 'border-accent bg-accent-soft text-accent'
            : 'border-line-strong bg-paper text-muted hover:text-ink'
        }`}
      >
        <Mail className="size-3.5" />
        Email first
      </button>

      <span
        className="num"
        title="Researchers in the current filter with a published email, grouped into full batches"
      >
        {num(filteredWithEmail)} with email →{' '}
        <strong className="font-semibold text-ink">
          {num(fullSets)} full set{fullSets === 1 ? '' : 's'} of {batchSize}
        </strong>
        {emailFirst ? <span className="text-faint"> · contactable first</span> : null}
      </span>

      <span className="num" title="Researchers in this batch with a published email">
        {withEmail}/{batchRows.length} with email
        {missing ? <span className="text-faint"> · {num(missing)} missing in run</span> : null}
        {gained > 0 && finder && !finder.running ? (
          <span className="text-good"> · +{gained} found</span>
        ) : null}
      </span>

      {finder?.running && lastLog ? (
        <span className="num max-w-64 truncate text-faint" title={lastLog}>
          <Loader2 className="mr-1 inline size-3 animate-spin align-[-2px]" />
          {lastLog}
        </span>
      ) : null}

      {finderError ? <span className="text-bad">{finderError}</span> : null}

      <div className="ml-auto flex flex-wrap items-center gap-1.5">
        <button
          type="button"
          onClick={onCopyEmails}
          disabled={!withEmail}
          title="Copy every email in this batch, one per line"
          className="btn btn-ghost btn-sm disabled:cursor-not-allowed disabled:opacity-40"
        >
          <Copy className="size-3.5" />
          {copiedEmails ? 'Copied' : `Copy emails (${withEmail})`}
        </button>
        <button
          type="button"
          onClick={onCsv}
          disabled={!batchRows.length}
          title="Download this batch as a CSV"
          className="btn btn-ghost btn-sm disabled:cursor-not-allowed disabled:opacity-40"
        >
          <Download className="size-3.5" /> Batch CSV
        </button>
        <button
          type="button"
          onClick={onFindEmails}
          disabled={Boolean(finder?.running)}
          title="Re-run every free email source over this run (normal caps) and write new addresses back"
          className="btn btn-ghost btn-sm disabled:cursor-not-allowed disabled:opacity-70"
        >
          {finder?.running ? (
            <>
              <Loader2 className="size-3.5 animate-spin" /> Checking sources…
            </>
          ) : (
            <>
              <Mail className="size-3.5" /> Find missing emails
            </>
          )}
        </button>
        <button
          type="button"
          onClick={onFindEmailsAll}
          disabled={Boolean(finder?.running)}
          title="No-caps sweep: every free source at full depth over every researcher still missing an address"
          className="btn btn-primary btn-sm disabled:cursor-not-allowed disabled:opacity-70"
        >
          <MailPlus className="size-3.5" /> Deep sweep (no caps)
        </button>
      </div>
    </div>
  )
}

function HeadCell({
  children,
  align = 'left',
  className = '',
  sort,
}: {
  children: ReactNode
  align?: 'left' | 'right'
  className?: string
  sort?: 'ascending' | 'descending' | 'none'
}) {
  return (
    <th
      scope="col"
      aria-sort={sort}
      className={`sticky top-0 z-10 whitespace-nowrap border-b-2 border-ink bg-surface px-3 py-2.5 text-[10.5px] font-semibold uppercase tracking-[0.07em] text-muted ${
        align === 'right' ? 'text-right' : 'text-left'
      } ${className}`}
    >
      {children}
    </th>
  )
}

function SortHeader<K extends string>({
  label,
  sortKey,
  active,
  direction,
  onClick,
  align = 'left',
  className = '',
}: {
  label: string
  sortKey: K
  active: K
  direction: 'asc' | 'desc'
  onClick: (key: K) => void
  align?: 'left' | 'right'
  className?: string
}) {
  const isActive = active === sortKey
  return (
    <HeadCell
      align={align}
      className={className}
      sort={isActive ? (direction === 'desc' ? 'descending' : 'ascending') : 'none'}
    >
      <button
        type="button"
        onClick={() => onClick(sortKey)}
        className={`inline-flex items-center gap-1 transition hover:text-ink ${
          isActive ? 'text-ink' : ''
        } ${align === 'right' ? 'flex-row-reverse' : ''}`}
      >
        {label}
        {isActive ? (
          direction === 'desc' ? (
            <ArrowDown className="size-3" />
          ) : (
            <ArrowUp className="size-3" />
          )
        ) : (
          <ArrowUpDown className="size-3 opacity-30" />
        )}
      </button>
    </HeadCell>
  )
}

const candidateCount = (value: string): number => {
  try {
    const parsed = JSON.parse(value || '[]')
    return Array.isArray(parsed) ? parsed.length : 0
  } catch {
    return 0
  }
}

function VenueCell({ venue, raw }: { venue?: VenueRef | null; raw?: string }) {
  if (!venue) {
    return (
      <span className="text-[12px] text-line-strong" title={raw || ''}>
        {raw || '—'}
      </span>
    )
  }
  const candidates = venue.candidates?.length ?? 0
  const label = venue.ambiguous
    ? `${venue.display_name} (${candidates || '?'} possible matches)`
    : venue.display_name
  const source = venue.url_source
    ? VENUE_URL_SOURCE_LABELS[venue.url_source] ?? venue.url_source
    : ''
  return (
    <div className="min-w-0">
      <div
        className={`truncate ${venue.ambiguous ? 'text-muted' : 'text-ink'}`}
        title={raw || venue.display_name}
      >
        {label}
      </div>
      <div className="mt-0.5 flex flex-wrap items-center gap-1">
        <Badge>{VENUE_TYPE_LABELS[venue.venue_type] ?? venue.venue_type ?? 'Venue'}</Badge>
        {venue.is_diamond === true ? (
          <Badge title="Open access with no APC evidenced">Diamond</Badge>
        ) : venue.oa_status && venue.oa_status !== 'unknown' ? (
          <Badge>{OA_STATUS_LABELS[venue.oa_status] ?? venue.oa_status}</Badge>
        ) : null}
        {venue.homepage_url ? (
          <a
            href={venue.homepage_url}
            target="_blank"
            rel="noreferrer"
            onClick={(event) => event.stopPropagation()}
            title={`${venue.homepage_url}${source ? ` · ${source}` : ''}${
              venue.url_status ? ` · ${venue.url_status}` : ''
            }`}
            className="inline-flex items-center gap-0.5 text-[10.5px] text-accent hover:underline"
          >
            site <ExternalLink className="size-2.5" />
          </a>
        ) : null}
      </div>
      {raw && raw !== venue.display_name ? (
        <div className="mt-0.5 truncate text-[10px] text-faint" title={raw}>
          as “{raw}”
        </div>
      ) : null}
    </div>
  )
}

export function ResultsView({
  jobId,
  onNewSearch,
  onStartOutreach,
  savedNotice,
}: {
  jobId: string
  onNewSearch: () => void
  onStartOutreach?: () => void
  savedNotice?: string | null
}) {
  const [tab, setTab] = useState<Tab>('researchers')
  const [job, setJob] = useState<Job | null>(null)
  const [researchers, setResearchers] = useState<Researcher[]>([])
  const [papers, setPapers] = useState<Paper[]>([])
  const [venues, setVenues] = useState<Venue[]>([])
  const [papersLoadedFor, setPapersLoadedFor] = useState('')
  const [venuesLoadedFor, setVenuesLoadedFor] = useState('')
  const [coverage, setCoverage] = useState<Coverage | null>(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)

  const [query, setQuery] = useState('')
  const [country, setCountry] = useState('')
  const [minPapers, setMinPapers] = useState(1)
  const [confidentOnly, setConfidentOnly] = useState(false)
  const [hasEmailOnly, setHasEmailOnly] = useState(false)
  const [venueType, setVenueType] = useState('')
  const [diamondOnly, setDiamondOnly] = useState(false)
  const [hasUrlOnly, setHasUrlOnly] = useState(false)
  const [researcherSort, setResearcherSort] = useState<{
    key: ResearcherSortKey
    dir: 'asc' | 'desc'
  }>({ key: 'citation_count', dir: 'desc' })
  const [paperSort, setPaperSort] = useState<{ key: PaperSortKey; dir: 'asc' | 'desc' }>({
    key: 'citation_count',
    dir: 'desc',
  })
  const [venueSort, setVenueSort] = useState<{ key: VenueSortKey; dir: 'asc' | 'desc' }>({
    key: 'papers_in_run',
    dir: 'desc',
  })
  const [page, setPage] = useState(1)
  const [pageSize, setPageSize] = useState(50)
  const [batch, setBatch] = useState(1)
  // Paging into a long table should start at the top of the table, not wherever the
  // previous page happened to be scrolled to.
  const tableRef = useRef<HTMLDivElement>(null)
  const [batchSize, setBatchSize] = useState<number>(() => {
    try {
      const saved = Number(window.localStorage.getItem(BATCH_SIZE_KEY))
      return BATCH_SIZES.includes(saved) ? saved : DEFAULT_BATCH_SIZE
    } catch {
      return DEFAULT_BATCH_SIZE
    }
  })
  const [missingEmailOnly, setMissingEmailOnly] = useState(false)
  // Email is mandatory for outreach: put contactable researchers first so every
  // full batch of N is a set you can actually write to.
  const [emailFirst, setEmailFirst] = useState<boolean>(() => {
    try {
      return window.localStorage.getItem(EMAIL_FIRST_KEY) !== '0'
    } catch {
      return true
    }
  })
  const [finder, setFinder] = useState<EmailFinderStatus | null>(null)
  const [finderError, setFinderError] = useState<string | null>(null)
  const [sheetBusy, setSheetBusy] = useState(false)
  const [sheetMsg, setSheetMsg] = useState<string | null>(null)
  const [copiedEmails, setCopiedEmails] = useState(false)
  const [reloadKey, setReloadKey] = useState(0)
  const [selected, setSelected] = useState<Researcher | null>(null)
  const [selectedVenue, setSelectedVenue] = useState<Venue | null>(null)

  useEffect(() => {
    try {
      window.localStorage.setItem(BATCH_SIZE_KEY, String(batchSize))
    } catch {
      /* private mode — the default applies next time */
    }
  }, [batchSize])

  useEffect(() => {
    try {
      window.localStorage.setItem(EMAIL_FIRST_KEY, emailFirst ? '1' : '0')
    } catch {
      /* private mode — the default applies next time */
    }
  }, [emailFirst])

  useEffect(() => {
    let cancelled = false
    setLoading(true)
    Promise.all([
      fetchResults(jobId, 'researchers'),
      fetchJob(jobId),
    ])
      .then(([people, detail]) => {
        if (cancelled) return
        setResearchers(people.rows as Researcher[])
        setCoverage(people.coverage ?? null)
        setJob(detail)
      })
      .catch((err: Error) => !cancelled && setError(err.message))
      .finally(() => !cancelled && setLoading(false))
    return () => {
      cancelled = true
    }
  }, [jobId, reloadKey])

  // Paper rows are by far the largest result payload. Fetch them only when that tab
  // is opened; the first useful researcher view can then render without waiting for
  // a second full table to download and decode.
  const loadMarker = `${jobId}:${reloadKey}`
  useEffect(() => {
    if (tab !== 'papers' || papersLoadedFor === loadMarker) return
    let cancelled = false
    setLoading(true)
    fetchResults(jobId, 'papers')
      .then((response) => {
        if (!cancelled) {
          setPapers(response.rows as Paper[])
          setPapersLoadedFor(loadMarker)
        }
      })
      .catch((err: Error) => !cancelled && setError(err.message))
      .finally(() => !cancelled && setLoading(false))
    return () => { cancelled = true }
  }, [jobId, tab, reloadKey, loadMarker, papersLoadedFor])

  useEffect(() => {
    if (tab !== 'venues' || venuesLoadedFor === loadMarker) return
    let cancelled = false
    setLoading(true)
    Promise.all([fetchVenues(jobId), fetchResults(jobId, 'papers')])
      .then(([response, paperResponse]) => {
        if (!cancelled) {
          setVenues(response.rows)
          setVenuesLoadedFor(loadMarker)
          setPapers(paperResponse.rows as Paper[])
          setPapersLoadedFor(loadMarker)
        }
      })
      .catch((err: Error) => !cancelled && setError(err.message))
      .finally(() => !cancelled && setLoading(false))
    return () => { cancelled = true }
  }, [jobId, tab, reloadKey, loadMarker, venuesLoadedFor])

  useEffect(() => {
    const node = tableRef.current
    if (node) node.scrollTop = 0
  }, [page, batch, tab])

  // Escape closes the top drawer. Without it the only way out of a researcher panel
  // opened from the venue panel is the mouse.
  useEffect(() => {
    if (!selected && !selectedVenue) return
    const onKey = (event: KeyboardEvent) => {
      if (event.key !== 'Escape') return
      if (selected) setSelected(null)
      else setSelectedVenue(null)
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [selected, selectedVenue])

  useEffect(() => {
    setPage(1)
    setBatch(1)
  }, [
    query,
    country,
    minPapers,
    confidentOnly,
    hasEmailOnly,
    missingEmailOnly,
    venueType,
    diamondOnly,
    hasUrlOnly,
    tab,
    researcherSort,
    paperSort,
    venueSort,
    pageSize,
    batchSize,
    emailFirst,
  ])

  const countries = useMemo(() => {
    const counts = new Map<string, { code: string; name: string; count: number }>()
    for (const person of researchers) {
      if (!person.country_code) continue
      const existing = counts.get(person.country_code)
      if (existing) existing.count += 1
      else counts.set(person.country_code, { code: person.country_code, name: person.country, count: 1 })
    }
    return [...counts.values()].sort((a, b) => b.count - a.count)
  }, [researchers])

  const countryNames = useMemo(
    () => new Map(countries.map((item) => [item.code, item.name])),
    [countries],
  )

  const withEmail = useMemo(
    () => researchers.filter((person) => person.email_public).length,
    [researchers],
  )
  const papersWithEmail = useMemo(
    () => papers.filter((paper) => paper.author_email).length,
    [papers],
  )
  const venuesWithUrl = useMemo(
    () => venues.filter((venue) => venue.homepage_url).length,
    [venues],
  )
  const diamondVenues = useMemo(
    () => venues.filter((venue) => venue.is_diamond === true).length,
    [venues],
  )
  const emailCount = tab === 'papers' ? papersWithEmail : withEmail
  const emailPct = researchers.length ? Math.round((100 * withEmail) / researchers.length) : 0
  const missingEmail = researchers.length - withEmail
  const finderRunning = Boolean(finder?.running)

  // Poll the email finder while it runs; when it stops, reload to pick up new addresses.
  useEffect(() => {
    if (!finderRunning) return
    const timer = window.setInterval(() => {
      fetchEmailFinder(jobId)
        .then((status) => {
          setFinder(status)
          if (!status.running) setReloadKey((key) => key + 1)
        })
        .catch(() => undefined)
    }, 2500)
    return () => window.clearInterval(timer)
  }, [finderRunning, jobId])

  const filteredResearchers = useMemo(() => {
    const needle = query.trim().toLowerCase()
    const rows = researchers.filter((person) => {
      if (country && person.country_code !== country) return false
      if (person.paper_count < minPapers) return false
      if (confidentOnly && (person.country_confidence ?? 0) < 0.8) return false
      if (hasEmailOnly && !person.email_public) return false
      if (missingEmailOnly && person.email_public) return false
      if (!needle) return true
      return `${person.full_name} ${person.institution} ${person.email_public} ${person.topics} ${person.country}`
        .toLowerCase()
        .includes(needle)
    })
    const direction = researcherSort.dir === 'asc' ? 1 : -1
    const sorted = [...rows].sort((a, b) => {
      if (researcherSort.key === 'full_name') return a.full_name.localeCompare(b.full_name) * direction
      if (researcherSort.key === 'country') return a.country.localeCompare(b.country) * direction
      if (researcherSort.key === 'paper_count') return (a.paper_count - b.paper_count) * direction
      return (a.citation_count - b.citation_count) * direction
    })
    // Email-first: keep the chosen sort inside each group, but push everyone
    // with a published address ahead of everyone without one, so batch 1..N are
    // all contactable until the with-email pool runs out.
    if (!emailFirst || missingEmailOnly) return sorted
    const contactable: Researcher[] = []
    const rest: Researcher[] = []
    for (const person of sorted) (person.email_public ? contactable : rest).push(person)
    return contactable.length && rest.length ? [...contactable, ...rest] : sorted
  }, [researchers, query, country, minPapers, confidentOnly, hasEmailOnly, missingEmailOnly, emailFirst, researcherSort])

  const filteredPapers = useMemo(() => {
    const needle = query.trim().toLowerCase()
    const rows = papers.filter((paper) => {
      if (country && paper.author_country_code !== country) return false
      if (hasEmailOnly && !paper.author_email) return false
      if (!needle) return true
      return `${paper.title} ${paper.author_name} ${paper.author_email} ${paper.venue} ${paper.primary_topic}`
        .toLowerCase()
        .includes(needle)
    })
    const direction = paperSort.dir === 'asc' ? 1 : -1
    return [...rows].sort((a, b) => {
      if (paperSort.key === 'title') return a.title.localeCompare(b.title) * direction
      if (paperSort.key === 'year') {
        return ((Number(a.year) || 0) - (Number(b.year) || 0)) * direction
      }
      return (a.citation_count - b.citation_count) * direction
    })
  }, [papers, query, country, hasEmailOnly, paperSort])

  const filteredVenues = useMemo(() => {
    const needle = query.trim().toLowerCase()
    const rows = venues.filter((venue) => {
      if (venueType && venue.venue_type !== venueType) return false
      if (diamondOnly && venue.is_diamond !== true) return false
      if (hasUrlOnly && !venue.homepage_url) return false
      if (!needle) return true
      return `${venue.display_name} ${venue.aliases} ${venue.publisher} ${venue.topics}`
        .toLowerCase()
        .includes(needle)
    })
    const direction = venueSort.dir === 'asc' ? 1 : -1
    return [...rows].sort((a, b) => {
      if (venueSort.key === 'display_name') {
        return a.display_name.localeCompare(b.display_name) * direction
      }
      return ((a[venueSort.key] ?? 0) - (b[venueSort.key] ?? 0)) * direction
    })
  }, [venues, query, venueType, diamondOnly, hasUrlOnly, venueSort])

  const sortResearchersBy = (key: ResearcherSortKey) =>
    setResearcherSort((current) =>
      current.key === key
        ? { key, dir: current.dir === 'desc' ? 'asc' : 'desc' }
        : { key, dir: key === 'full_name' || key === 'country' ? 'asc' : 'desc' },
    )

  const sortPapersBy = (key: PaperSortKey) =>
    setPaperSort((current) =>
      current.key === key
        ? { key, dir: current.dir === 'desc' ? 'asc' : 'desc' }
        : { key, dir: key === 'title' ? 'asc' : 'desc' },
    )

  const sortVenuesBy = (key: VenueSortKey) =>
    setVenueSort((current) =>
      current.key === key
        ? { key, dir: current.dir === 'desc' ? 'asc' : 'desc' }
        : { key, dir: key === 'display_name' ? 'asc' : 'desc' },
    )

  const researchersByVenue = useMemo(() => {
    const map = new Map<string, Researcher[]>()
    for (const person of researchers) {
      for (const venueId of splitList(person._venue_ids ?? '', ';')) {
        const list = map.get(venueId)
        if (list) list.push(person)
        else map.set(venueId, [person])
      }
    }
    return map
  }, [researchers])

  const papersByVenue = useMemo(() => {
    const map = new Map<string, Paper[]>()
    for (const paper of papers) {
      if (!paper.venue_id) continue
      const list = map.get(paper.venue_id)
      if (list) list.push(paper)
      else map.set(paper.venue_id, [paper])
    }
    return map
  }, [papers])

  // Researchers for the open venue. Runs that carry venue links use them directly;
  // older runs fall back to matching this venue's authors against researcher names.
  const venueResearchers = useMemo(() => {
    if (!selectedVenue) return []
    const direct = researchersByVenue.get(selectedVenue.venue_id)
    if (direct?.length) return direct
    const rows = papersByVenue.get(selectedVenue.venue_id) ?? []
    if (!rows.length) return []
    const byName = new Map<string, Researcher>()
    for (const person of researchers) {
      const key = nameKey(person.full_name)
      if (key && !byName.has(key)) byName.set(key, person)
    }
    for (const person of researchers) {
      for (const variant of splitList(person.name_variants, ';')) {
        const key = nameKey(variant)
        if (key && !byName.has(key)) byName.set(key, person)
      }
    }
    const seen = new Set<string>()
    const out: Researcher[] = []
    for (const row of rows) {
      const person = byName.get(nameKey(row.author_name))
      if (person && !seen.has(person.researcher_id)) {
        seen.add(person.researcher_id)
        out.push(person)
      }
    }
    return out
  }, [selectedVenue, researchersByVenue, papersByVenue, researchers])

  const stats = job?.stats
  const activeRows =
    tab === 'papers' ? filteredPapers : tab === 'venues' ? filteredVenues : filteredResearchers
  const pageRows = activeRows.slice((page - 1) * pageSize, page * pageSize)

  // Outreach batches: the researchers table walks the filtered run in fixed-size
  // chunks (300 × 10 or 600 × 5), independent of row-size paging elsewhere.
  const batchCount = Math.max(1, Math.ceil(filteredResearchers.length / batchSize))
  const safeBatch = Math.min(batch, batchCount)
  const batchStart = (safeBatch - 1) * batchSize
  const batchRows = filteredResearchers.slice(batchStart, batchStart + batchSize)
  const batchWithEmail = batchRows.filter((person) => person.email_public).length
  // How many complete, fully-contactable sets the current filter yields:
  // 900 people with an email at size 300 = 3 ready sets.
  const filteredWithEmail = useMemo(
    () => filteredResearchers.filter((person) => person.email_public).length,
    [filteredResearchers],
  )
  const fullSets = Math.floor(filteredWithEmail / batchSize)
  // An empty table with "with email" on is a dead end worth explaining: the run did
  // find people, they just publish no address.
  const blockedOnEmail =
    hasEmailOnly && researchers.length > 0 && researchers.some((person) => !person.email_public)
  const rowOffset = tab === 'researchers' ? batchStart : (page - 1) * pageSize

  const startFinder = async (options: { all?: boolean } = {}) => {
    setFinderError(null)
    try {
      const status = await startEmailFinder(jobId, options)
      setFinder(status)
      if (!status.running) setReloadKey((key) => key + 1)
    } catch (err) {
      setFinderError(err instanceof Error ? err.message.slice(0, 140) : 'Finder failed to start')
    }
  }

  const copyBatchEmails = async () => {
    const emails = batchRows.map((person) => person.email_public).filter(Boolean)
    if (!emails.length) return
    if (await copyText(emails.join('\n'))) {
      setCopiedEmails(true)
      window.setTimeout(() => setCopiedEmails(false), 1500)
    }
  }

  const downloadBatchCsv = () => {
    if (!batchRows.length) return
    const columns = Object.keys(batchRows[0]).filter((key) => !key.startsWith('_'))
    const escape = (value: unknown): string => {
      const text = value == null ? '' : String(value)
      return /[",\n\r]/.test(text) ? `"${text.replace(/"/g, '""')}"` : text
    }
    const csv =
      '\ufeff' +
      [
        columns.join(','),
        ...batchRows.map((row) =>
          columns
            .map((column) => escape((row as unknown as Record<string, unknown>)[column]))
            .join(','),
        ),
      ].join('\r\n')
    const url = URL.createObjectURL(new Blob([csv], { type: 'text/csv;charset=utf-8' }))
    const link = document.createElement('a')
    link.href = url
    link.download = `${jobId}-batch-${safeBatch}.csv`
    link.click()
    URL.revokeObjectURL(url)
  }
  const filtersActive = Boolean(
    query ||
      country ||
      hasEmailOnly ||
      missingEmailOnly ||
      venueType ||
      diamondOnly ||
      hasUrlOnly ||
      (tab === 'researchers' && (minPapers > 1 || confidentOnly)),
  )
  const countriesResolved = countries.length
  const sourcesOk = stats?.sources_ok ?? coverage?.sources.filter((item) => item.status === 'ok').length ?? 0
  const sourcesTotal = stats?.sources_total ?? coverage?.sources.length ?? 0
  const countryPct = stats?.country_pct ?? coverage?.authors.pct_country ?? 0

  const activeSort =
    tab === 'papers' ? paperSort : tab === 'venues' ? venueSort : researcherSort
  const activeSortLabel = SORT_LABELS[activeSort.key] ?? activeSort.key

  const resetFilters = () => {
    setQuery('')
    setCountry('')
    setMinPapers(1)
    setConfidentOnly(false)
    setHasEmailOnly(false)
    setMissingEmailOnly(false)
    setVenueType('')
    setDiamondOnly(false)
    setHasUrlOnly(false)
  }

  return (
    <div>
      <div className="border-b border-line bg-surface">
        <div className="w-full px-4 pb-0 pt-5 sm:px-6 lg:px-8">
          <div className="flex flex-wrap items-start justify-between gap-3">
            <div className="min-w-0">
              <div className="flex flex-wrap items-center gap-2">
                <h1 className="serif truncate text-[22px] font-normal tracking-[-0.01em] text-ink">
                  {job?.topic ?? 'Results'}
                </h1>
                {job ? (
                  <span
                    className={`rounded-sm border px-1.5 py-px text-[10px] font-semibold uppercase tracking-[0.04em] ${
                      job.status === 'partial'
                        ? 'border-warn-line bg-warn-soft text-warn'
                        : 'border-good-line bg-good-soft text-good'
                    }`}
                    title={
                      job.status === 'partial'
                        ? 'One or more sources did not respond; results from the rest are complete.'
                        : 'All requested sources responded.'
                    }
                  >
                    {job.status}
                  </span>
                ) : null}
                <span className="font-mono text-[11px] text-faint">run {jobId}</span>
              </div>
              <p className="mt-1 flex flex-wrap items-center gap-x-2 gap-y-0.5 text-[12px] text-muted">
                <span>
                  <strong className="num font-semibold text-ink">
                    {num(stats?.authors ?? researchers.length)}
                  </strong>{' '}
                  researchers
                </span>
                <span aria-hidden="true" className="text-line-strong">
                  ·
                </span>
                <span>
                  <strong className="num font-semibold text-ink">{num(stats?.works ?? 0)}</strong> works
                </span>
                <span aria-hidden="true" className="text-line-strong">
                  ·
                </span>
                <span title="Distinct venues resolved from the works">
                  <strong className="num font-semibold text-ink">
                    {num(stats?.venues ?? venues.length)}
                  </strong> venues
                  {diamondVenues ? (
                    <span className="text-faint"> ({diamondVenues} diamond)</span>
                  ) : null}
                </span>
                <span aria-hidden="true" className="text-line-strong">
                  ·
                </span>
                <span title="Researchers with a published email">
                  <strong className="num font-semibold text-ink">{num(withEmail)}</strong> with email{' '}
                  <span className="text-faint">({emailPct}%)</span>
                </span>
                <span aria-hidden="true" className="text-line-strong">
                  ·
                </span>
                <span>
                  <strong className="num font-semibold text-ink">{countryPct}%</strong> with country
                </span>
                <span aria-hidden="true" className="text-line-strong">
                  ·
                </span>
                <span>
                  <strong className="num font-semibold text-ink">
                    {sourcesOk}/{sourcesTotal}
                  </strong>{' '}
                  sources
                </span>
                <span aria-hidden="true" className="text-line-strong">
                  ·
                </span>
                <span>{duration(stats?.duration_ms ?? 0)}</span>
              </p>
            </div>

            <div className="flex flex-wrap items-center gap-2">
              {onStartOutreach ? (
                <button
                  onClick={onStartOutreach}
                  className="btn btn-primary btn-sm"
                  title="Turn this run's researchers with a published email into a reviewed mail campaign"
                >
                  <Send className="size-3.5" /> Start outreach
                </button>
              ) : null}
              <button
                type="button"
                onClick={async () => {
                  setSheetBusy(true)
                  setSheetMsg(null)
                  try {
                    const view = tab === 'papers' ? 'papers' : tab === 'venues' ? 'venues' : 'researchers'
                    const result = await pushJobToSheets(jobId, { view })
                    setSheetMsg(
                      `${result.rows} rows → Google Sheets${result.created ? ' (new sheet)' : ''}: ${result.url}`,
                    )
                  } catch (err) {
                    setSheetMsg((err as Error).message)
                  } finally {
                    setSheetBusy(false)
                  }
                }}
                disabled={sheetBusy}
                className="btn btn-sm"
                title="Push this table to Google Sheets (connect it in Settings → Connectors first)"
              >
                <Table2 className="size-3.5" /> {sheetBusy ? 'Syncing…' : 'Send to Sheets'}
              </button>
              <a href={exportUrl(jobId, 'researchers')} className="btn btn-sm">
                <Download className="size-3.5" /> Researchers CSV
              </a>
              <a
                href={exportUrl(jobId, 'leads')}
                className="btn btn-sm"
                title="Researchers with a published email, most cited first — ready for outreach"
              >
                <Mail className="size-3.5" /> Leads CSV
              </a>
              <a href={exportUrl(jobId, 'papers')} className="btn btn-sm">
                <FileText className="size-3.5" /> Papers CSV
              </a>
              <a href={exportUrl(jobId, 'venues')} className="btn btn-sm">
                <BookOpen className="size-3.5" /> Venues CSV
              </a>
            </div>
          </div>

          {savedNotice ? (
            <p
              className="mt-2 inline-flex items-center gap-1.5 rounded-sm border border-info-line bg-accent-soft px-2.5 py-1 text-[11.5px] text-accent"
              role="status"
            >
              <History className="size-3.5 shrink-0" aria-hidden="true" />
              {savedNotice}
            </p>
          ) : null}

          {sheetMsg ? (
            <p className="mt-2 break-all text-[11.5px] text-muted">{sheetMsg}</p>
          ) : null}

          <div className="mt-3 flex items-center gap-1" role="tablist" aria-label="Results view">
            {(
              [
                ['researchers', `Researchers (${num(researchers.length)})`],
                ['papers', papersLoadedFor === loadMarker ? `Papers (${num(papers.length)})` : 'Papers'],
                ['venues', venuesLoadedFor === loadMarker ? `Venues (${num(venues.length)})` : 'Venues'],
                ['coverage', 'Coverage'],
              ] as [Tab, string][]
            ).map(([key, label]) => (
              <button
                key={key}
                type="button"
                role="tab"
                aria-selected={tab === key}
                onClick={() => {
                  setTab(key)
                  if (key !== 'venues') setSelectedVenue(null)
                }}
                className={`-mb-px border-b-2 px-3 py-2.5 text-[13px] transition ${
                  tab === key
                    ? 'border-accent font-medium text-ink'
                    : 'border-transparent text-muted hover:text-ink'
                }`}
              >
                {label}
              </button>
            ))}
          </div>
        </div>
      </div>

      <main className="w-full px-4 py-5 sm:px-6 lg:px-8">
        {loading ? (
          <div className="flex items-center justify-center gap-2 py-24 text-[13px] text-muted">
            <Loader2 className="size-4 animate-spin" /> Loading results…
          </div>
        ) : error ? (
          <div className="card">
            <EmptyState
              icon={<Globe2 className="size-6" />}
              title="Could not load results"
              body={error}
              action={
                <Button variant="outline" onClick={onNewSearch}>
                  Back to search
                </Button>
              }
            />
          </div>
        ) : tab === 'coverage' ? (
          coverage ? (
            <CoveragePanel coverage={coverage} />
          ) : (
            <div className="card">
              <EmptyState
                icon={<FileText className="size-6" />}
                title="No coverage report"
                body="Run a search to see per-source coverage."
              />
            </div>
          )
        ) : (
          <>
            <div className="card mb-3 flex flex-wrap items-center gap-2 p-2.5">
              <div className="relative min-w-[220px] flex-1">
                <Search className="pointer-events-none absolute left-2.5 top-1/2 size-3.5 -translate-y-1/2 text-faint" />
                <input
                  value={query}
                  onChange={(event) => setQuery(event.target.value)}
                  placeholder={
                    tab === 'researchers'
                      ? 'Filter by name, institution, email, topic…'
                      : tab === 'venues'
                        ? 'Filter by venue, publisher, topic…'
                        : 'Filter by title, author, email, venue…'
                  }
                  className="field h-8 w-full pl-8 pr-8"
                />
                {query ? (
                  <button
                    type="button"
                    onClick={() => setQuery('')}
                    className="absolute right-2 top-1/2 -translate-y-1/2 text-faint hover:text-ink"
                    aria-label="Clear filter"
                  >
                    <X className="size-3.5" />
                  </button>
                ) : null}
              </div>

              {tab !== 'venues' ? (
                <button
                  type="button"
                  onClick={() => {
                    setHasEmailOnly((value) => !value)
                    if (!hasEmailOnly) setMissingEmailOnly(false)
                  }}
                  aria-pressed={hasEmailOnly}
                  title="Show only rows with a published email"
                  className={`inline-flex h-8 items-center gap-1.5 rounded-sm border px-2.5 text-[12px] transition ${
                    hasEmailOnly
                      ? 'border-accent bg-accent-soft text-accent'
                      : 'border-line-strong bg-paper text-muted hover:text-ink'
                  }`}
                >
                  <Mail className="size-3.5" />
                  With email
                  <span className="num text-[11px] opacity-70">{num(emailCount)}</span>
                </button>
              ) : null}

              {tab === 'researchers' ? (
                <button
                  type="button"
                  onClick={() => {
                    setMissingEmailOnly((value) => !value)
                    if (!missingEmailOnly) setHasEmailOnly(false)
                  }}
                  aria-pressed={missingEmailOnly}
                  title="Show only researchers without a published email — run the finder to fill them"
                  className={`inline-flex h-8 items-center gap-1.5 rounded-sm border px-2.5 text-[12px] transition ${
                    missingEmailOnly
                      ? 'border-warn bg-warn-soft text-warn'
                      : 'border-line-strong bg-paper text-muted hover:text-ink'
                  }`}
                >
                  <MailX className="size-3.5" />
                  Missing email
                  <span className="num text-[11px] opacity-70">{num(missingEmail)}</span>
                </button>
              ) : null}

              {tab !== 'venues' ? (
                <select
                  value={country}
                  onChange={(event) => setCountry(event.target.value)}
                  className="field h-8"
                  aria-label="Filter by country"
                >
                  <option value="">All countries</option>
                  {countries.map((item) => (
                    <option key={item.code} value={item.code}>
                      {item.name || item.code} ({item.count})
                    </option>
                  ))}
                </select>
              ) : null}

              {tab === 'venues' ? (
                <>
                  <select
                    value={venueType}
                    onChange={(event) => setVenueType(event.target.value)}
                    className="field h-8"
                    aria-label="Filter by venue type"
                  >
                    <option value="">All venue types</option>
                    {[...new Set(venues.map((venue) => venue.venue_type).filter(Boolean))]
                      .sort()
                      .map((type) => (
                        <option key={type} value={type}>
                          {VENUE_TYPE_LABELS[type] ?? type}
                        </option>
                      ))}
                  </select>
                  <button
                    type="button"
                    onClick={() => setDiamondOnly((value) => !value)}
                    aria-pressed={diamondOnly}
                    title="Show only Diamond venues (open access, no APC evidenced)"
                    className={`inline-flex h-8 items-center gap-1.5 rounded-sm border px-2.5 text-[12px] transition ${
                      diamondOnly
                        ? 'border-accent bg-accent-soft text-accent'
                        : 'border-line-strong bg-paper text-muted hover:text-ink'
                    }`}
                  >
                    Diamond
                    <span className="num text-[11px] opacity-70">{num(diamondVenues)}</span>
                  </button>
                  <button
                    type="button"
                    onClick={() => setHasUrlOnly((value) => !value)}
                    aria-pressed={hasUrlOnly}
                    title="Show only venues with a verified (or flagged) homepage URL"
                    className={`inline-flex h-8 items-center gap-1.5 rounded-sm border px-2.5 text-[12px] transition ${
                      hasUrlOnly
                        ? 'border-accent bg-accent-soft text-accent'
                        : 'border-line-strong bg-paper text-muted hover:text-ink'
                    }`}
                  >
                    <Globe2 className="size-3.5" />
                    With site
                    <span className="num text-[11px] opacity-70">{num(venuesWithUrl)}</span>
                  </button>
                </>
              ) : null}

              {tab === 'researchers' ? (
                <>
                  <select
                    value={minPapers}
                    onChange={(event) => setMinPapers(Number(event.target.value))}
                    className="field h-8"
                    aria-label="Minimum papers"
                  >
                    <option value={1}>Any paper count</option>
                    <option value={2}>2+ papers</option>
                    <option value={3}>3+ papers</option>
                    <option value={5}>5+ papers</option>
                  </select>
                  <label className="inline-flex h-8 cursor-pointer select-none items-center gap-1.5 rounded-sm border border-line-strong bg-paper px-2 text-[12px] text-ink">
                    <input
                      type="checkbox"
                      checked={confidentOnly}
                      onChange={(event) => setConfidentOnly(event.target.checked)}
                      className="size-3.5 accent-accent"
                    />
                    High-confidence country
                  </label>
                </>
              ) : null}

              <span
                className="num ml-auto text-[11px] text-faint"
                title={
                  tab === 'venues'
                    ? 'Click a venue to open the researchers, emails and papers it holds in this run'
                    : undefined
                }
              >
                {num(activeRows.length)}{' '}
                {tab === 'papers' ? 'papers' : tab === 'venues' ? 'venues' : 'researchers'} · sorted by{' '}
                {activeSortLabel}, {sortPhrase(activeSort.key, activeSort.dir)}
              </span>
              {filtersActive ? (
                <button type="button" onClick={resetFilters} className="btn btn-ghost btn-sm">
                  Reset
                </button>
              ) : null}
            </div>

            <div className="card overflow-auto" ref={tableRef}>
              {tab === 'researchers' ? (
                filteredResearchers.length === 0 ? (
                  blockedOnEmail ? (
                    <EmptyState
                      title="Nobody here has a published email yet"
                      body={`${num(researchers.length)} researchers match this run, but none of them publish an address in open metadata (or your search already kept only contactable people). Show everyone to review the rest, or run the email finder again.`}
                      action={
                        <div className="flex flex-wrap items-center justify-center gap-2">
                          <Button variant="outline" size="sm" onClick={() => setHasEmailOnly(false)}>
                            Show all researchers
                          </Button>
                          <Button variant="ghost" size="sm" onClick={resetFilters}>
                            Reset filters
                          </Button>
                        </div>
                      }
                    />
                  ) : (
                  <EmptyState
                    title="No researchers match these filters"
                    body="Try a broader query, another country, or turn off the email filter."
                    action={
                      <Button variant="outline" size="sm" onClick={resetFilters}>
                        Reset filters
                      </Button>
                    }
                  />
                  )
                ) : (
                  <table
                    className="w-full min-w-[360px] border-collapse text-[13px] sm:min-w-[760px] lg:min-w-[1100px] xl:min-w-[1180px]"
                    aria-label="Researchers"
                  >
                    <thead>
                      <tr>
                        <HeadCell align="right" className="hidden w-10 sm:table-cell">
                          #
                        </HeadCell>
                        <SortHeader
                          label="Researcher"
                          sortKey="full_name"
                          active={researcherSort.key}
                          direction={researcherSort.dir}
                          onClick={sortResearchersBy}
                        />
                        <HeadCell className="hidden w-[230px] md:table-cell">Email</HeadCell>
                        <HeadCell className="hidden lg:table-cell">Institution</HeadCell>
                        <HeadCell className="hidden xl:table-cell">Main venue</HeadCell>
                        <SortHeader
                          label="Country"
                          sortKey="country"
                          active={researcherSort.key}
                          direction={researcherSort.dir}
                          onClick={sortResearchersBy}
                          className="hidden sm:table-cell"
                        />
                        <SortHeader
                          label="Papers"
                          sortKey="paper_count"
                          active={researcherSort.key}
                          direction={researcherSort.dir}
                          onClick={sortResearchersBy}
                          align="right"
                          className="hidden sm:table-cell"
                        />
                        <SortHeader
                          label="Citations"
                          sortKey="citation_count"
                          active={researcherSort.key}
                          direction={researcherSort.dir}
                          onClick={sortResearchersBy}
                          align="right"
                        />
                        <HeadCell className="hidden xl:table-cell">Sources</HeadCell>
                      </tr>
                    </thead>
                    <tbody>
                      {batchRows.map((person, index) => {
                        const sources = splitList(person.sources ?? '', ';')
                        return (
                          <tr
                            key={person.researcher_id + person.full_name}
                            onClick={() => setSelected(person)}
                            className="cursor-pointer border-b border-line align-top transition last:border-b-0 hover:bg-wash"
                          >
                            <td className="num hidden w-10 px-2 py-2.5 text-right text-[11px] text-faint sm:table-cell">
                              {rowOffset + index + 1}
                            </td>
                            <td className="max-w-[250px] px-3 py-2.5">
                              <div className="flex items-center gap-1.5">
                                <button
                                  type="button"
                                  onClick={(event) => {
                                    event.stopPropagation()
                                    setSelected(person)
                                  }}
                                  aria-label={`Open details for ${person.full_name}`}
                                  className="min-w-0 truncate text-left font-semibold text-ink hover:underline"
                                >
                                  {person.full_name}
                                </button>
                                {person.orcid ? <Badge title={person.orcid}>ORCID</Badge> : null}
                              </div>
                              {person.email_public ? (
                                <div className="mt-1 md:hidden">
                                  <EmailCell
                                    email={person.email_public}
                                    source={person.email_source}
                                    name={person.full_name}
                                  />
                                </div>
                              ) : null}
                            </td>
                            <td className="hidden w-[230px] max-w-[230px] px-3 py-2.5 md:table-cell">
                              <EmailCell
                                email={person.email_public}
                                source={person.email_source}
                                name={person.full_name}
                              />
                            </td>
                            <td
                              className="hidden max-w-[220px] truncate px-3 py-2.5 text-[12.5px] text-muted lg:table-cell"
                              title={person.institution}
                            >
                              {person.institution || '—'}
                            </td>
                            <td className="hidden max-w-[200px] px-3 py-2.5 xl:table-cell">
                              {person.primary_venue ? (
                                <div className="min-w-0">
                                  <div className="truncate text-[12.5px] text-ink" title={person.top_venues}>
                                    {person.primary_venue}
                                  </div>
                                  <div className="mt-0.5 flex flex-wrap items-center gap-1">
                                    {person.venue_detail?.is_diamond === true ? (
                                      <Badge title="Diamond: open access, no APC evidenced">Diamond</Badge>
                                    ) : null}
                                    {person.n_preprint ? (
                                      <span className="text-[10px] text-faint">
                                        {person.n_preprint} preprint{person.n_preprint === 1 ? '' : 's'}
                                      </span>
                                    ) : null}
                                  </div>
                                </div>
                              ) : (
                                <span className="text-line-strong">—</span>
                              )}
                            </td>
                            <td className="hidden whitespace-nowrap px-3 py-2.5 sm:table-cell">
                              <CountryCell
                                code={person.country_code}
                                name={person.country}
                                confidence={person.country_confidence}
                              />
                            </td>
                            <td className="num hidden px-3 py-2.5 text-right text-ink sm:table-cell">
                              {person.paper_count}
                            </td>
                            <td className="num px-3 py-2.5 text-right font-medium text-ink">
                              {num(person.citation_count)}
                            </td>
                            <td className="hidden px-3 py-2.5 xl:table-cell">
                              <div className="flex flex-wrap gap-1">
                                {sources.slice(0, 2).map((source) => (
                                  <Badge key={source}>{sourceLabel(source)}</Badge>
                                ))}
                                {sources.length > 2 ? <Badge>+{sources.length - 2}</Badge> : null}
                              </div>
                            </td>
                          </tr>
                        )
                      })}
                    </tbody>
                  </table>
                )
              ) : tab === 'venues' ? (
                filteredVenues.length === 0 ? (
                  <EmptyState
                    title="No venues match these filters"
                    body="Try another venue type, or turn off the Diamond and site filters."
                    action={
                      <Button variant="outline" size="sm" onClick={resetFilters}>
                        Reset filters
                      </Button>
                    }
                  />
                ) : (
                  <table
                    className="w-full min-w-[520px] border-collapse text-[13px] sm:min-w-[820px] lg:min-w-[1100px]"
                    aria-label="Venues"
                  >
                    <thead>
                      <tr>
                        <HeadCell align="right" className="hidden w-10 sm:table-cell">
                          #
                        </HeadCell>
                        <SortHeader
                          label="Venue"
                          sortKey="display_name"
                          active={venueSort.key}
                          direction={venueSort.dir}
                          onClick={sortVenuesBy}
                        />
                        <HeadCell className="hidden sm:table-cell">Type</HeadCell>
                        <HeadCell className="hidden md:table-cell">Open access</HeadCell>
                        <SortHeader
                          label="Papers"
                          sortKey="papers_in_run"
                          active={venueSort.key}
                          direction={venueSort.dir}
                          onClick={sortVenuesBy}
                          align="right"
                        />
                        <HeadCell align="right" className="hidden sm:table-cell">
                          Researchers
                        </HeadCell>
                        <SortHeader
                          label="Works"
                          sortKey="works_count"
                          active={venueSort.key}
                          direction={venueSort.dir}
                          onClick={sortVenuesBy}
                          align="right"
                          className="hidden md:table-cell"
                        />
                        <SortHeader
                          label="Citations"
                          sortKey="cited_by_count"
                          active={venueSort.key}
                          direction={venueSort.dir}
                          onClick={sortVenuesBy}
                          align="right"
                          className="hidden lg:table-cell"
                        />
                        <SortHeader
                          label="h-index"
                          sortKey="h_index"
                          active={venueSort.key}
                          direction={venueSort.dir}
                          onClick={sortVenuesBy}
                          align="right"
                          className="hidden lg:table-cell"
                        />
                        <HeadCell className="hidden xl:table-cell">APC</HeadCell>
                        <HeadCell className="hidden md:table-cell">Site</HeadCell>
                      </tr>
                    </thead>
                    <tbody>
                      {(pageRows as Venue[]).map((venue, index) => (
                        <tr
                          key={venue.venue_id}
                          onClick={() => setSelectedVenue(venue)}
                          title="Open the researchers and papers of this venue"
                          className="cursor-pointer border-b border-line align-top transition last:border-b-0 hover:bg-wash"
                        >
                          <td className="num hidden w-10 px-2 py-2.5 text-right text-[11px] text-faint sm:table-cell">
                            {rowOffset + index + 1}
                          </td>
                          <td className="max-w-[340px] px-3 py-2.5">
                            <button
                              type="button"
                              onClick={(event) => {
                                event.stopPropagation()
                                setSelectedVenue(venue)
                              }}
                              aria-label={`Open researchers in ${venue.display_name}`}
                              className={`block max-w-full truncate text-left hover:underline ${
                                venue.ambiguous ? 'text-muted' : 'font-medium text-ink'
                              }`}
                            >
                              {venue.display_name}
                              {venue.ambiguous ? (
                                <span className="ml-1 text-[11px] font-normal text-faint">
                                  ({candidateCount(venue.candidates)} possible matches)
                                </span>
                              ) : null}
                            </button>
                            <div className="mt-0.5 flex flex-wrap items-center gap-x-2 gap-y-0.5 text-[11px] text-faint">
                              {venue.publisher ? <span className="truncate">{venue.publisher}</span> : null}
                              {venue.issn_l ? <span className="font-mono">ISSN {venue.issn_l}</span> : null}
                            </div>
                          </td>
                          <td className="hidden whitespace-nowrap px-3 py-2.5 text-[12px] text-muted sm:table-cell">
                            {VENUE_TYPE_LABELS[venue.venue_type] ?? venue.venue_type ?? '—'}
                          </td>
                          <td className="hidden whitespace-nowrap px-3 py-2.5 md:table-cell">
                            {venue.is_diamond === true ? (
                              <span className="font-medium text-good">Diamond</span>
                            ) : venue.oa_status && venue.oa_status !== 'unknown' ? (
                              <span className="text-muted">
                                {OA_STATUS_LABELS[venue.oa_status] ?? venue.oa_status}
                              </span>
                            ) : (
                              <span className="text-line-strong" title="No APC evidence in DOAJ or OpenAlex">
                                —
                              </span>
                            )}
                          </td>
                          <td className="num px-3 py-2.5 text-right font-medium text-ink">
                            {venue.papers_in_run || '—'}
                          </td>
                          <td className="hidden px-3 py-2.5 text-right sm:table-cell">
                            <button
                              type="button"
                              onClick={(event) => {
                                event.stopPropagation()
                                setSelectedVenue(venue)
                              }}
                              title={`Researchers who published in ${venue.display_name} — open their names and emails`}
                              className="num text-muted transition hover:text-accent hover:underline"
                            >
                              {venue.researchers_in_run || '—'}
                            </button>
                          </td>
                          <td className="num hidden px-3 py-2.5 text-right text-muted md:table-cell">
                            {num(venue.works_count)}
                          </td>
                          <td className="num hidden px-3 py-2.5 text-right text-muted lg:table-cell">
                            {num(venue.cited_by_count)}
                          </td>
                          <td className="num hidden px-3 py-2.5 text-right text-muted lg:table-cell">
                            {venue.h_index || '—'}
                          </td>
                          <td
                            className="hidden px-3 py-2.5 text-[12px] text-muted xl:table-cell"
                            title={venue.apc_note}
                          >
                            {venue.apc_usd != null
                              ? `$${num(venue.apc_usd)}`
                              : venue.apc_note || '—'}
                          </td>
                          <td className="hidden px-3 py-2.5 md:table-cell">
                            {venue.homepage_url ? (
                              <a
                                href={venue.homepage_url}
                                target="_blank"
                                rel="noreferrer"
                                onClick={(event) => event.stopPropagation()}
                                title={`${venue.homepage_url} · via ${
                                  VENUE_URL_SOURCE_LABELS[venue.url_source] ?? venue.url_source
                                }${venue.url_status ? ` · ${venue.url_status}` : ''}`}
                                className="inline-flex items-center gap-1 text-[11.5px] text-accent hover:underline"
                              >
                                Site <ExternalLink className="size-3" />
                              </a>
                            ) : (
                              <span className="text-[11.5px] text-line-strong">—</span>
                            )}
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                )
              ) : filteredPapers.length === 0 ? (
                <EmptyState
                  title="No papers match these filters"
                  body="Try removing the country or email filter, or search for a different phrase."
                  action={
                    <Button variant="outline" size="sm" onClick={resetFilters}>
                      Reset filters
                    </Button>
                  }
                />
              ) : (
                <table
                  className="w-full min-w-[440px] border-collapse text-[13px] sm:min-w-[760px] lg:min-w-[1100px] xl:min-w-[1180px]"
                  aria-label="Papers"
                >
                  <thead>
                    <tr>
                      <HeadCell align="right" className="hidden w-10 sm:table-cell">
                        #
                      </HeadCell>
                      <SortHeader
                        label="Paper"
                        sortKey="title"
                        active={paperSort.key}
                        direction={paperSort.dir}
                        onClick={sortPapersBy}
                      />
                      <HeadCell>Author</HeadCell>
                      <HeadCell className="hidden lg:table-cell">Venue</HeadCell>
                      <HeadCell className="hidden w-[230px] md:table-cell">Email</HeadCell>
                      <HeadCell className="hidden lg:table-cell">Institution</HeadCell>
                      <HeadCell className="hidden sm:table-cell">Country</HeadCell>
                      <SortHeader
                        label="Year"
                        sortKey="year"
                        active={paperSort.key}
                        direction={paperSort.dir}
                        onClick={sortPapersBy}
                        align="right"
                        className="hidden sm:table-cell"
                      />
                      <SortHeader
                        label="Citations"
                        sortKey="citation_count"
                        active={paperSort.key}
                        direction={paperSort.dir}
                        onClick={sortPapersBy}
                        align="right"
                      />
                    </tr>
                  </thead>
                  <tbody>
                    {(pageRows as Paper[]).map((paper, index) => (
                      <tr
                        key={`${paper.paper_id}-${paper.author_name}-${index}`}
                        className="border-b border-line align-top transition last:border-b-0 hover:bg-wash"
                      >
                        <td className="num hidden w-10 px-2 py-2.5 text-right text-[11px] text-faint sm:table-cell">
                          {rowOffset + index + 1}
                        </td>
                        <td className="max-w-[380px] px-3 py-2.5">
                          <div className="line-clamp-2 text-ink">{paper.title}</div>
                          <div className="mt-0.5 flex flex-wrap items-center gap-2 text-[11px]">
                            {paper.venue ? (
                              <span className="truncate text-faint lg:hidden">{paper.venue}</span>
                            ) : null}
                            {paper.doi ? (
                              <a
                                href={`https://doi.org/${paper.doi}`}
                                target="_blank"
                                rel="noreferrer"
                                className="font-mono text-[10.5px] text-accent hover:underline"
                              >
                                {paper.doi}
                              </a>
                            ) : paper.arxiv_id ? (
                              <a
                                href={`https://arxiv.org/abs/${paper.arxiv_id}`}
                                target="_blank"
                                rel="noreferrer"
                                className="font-mono text-[10.5px] text-accent hover:underline"
                              >
                                arXiv:{paper.arxiv_id}
                              </a>
                            ) : null}
                          </div>
                        </td>
                        <td className="max-w-[160px] px-3 py-2.5">
                          <div className="truncate text-ink">{paper.author_name || '—'}</div>
                          <div className="mt-0.5 flex flex-wrap gap-x-1.5 text-[10px] text-faint">
                            {paper.author_position ? (
                              <span title={`Author ${paper.author_position} of this paper's byline`}>
                                {ordinal(paper.author_position)} author
                              </span>
                            ) : null}
                            {paper.is_corresponding ? <span>corresponding</span> : null}
                          </div>
                          {paper.author_email ? (
                            <div className="mt-1 md:hidden">
                              <EmailCell
                                email={paper.author_email}
                                source={paper.author_email_source}
                                name={paper.author_name}
                              />
                            </div>
                          ) : null}
                        </td>
                        <td className="hidden max-w-[210px] px-3 py-2.5 lg:table-cell">
                          <VenueCell venue={paper.venue_detail} raw={paper.venue_name_raw || paper.venue} />
                        </td>
                        <td className="hidden w-[230px] max-w-[230px] px-3 py-2.5 md:table-cell">
                          <EmailCell
                            email={paper.author_email}
                            source={paper.author_email_source}
                            name={paper.author_name}
                          />
                        </td>
                        <td
                          className="hidden max-w-[200px] truncate px-3 py-2.5 text-[12.5px] text-muted lg:table-cell"
                          title={paper.author_institution}
                        >
                          {paper.author_institution || '—'}
                        </td>
                        <td className="hidden whitespace-nowrap px-3 py-2.5 sm:table-cell">
                          <CountryCell
                            code={paper.author_country_code}
                            name={
                              countryNames.get(paper.author_country_code) ??
                              paper.author_country_code
                            }
                          />
                        </td>
                        <td className="num hidden px-3 py-2.5 text-right text-muted sm:table-cell">
                          {paper.year || '—'}
                        </td>
                        <td className="num px-3 py-2.5 text-right font-medium text-ink">
                          {num(paper.citation_count)}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              )}
            </div>

            {tab === 'researchers' ? (
              filteredResearchers.length > 0 ? (
                <BatchBar
                  batch={safeBatch}
                  batchCount={batchCount}
                  batchSize={batchSize}
                  total={filteredResearchers.length}
                  batchRows={batchRows}
                  withEmail={batchWithEmail}
                  missing={missingEmail}
                  filteredWithEmail={filteredWithEmail}
                  fullSets={fullSets}
                  emailFirst={emailFirst}
                  finder={finder}
                  finderError={finderError}
                  copiedEmails={copiedEmails}
                  onBatch={setBatch}
                  onBatchSize={setBatchSize}
                  onEmailFirst={() => setEmailFirst((value) => !value)}
                  onCopyEmails={copyBatchEmails}
                  onCsv={downloadBatchCsv}
                  onFindEmails={() => startFinder()}
                  onFindEmailsAll={() => startFinder({ all: true })}
                />
              ) : null
            ) : activeRows.length > 0 ? (
              <Pagination
                page={page}
                pageSize={pageSize}
                total={activeRows.length}
                onPage={setPage}
                onPageSize={setPageSize}
              />
            ) : null}
          </>
        )}
      </main>

      {selected ? <EvidenceDrawer jobId={jobId} researcher={selected} onClose={() => setSelected(null)} /> : null}
      {selectedVenue && tab === 'venues' ? (
        <VenueDrawer
          venue={selectedVenue}
          researchers={venueResearchers}
          papers={papersByVenue.get(selectedVenue.venue_id) ?? []}
          onClose={() => setSelectedVenue(null)}
          onOpenResearcher={(person) => setSelected(person)}
        />
      ) : null}
    </div>
  )
}
