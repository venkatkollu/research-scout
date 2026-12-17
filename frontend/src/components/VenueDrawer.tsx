import { useMemo, useState } from 'react'
import { ArrowUpRight, Clipboard, Mail, Search, X } from 'lucide-react'
import {
  OA_STATUS_LABELS,
  num,
  splitList,
  VENUE_TYPE_LABELS,
  VENUE_URL_SOURCE_LABELS,
} from '../lib/format'
import type { Paper, Researcher, Venue } from '../types'
import { Badge, EmailCell } from './ui'

const PAGE = 50

type WorkGroup = { paper: Paper; authors: Paper[] }

/**
 * Everything a venue holds in this run: the researchers who published there —
 * names, public emails, institution, country — plus the papers and their authors.
 * Clicking a researcher opens their evidence drawer on top of this one.
 */
export function VenueDrawer({
  venue,
  researchers,
  papers,
  onClose,
  onOpenResearcher,
}: {
  venue: Venue
  researchers: Researcher[]
  papers: Paper[]
  onClose: () => void
  onOpenResearcher: (person: Researcher) => void
}) {
  const [query, setQuery] = useState('')
  const [emailOnly, setEmailOnly] = useState(false)
  const [peopleLimit, setPeopleLimit] = useState(PAGE)
  const [worksLimit, setWorksLimit] = useState(PAGE)
  const [copied, setCopied] = useState(false)

  const needle = query.trim().toLowerCase()

  const people = useMemo(() => {
    const rows = researchers.filter((person) => {
      if (emailOnly && !person.email_public) return false
      if (!needle) return true
      return `${person.full_name} ${person.institution} ${person.email_public} ${person.country} ${person.topics}`
        .toLowerCase()
        .includes(needle)
    })
    return [...rows].sort((a, b) => b.citation_count - a.citation_count)
  }, [researchers, needle, emailOnly])

  // Paper rows are one per author, so group them back into works.
  const works = useMemo(() => {
    const map = new Map<string, WorkGroup>()
    for (const row of papers) {
      const key = row.paper_id || row.doi || row.title
      const existing = map.get(key)
      if (existing) existing.authors.push(row)
      else map.set(key, { paper: row, authors: [row] })
    }
    const groups = [...map.values()].sort(
      (a, b) =>
        b.paper.citation_count - a.paper.citation_count ||
        String(b.paper.year ?? '').localeCompare(String(a.paper.year ?? '')),
    )
    if (!needle) return groups
    return groups.filter((group) =>
      `${group.paper.title} ${group.paper.venue} ${group.authors
        .map((author) => `${author.author_name} ${author.author_email}`)
        .join(' ')}`
        .toLowerCase()
        .includes(needle),
    )
  }, [papers, needle])

  const emails = useMemo(() => {
    const unique = new Set<string>()
    for (const person of researchers) {
      if (person.email_public) unique.add(person.email_public)
    }
    return [...unique]
  }, [researchers])

  const copyEmails = async () => {
    try {
      await navigator.clipboard.writeText(emails.join('\n'))
      setCopied(true)
      window.setTimeout(() => setCopied(false), 1500)
    } catch {
      /* clipboard may be blocked; silent is fine */
    }
  }

  const source = venue.url_source ? VENUE_URL_SOURCE_LABELS[venue.url_source] ?? venue.url_source : ''
  const resetPaging = (value: string) => {
    setQuery(value)
    setPeopleLimit(PAGE)
    setWorksLimit(PAGE)
  }

  const stats: [string, string][] = [
    ['Papers in this run', num(venue.papers_in_run)],
    ['Authors in this run', num(venue.researchers_in_run)],
    ['Works (all time)', num(venue.works_count)],
    ['Citations', num(venue.cited_by_count)],
    ['h-index', venue.h_index ? num(venue.h_index) : '—'],
    ['APC', venue.apc_usd != null ? `$${num(venue.apc_usd)}` : venue.apc_note || '—'],
  ]

  return (
    <div className="fixed inset-0 z-50 flex">
      <button
        aria-label="Close venue details"
        onClick={onClose}
        className="absolute inset-0 bg-ink/45 backdrop-blur-sm"
      />
      <aside
        role="dialog"
        aria-modal="true"
        aria-label={`Venue details: ${venue.display_name}`}
        className="slide-in relative flex h-full w-full flex-col overflow-hidden bg-surface"
      >
        <header className="flex items-start justify-between gap-4 border-b border-line bg-surface px-4 py-4 sm:px-8 lg:px-12">
          <div className="min-w-0">
            <h2 className="serif truncate text-[22px] font-normal text-ink sm:text-[26px]" title={venue.display_name}>
              {venue.display_name}
            </h2>
            <p className="mt-0.5 truncate text-[13.5px] text-muted">
              {[
                venue.publisher && venue.publisher !== venue.display_name ? venue.publisher : '',
                VENUE_TYPE_LABELS[venue.venue_type] ?? venue.venue_type ?? '',
              ]
                .filter(Boolean)
                .join(' · ') || 'Venue'}
            </p>
          </div>
          <button
            onClick={onClose}
            className="rounded-lg p-2 text-muted transition hover:bg-wash hover:text-ink"
            aria-label="Close"
          >
            <X className="size-5" />
          </button>
        </header>

        <div className="flex-1 overflow-y-auto">
        <div className="grid w-full gap-x-8 gap-y-7 px-4 py-7 sm:px-8 lg:grid-cols-2 lg:px-12">
          <div className="flex flex-wrap items-center gap-1.5 lg:col-span-2">
            <Badge>{VENUE_TYPE_LABELS[venue.venue_type] ?? venue.venue_type ?? 'Venue'}</Badge>
            {venue.is_diamond === true ? (
              <Badge title="Open access with no APC evidenced">Diamond</Badge>
            ) : venue.oa_status && venue.oa_status !== 'unknown' ? (
              <Badge>{OA_STATUS_LABELS[venue.oa_status] ?? venue.oa_status}</Badge>
            ) : null}
            {venue.issn_l ? <Badge title={venue.issns}>ISSN {venue.issn_l}</Badge> : null}
            {venue.ambiguous ? (
              <Badge title={venue.candidates}>Ambiguous match</Badge>
            ) : null}
            {venue.homepage_url ? (
              <a
                href={venue.homepage_url}
                target="_blank"
                rel="noreferrer"
                title={`${venue.homepage_url}${source ? ` · ${source}` : ''}${
                  venue.url_status ? ` · ${venue.url_status}` : ''
                }`}
                className="inline-flex items-center gap-0.5 text-[11px] text-accent hover:underline"
              >
                Site <ArrowUpRight className="size-3" />
              </a>
            ) : null}
          </div>

          <section className="lg:col-span-2">
            <h3 className="mb-2 text-[11px] font-semibold uppercase tracking-[0.06em] text-muted">
              In this run
            </h3>
            <dl className="grid grid-cols-2 gap-x-4 gap-y-1.5 rounded-sm border border-line bg-paper p-3.5 text-[12px] sm:grid-cols-3">
              {stats.map(([label, value]) => (
                <div key={label}>
                  <dt className="text-faint">{label}</dt>
                  <dd className="num text-ink">{value}</dd>
                </div>
              ))}
            </dl>
            <p className="mt-1.5 text-[11px] leading-relaxed text-faint">
              Counts above cover every work this venue has in the run; the lists below show the
              rows in your results.
            </p>
          </section>

          <section>
            <div className="mb-2 flex items-center justify-between gap-3">
              <h3 className="text-[11px] font-semibold uppercase tracking-[0.06em] text-muted">
                Researchers in this venue ({num(people.length)})
              </h3>
              {emails.length ? (
                <button type="button" onClick={copyEmails} className="btn btn-ghost btn-sm">
                  <Clipboard className="size-3.5" />
                  {copied ? 'Copied' : `Copy ${num(emails.length)} emails`}
                </button>
              ) : null}
            </div>

            <div className="mb-2 flex flex-wrap items-center gap-2">
              <div className="relative min-w-[180px] flex-1">
                <Search className="pointer-events-none absolute left-2.5 top-1/2 size-3.5 -translate-y-1/2 text-faint" />
                <input
                  value={query}
                  onChange={(event) => resetPaging(event.target.value)}
                  placeholder="Filter by name, email, institution…"
                  className="field h-8 w-full pl-8 pr-8"
                />
                {query ? (
                  <button
                    type="button"
                    onClick={() => resetPaging('')}
                    className="absolute right-2 top-1/2 -translate-y-1/2 text-faint hover:text-ink"
                    aria-label="Clear filter"
                  >
                    <X className="size-3.5" />
                  </button>
                ) : null}
              </div>
              <button
                type="button"
                onClick={() => setEmailOnly((value) => !value)}
                aria-pressed={emailOnly}
                title="Show only researchers with a published email"
                className={`inline-flex h-8 items-center gap-1.5 rounded-sm border px-2.5 text-[12px] transition ${
                  emailOnly
                    ? 'border-accent bg-accent-soft text-accent'
                    : 'border-line-strong bg-paper text-muted hover:text-ink'
                }`}
              >
                <Mail className="size-3.5" />
                With email
              </button>
            </div>

            {people.length === 0 ? (
              <div className="rounded-sm border border-line bg-paper px-3.5 py-4 text-[12.5px] leading-relaxed text-muted">
                {researchers.length === 0
                  ? papers.length === 0
                    ? 'No papers from this run resolved to this venue.'
                    : 'No researcher row links to this venue yet — every author we found is still listed under the papers below.'
                  : 'No researcher matches this filter.'}
              </div>
            ) : (
              <>
                <ul className="space-y-1.5">
                  {people.slice(0, peopleLimit).map((person) => (
                    <li
                      key={person.researcher_id + person.full_name}
                      className="rounded-sm border border-line bg-paper px-3 py-2.5 transition hover:border-line-strong"
                    >
                      <div className="flex items-start justify-between gap-3">
                        <div className="min-w-0">
                          <div className="flex items-center gap-1.5">
                            <button
                              type="button"
                              onClick={() => onOpenResearcher(person)}
                              aria-label={`Open details for ${person.full_name}`}
                              className="truncate text-left text-[13px] font-semibold text-ink hover:underline"
                            >
                              {person.full_name}
                            </button>
                            {person.orcid ? <Badge title={person.orcid}>ORCID</Badge> : null}
                          </div>
                          <div
                            className="mt-0.5 truncate text-[11.5px] text-muted"
                            title={[person.institution, person.country].filter(Boolean).join(' · ')}
                          >
                            {[person.institution || 'Institution unknown', person.country]
                              .filter(Boolean)
                              .join(' · ')}
                          </div>
                        </div>
                        <div className="shrink-0 text-right">
                          <div className="num text-[12.5px] font-medium text-ink">
                            {person.paper_count} paper{person.paper_count === 1 ? '' : 's'}
                          </div>
                          <div className="num text-[11px] text-faint">
                            {num(person.citation_count)} citations
                          </div>
                        </div>
                      </div>
                      <div className="mt-1.5">
                        <EmailCell
                          email={person.email_public}
                          source={person.email_source}
                          name={person.full_name}
                        />
                      </div>
                    </li>
                  ))}
                </ul>
                {people.length > peopleLimit ? (
                  <button
                    type="button"
                    onClick={() => setPeopleLimit((value) => value + PAGE)}
                    className="btn btn-ghost btn-sm mt-2 w-full"
                  >
                    Show {Math.min(PAGE, people.length - peopleLimit)} more of{' '}
                    {num(people.length)}
                  </button>
                ) : null}
              </>
            )}
          </section>

          <section>
            <h3 className="mb-2 text-[11px] font-semibold uppercase tracking-[0.06em] text-muted">
              Papers in this venue ({num(works.length)})
            </h3>
            {works.length === 0 ? (
              <div className="rounded-sm border border-line bg-paper px-3.5 py-4 text-[12.5px] text-muted">
                No paper matches this filter.
              </div>
            ) : (
              <>
                <ul className="space-y-1.5">
                  {works.slice(0, worksLimit).map(({ paper, authors }) => (
                    <li
                      key={paper.paper_id || paper.title}
                      className="rounded-sm border border-line bg-paper px-3 py-2.5"
                    >
                      <div className="flex items-start justify-between gap-3">
                        <div className="min-w-0 text-[12.5px] leading-snug text-ink">
                          {paper.title}
                        </div>
                        <div className="num shrink-0 text-[11px] text-faint">
                          {paper.year || '—'} · {num(paper.citation_count)} cit.
                        </div>
                      </div>
                      {paper.doi ? (
                        <a
                          href={`https://doi.org/${paper.doi}`}
                          target="_blank"
                          rel="noreferrer"
                          className="mt-0.5 inline-block font-mono text-[10.5px] text-accent hover:underline"
                        >
                          {paper.doi}
                        </a>
                      ) : null}
                      <ul className="mt-1.5 space-y-1 border-t border-line pt-1.5">
                        {dedupeAuthors(authors).map((author) => (
                          <li
                            key={`${author.author_name}-${author.author_position}`}
                            className="flex flex-wrap items-baseline justify-between gap-x-3 gap-y-0.5"
                          >
                            <span className="text-[12px] text-ink">
                              {author.author_name}
                              {author.is_corresponding ? (
                                <span className="ml-1 text-[10px] text-faint">corresponding</span>
                              ) : null}
                            </span>
                            <EmailCell
                              email={author.author_email}
                              source={author.author_email_source}
                              name={author.author_name}
                            />
                          </li>
                        ))}
                      </ul>
                    </li>
                  ))}
                </ul>
                {works.length > worksLimit ? (
                  <button
                    type="button"
                    onClick={() => setWorksLimit((value) => value + PAGE)}
                    className="btn btn-ghost btn-sm mt-2 w-full"
                  >
                    Show {Math.min(PAGE, works.length - worksLimit)} more of {num(works.length)}
                  </button>
                ) : null}
              </>
            )}
          </section>

          {venue.topics ? (
            <section className="lg:col-span-2">
              <h3 className="mb-2 text-[11px] font-semibold uppercase tracking-[0.06em] text-muted">
                Topics
              </h3>
              <div className="flex flex-wrap gap-1.5">
                {splitList(venue.topics, ';').map((topic) => (
                  <span
                    key={topic}
                    className="rounded-sm border border-line bg-paper px-2 py-0.5 text-[11px] text-muted"
                  >
                    {topic}
                  </span>
                ))}
              </div>
            </section>
          ) : null}
        </div>
        </div>

        <footer className="flex flex-wrap items-center gap-2 border-t border-line bg-surface px-4 py-3.5 text-[11px] text-faint sm:px-8 lg:px-12">
          <span>
            {emails.length
              ? `${num(emails.length)} of ${num(researchers.length)} researchers published an email`
              : 'No public email was found for these researchers'}
          </span>
          <span className="ml-auto num">{venue.venue_id}</span>
        </footer>
      </aside>
    </div>
  )
}

function dedupeAuthors(rows: Paper[]): Paper[] {
  const seen = new Set<string>()
  const out: Paper[] = []
  for (const row of rows) {
    const key = `${row.author_name}|${row.author_email}`
    if (seen.has(key)) continue
    seen.add(key)
    out.push(row)
  }
  return out
}
