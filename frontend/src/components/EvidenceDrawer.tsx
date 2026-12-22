import { ArrowUpRight, Braces, Clipboard, Loader2, Mail, Pencil, RotateCcw, X } from 'lucide-react'
import { useEffect, useState } from 'react'
import { fetchResearcherProfile } from '../api'
import {
  EMAIL_SOURCE_LABELS,
  EMAIL_SOURCE_SHORT,
  OA_STATUS_LABELS,
  SOURCE_LABELS,
  VENUE_TYPE_LABELS,
  num,
  ordinal,
  sourceLabel,
  splitList,
} from '../lib/format'
import {
  DEFAULT_TEMPLATE,
  TEMPLATE_PLACEHOLDERS,
  briefFields,
  briefJson,
  copyText,
  llmBrief,
  loadTemplate,
  positionPhrase,
  renderTemplate,
  saveTemplate,
} from '../lib/brief'
import type { Researcher, ResearcherProfile } from '../types'
import { Badge, ConfidenceChip } from './ui'

/** Clear byline label for one paper, e.g. "2nd author of 5" or "5th (last) author of 5". */
function bylineLabel(position: number, total: number): string {
  const label = ordinal(position)
  if (!label) return 'Position unknown'
  if (!total || total < 1) return `${label} author`
  if (total === 1) return 'Sole author'
  if (position === total) return `${label} (last) author of ${total}`
  return `${label} author of ${total}`
}

/** Turn "1st×2 · last×1" into "1st author ×2 · last author ×1" for reading. */
function bylineSummary(summary: string): string {
  return summary
    .split('·')
    .map((part) =>
      part
        .trim()
        .replace(/^(1st|2nd|3rd|last|middle)×/, (_match, slot: string) => `${slot} author ×`),
    )
    .filter(Boolean)
    .join(' · ')
}

export function EvidenceDrawer({
  jobId,
  researcher,
  onClose,
}: {
  jobId: string
  researcher: Researcher
  onClose: () => void
}) {
  const [copied, setCopied] = useState(false)
  const [briefCopied, setBriefCopied] = useState(false)
  const [jsonCopied, setJsonCopied] = useState(false)
  const [editingTemplate, setEditingTemplate] = useState(false)
  const [template, setTemplate] = useState(loadTemplate)
  const [profile, setProfile] = useState<ResearcherProfile | null>(null)
  const [profileFor, setProfileFor] = useState('')
  const [profileError, setProfileError] = useState(false)
  const papers = splitList(researcher.papers, '|')
  const topics = splitList(researcher.topics, ';')
  const positions = researcher._paper_positions ?? []
  const rendered = renderTemplate(template, briefFields(researcher))
  const profileReady = profileFor === researcher.researcher_id
  const profileLoading = !profileReady && !profileError

  useEffect(() => {
    let cancelled = false
    setProfile(null)
    setProfileFor('')
    setProfileError(false)
    fetchResearcherProfile(jobId, researcher.researcher_id)
      .then((value) => {
        if (cancelled) return
        setProfile(value)
        setProfileFor(researcher.researcher_id)
      })
      .catch(() => !cancelled && setProfileError(true))
    return () => { cancelled = true }
  }, [jobId, researcher.researcher_id])

  const copy = async () => {
    const line = [researcher.full_name, researcher.institution, researcher.email_public, researcher.country]
      .filter(Boolean)
      .join(' — ')
    try {
      await navigator.clipboard.writeText(line)
      setCopied(true)
      window.setTimeout(() => setCopied(false), 1500)
    } catch {
      /* clipboard may be blocked; silent is fine */
    }
  }

  const copyBrief = async () => {
    if (await copyText(llmBrief(researcher))) {
      setBriefCopied(true)
      window.setTimeout(() => setBriefCopied(false), 1500)
    }
  }

  const copyJson = async () => {
    if (await copyText(briefJson(researcher))) {
      setJsonCopied(true)
      window.setTimeout(() => setJsonCopied(false), 1500)
    }
  }

  const updateTemplate = (value: string) => {
    setTemplate(value)
    saveTemplate(value)
  }

  return (
    <div className="fixed inset-0 z-[60] flex">
      <button
        aria-label="Close details"
        onClick={onClose}
        className="absolute inset-0 bg-ink/45 backdrop-blur-sm"
      />
      <aside
        role="dialog"
        aria-modal="true"
        aria-label={`Researcher details: ${researcher.full_name}`}
        className="slide-in relative flex h-full w-full max-w-5xl flex-col overflow-hidden bg-surface shadow-2xl"
      >
        <header className="flex items-start justify-between gap-4 border-b border-line bg-surface px-4 py-4 sm:px-8 lg:px-12">
          <div className="min-w-0">
            <h2 className="serif truncate text-[22px] font-normal text-ink sm:text-[26px]">
              {researcher.full_name}
            </h2>
            <p className="mt-0.5 truncate text-[13.5px] text-muted">
              {researcher.institution || 'Institution unknown'}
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
          <div className="flex flex-wrap items-center gap-2 lg:col-span-2">
            <ConfidenceChip value={researcher.identity_confidence} />
            <span
              className="text-[11px] text-muted"
              title="A rule-based tier from the identifier and affiliation evidence; it is not a calibrated probability."
            >
              identity match · heuristic
            </span>
            {researcher.orcid ? (
              <a
                href={researcher.orcid.startsWith('http') ? researcher.orcid : `https://orcid.org/${researcher.orcid}`}
                target="_blank"
                rel="noreferrer"
                className="inline-flex items-center gap-1 rounded-sm border border-line-strong bg-paper px-1.5 py-px text-[10px] font-semibold uppercase tracking-[0.03em] text-accent hover:underline"
              >
                ORCID {researcher.orcid.replace(/^https?:\/\/orcid\.org\//i, '')} <ArrowUpRight className="size-3" />
              </a>
            ) : null}
            {researcher.profile_url ? (
              <a
                href={researcher.profile_url}
                target="_blank"
                rel="noreferrer"
                className="inline-flex items-center gap-1 text-[11px] text-accent hover:underline"
              >
                OpenAlex <ArrowUpRight className="size-3" />
              </a>
            ) : null}
            {splitList(researcher.name_variants, ';').filter((name) => name !== researcher.full_name).length ? (
              <div className="mt-2 flex flex-wrap items-center gap-1.5 lg:col-span-2">
                <span className="text-[10.5px] text-muted">Other name forms in records:</span>
                {splitList(researcher.name_variants, ';')
                  .filter((name) => name !== researcher.full_name)
                  .map((name) => <Badge key={name}>{name}</Badge>)}
              </div>
            ) : null}
          </div>

          <section className="rounded-sm border border-line bg-paper p-3.5 lg:col-span-2">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <h3 className="text-[10px] font-semibold uppercase tracking-[0.07em] text-muted">
                OpenAlex researcher profile
              </h3>
              {profile?.profile_url ? (
                <a
                  href={profile.profile_url}
                  target="_blank"
                  rel="noreferrer"
                  className="inline-flex items-center gap-1 text-[11px] text-accent hover:underline"
                >
                  View source <ArrowUpRight className="size-3" />
                </a>
              ) : null}
            </div>
            {profileLoading ? (
              <p className="mt-2 inline-flex items-center gap-2 text-[12px] text-muted">
                <Loader2 className="size-3.5 animate-spin" /> Loading public profile metrics…
              </p>
            ) : profileError ? (
              <p className="mt-2 text-[12px] text-muted">
                OpenAlex profile details could not be loaded. The search evidence below is still available.
              </p>
            ) : profile?.available ? (
              <>
                {profile.display_name ? (
                  <p className="mt-2 text-[11.5px] text-muted">
                    OpenAlex name: <span className="font-medium text-ink">{profile.display_name}</span>
                    {profile.orcid ? <span className="ml-2 font-mono text-[10.5px]">ORCID {profile.orcid}</span> : null}
                  </p>
                ) : null}
                <dl className="mt-2 grid grid-cols-2 gap-2 sm:grid-cols-4">
                  {[
                    ['Works', profile.works_count],
                    ['Citations', profile.cited_by_count],
                    ['h-index', profile.h_index],
                    ['i10-index', profile.i10_index],
                  ].map(([label, value]) => (
                    <div key={label} className="rounded-sm border border-line bg-surface px-2.5 py-2">
                      <dt className="text-[10px] uppercase tracking-wide text-muted">{label}</dt>
                      <dd className="num mt-0.5 text-[15px] text-ink">
                        {typeof value === 'number' ? num(value) : '—'}
                      </dd>
                    </div>
                  ))}
                </dl>
                {profile.last_known_institutions?.length ? (
                  <div className="mt-3">
                    <p className="text-[10px] font-semibold uppercase tracking-wide text-muted">
                      OpenAlex listed affiliations
                    </p>
                    <div className="mt-1 flex flex-wrap gap-1.5">
                      {profile.last_known_institutions.map((item) => (
                        <span
                          key={`${item.id}-${item.name}`}
                          className="rounded-sm border border-line-strong bg-surface px-2 py-1 text-[11px] text-ink-soft"
                        >
                          {item.name || 'Institution'}{item.country_code ? ` · ${item.country_code}` : ''}
                        </span>
                      ))}
                    </div>
                  </div>
                ) : null}
                {profile.topics?.length ? (
                  <div className="mt-3 flex flex-wrap gap-1.5">
                    {profile.topics.map((item) => (
                      <span key={item} className="rounded-full bg-accent-soft px-2 py-0.5 text-[10.5px] text-accent">
                        {item}
                      </span>
                    ))}
                  </div>
                ) : null}
                <p className="mt-2 text-[10.5px] leading-relaxed text-muted">
                  OpenAlex profile totals are broader than this search and may update independently.
                  {profile.updated_date ? ` Profile record updated ${profile.updated_date}.` : ''}
                </p>
              </>
            ) : (
              <p className="mt-2 text-[12px] text-muted">
                No linked OpenAlex author profile was found. Use the ORCID and paper links below to verify identity.
              </p>
            )}
          </section>

          <section className="rounded-sm border border-line bg-paper p-3.5">
            <div className="flex items-center justify-between gap-3">
              <h3 className="text-[10px] font-semibold uppercase tracking-[0.07em] text-muted">
                Public email
              </h3>
              {researcher.email_public && researcher.email_source ? (
                <span
                  className="rounded-sm border border-line-strong bg-surface px-1.5 py-px text-[9.5px] font-semibold uppercase tracking-[0.06em] text-muted"
                  title={EMAIL_SOURCE_LABELS[researcher.email_source] ?? researcher.email_source}
                >
                  {EMAIL_SOURCE_SHORT[researcher.email_source] ?? researcher.email_source}
                </span>
              ) : null}
            </div>
            {researcher.email_public ? (
              <>
                <a
                  href={`mailto:${researcher.email_public}`}
                  className="mt-1.5 inline-flex max-w-full items-center gap-2 text-[13.5px] font-medium text-accent hover:underline"
                  title={EMAIL_SOURCE_LABELS[researcher.email_source] ?? 'Public email'}
                >
                  <Mail className="size-4 shrink-0 opacity-80" />
                  <span className="truncate font-mono">{researcher.email_public}</span>
                </a>
                <p className="mt-1 text-[11px] leading-relaxed text-muted">
                  {EMAIL_SOURCE_LABELS[researcher.email_source] ?? 'Published address'}
                </p>
              </>
            ) : (
              <p className="mt-1.5 text-[12px] text-muted">
                No public email was found in the metadata for this researcher.
              </p>
            )}
          </section>

          <section className="lg:col-span-2">
            <div className="mb-2 flex items-center justify-between gap-2">
              <h3 className="text-[11px] font-semibold uppercase tracking-[0.06em] text-muted">
                Invitation brief
              </h3>
              <div className="flex items-center gap-1">
                <button
                  type="button"
                  onClick={copyBrief}
                  title="Copy every detail this person needs for the LLM"
                  className="btn btn-ghost btn-sm"
                >
                  <Clipboard className="size-3.5" />
                  {briefCopied ? 'Copied' : 'Brief'}
                </button>
                <button
                  type="button"
                  onClick={copyJson}
                  title="Copy the same details as JSON, ready for an LLM call"
                  className="btn btn-ghost btn-sm"
                >
                  <Braces className="size-3.5" />
                  {jsonCopied ? 'Copied' : 'JSON'}
                </button>
                <button
                  type="button"
                  onClick={() => setEditingTemplate((value) => !value)}
                  aria-pressed={editingTemplate}
                  title="Edit the invitation template used for the preview"
                  className="btn btn-ghost btn-sm"
                >
                  <Pencil className="size-3.5" />
                  {editingTemplate ? 'Done' : 'Template'}
                </button>
              </div>
            </div>

            {editingTemplate ? (
              <div className="space-y-2">
                <textarea
                  value={template}
                  onChange={(event) => updateTemplate(event.target.value)}
                  rows={14}
                  spellCheck={false}
                  aria-label="Invitation template"
                  className="field h-auto w-full resize-y px-2.5 py-2 font-mono text-[12px] leading-relaxed"
                />
                <div className="flex flex-wrap gap-1">
                  {TEMPLATE_PLACEHOLDERS.map((key) => (
                    <button
                      key={key}
                      type="button"
                      onClick={() => updateTemplate(`${template}\n{${key}}`)}
                      title={`Append {${key}} to the template`}
                      className="rounded-sm border border-line bg-paper px-1.5 py-px font-mono text-[10.5px] text-muted transition hover:border-accent hover:text-accent"
                    >
                      {key}
                    </button>
                  ))}
                </div>
                <div className="flex items-center justify-between gap-2">
                  <span className="text-[10.5px] leading-relaxed text-faint">
                    Saved on this device. Unknown tags stay as typed.
                  </span>
                  <button
                    type="button"
                    onClick={() => updateTemplate(DEFAULT_TEMPLATE)}
                    className="btn btn-ghost btn-sm"
                  >
                    <RotateCcw className="size-3.5" /> Reset
                  </button>
                </div>
              </div>
            ) : (
              <pre className="max-h-[320px] overflow-auto whitespace-pre-wrap rounded-sm border border-line bg-paper p-3.5 text-[12px] leading-relaxed text-ink-soft">
                {rendered}
              </pre>
            )}

            <dl className="mt-2 grid grid-cols-2 gap-x-4 gap-y-1 text-[11.5px]">
              <div className="flex justify-between gap-2">
                <dt className="text-muted">First author</dt>
                <dd className="num text-ink">{researcher.first_author_papers ?? 0}</dd>
              </div>
              <div className="flex justify-between gap-2">
                <dt className="text-muted">Last author</dt>
                <dd className="num text-ink">{researcher.last_author_papers ?? 0}</dd>
              </div>
              <div className="flex justify-between gap-2">
                <dt className="text-muted">Corresponding</dt>
                <dd className="num text-ink">{researcher.corresponding_papers ?? 0}</dd>
              </div>
              <div className="flex justify-between gap-2">
                <dt className="text-muted">Papers / citations</dt>
                <dd className="num text-ink">
                  {researcher.paper_count} / {researcher.citation_count}
                </dd>
              </div>
            </dl>
            {researcher.author_position_summary ? (
              <p className="mt-1.5 text-[11px] leading-relaxed text-muted">
                Byline positions: {bylineSummary(researcher.author_position_summary)} —{' '}
                {positionPhrase(researcher)}.
              </p>
            ) : null}
          </section>

          <section>
            <h3 className="mb-2 text-[11px] font-semibold uppercase tracking-[0.06em] text-muted">
              Country evidence
            </h3>
            <div className="rounded-sm border border-line bg-paper p-3.5">
              <div className="flex items-center justify-between gap-3">
                <span className="text-[15px] text-ink">
                  {researcher.country || 'Not resolved'}
                  {researcher.country_code ? (
                    <span className="ml-2 font-mono text-[11px] text-faint">{researcher.country_code}</span>
                  ) : null}
                </span>
                <ConfidenceChip value={researcher.country_confidence} />
              </div>
              <dl className="mt-3 space-y-1.5 text-[12px]">
                <div className="flex justify-between gap-4">
                  <dt className="text-muted">Source</dt>
                  <dd className="text-right text-ink">
                    {SOURCE_LABELS[researcher.country_source] ?? researcher.country_source ?? '—'}
                  </dd>
                </div>
                <div className="flex justify-between gap-4">
                  <dt className="text-muted">Works in this run</dt>
                  <dd className="num text-right text-ink">{researcher.paper_count}</dd>
                </div>
                <div className="flex justify-between gap-4">
                  <dt className="text-muted">Years</dt>
                  <dd className="num text-right text-ink">
                    {researcher.first_year || '—'}–{researcher.last_year || '—'}
                  </dd>
                </div>
                {researcher._affiliation_raw ? (
                  <div className="flex justify-between gap-4">
                    <dt className="shrink-0 text-muted">Affiliation</dt>
                    <dd className="text-right text-ink-soft">{researcher._affiliation_raw}</dd>
                  </div>
                ) : null}
              </dl>
            </div>
            <p className="mt-2 text-[11px] leading-relaxed text-muted">
              This is publication affiliation metadata, not nationality or a verified current appointment.
              The country follows the latest publication-year evidence; the displayed institution is the
              most frequently reported institution in that country.
            </p>
            {researcher._affiliations?.length ? (
              <details className="mt-2 rounded-sm border border-line bg-paper px-3 py-2">
                <summary className="cursor-pointer text-[11px] font-medium text-accent">
                  Affiliation evidence from this run ({researcher._affiliations.length})
                </summary>
                <ul className="mt-2 space-y-1.5">
                  {researcher._affiliations.map((item) => (
                    <li key={`${item.name}-${item.country_code}-${item.openalex_id}`} className="flex flex-wrap justify-between gap-x-4 gap-y-0.5 border-t border-line pt-1.5 text-[11px]">
                      <span className="text-ink-soft">
                        {item.name || 'Institution not named'}{item.country_code ? ` · ${item.country_code}` : ''}
                      </span>
                      <span className="num text-muted">
                        {item.works_count} works · latest {item.last_year || 'year unknown'} · {item.source}
                      </span>
                    </li>
                  ))}
                </ul>
              </details>
            ) : null}
          </section>

          {researcher.primary_venue ? (
            <section>
              <h3 className="mb-2 text-[11px] font-semibold uppercase tracking-[0.06em] text-muted">
                Venue evidence
              </h3>
              <div className="rounded-sm border border-line bg-paper p-3.5">
                <div className="flex items-start justify-between gap-3">
                  <div className="min-w-0">
                    <div className="truncate text-[15px] text-ink" title={researcher.top_venues || researcher.primary_venue}>
                      {researcher.primary_venue}
                    </div>
                    <div className="mt-1 flex flex-wrap gap-1">
                      <Badge>
                        {VENUE_TYPE_LABELS[researcher.venue_detail?.venue_type ?? 'unknown'] ??
                          researcher.venue_detail?.venue_type ??
                          'Venue'}
                      </Badge>
                      {researcher.venue_detail?.is_diamond === true ? <Badge>Diamond</Badge> : null}
                      {researcher.venue_detail?.is_diamond !== true &&
                      researcher.venue_detail?.oa_status &&
                      researcher.venue_detail.oa_status !== 'unknown' ? (
                        <Badge>
                          {OA_STATUS_LABELS[researcher.venue_detail.oa_status] ??
                            researcher.venue_detail.oa_status}
                        </Badge>
                      ) : null}
                    </div>
                  </div>
                  {researcher.venue_detail?.homepage_url ? (
                    <a
                      href={researcher.venue_detail.homepage_url}
                      target="_blank"
                      rel="noreferrer"
                      className="inline-flex shrink-0 items-center gap-1 text-[11px] text-accent hover:underline"
                      title={`${researcher.venue_detail.homepage_url}${
                        researcher.venue_detail.url_status
                          ? ` · ${researcher.venue_detail.url_status}`
                          : ''
                      }`}
                    >
                      Site <ArrowUpRight className="size-3" />
                    </a>
                  ) : null}
                </div>
                <dl className="mt-3 space-y-1.5 text-[12px]">
                  <div className="flex justify-between gap-4">
                    <dt className="text-muted">Papers in journals / preprints</dt>
                    <dd className="num text-right text-ink">
                      {researcher.n_journal ?? 0} / {researcher.n_preprint ?? 0}
                    </dd>
                  </div>
                  <div className="flex justify-between gap-4">
                    <dt className="text-muted">Diamond papers</dt>
                    <dd className="num text-right text-ink">
                      {researcher.n_diamond_venue ?? 0}{' '}
                      <span className="text-faint">
                        ({Math.round((researcher.diamond_share ?? 0) * 100)}%)
                      </span>
                    </dd>
                  </div>
                  {researcher.top_venues ? (
                    <div className="flex justify-between gap-4">
                      <dt className="shrink-0 text-muted">Top venues</dt>
                      <dd className="text-right text-ink-soft">{researcher.top_venues}</dd>
                    </div>
                  ) : null}
                </dl>
              </div>
              <p className="mt-2 text-[11px] leading-relaxed text-muted">
                Venues are matched by ISSN or OpenAlex source, never by name alone. Diamond means
                DOAJ or OpenAlex evidence of no article processing charge; unknown stays blank.
              </p>
            </section>
          ) : null}

          {topics.length ? (
            <section>
              <h3 className="mb-2 text-[11px] font-semibold uppercase tracking-[0.06em] text-muted">Topics</h3>
              <div className="flex flex-wrap gap-1.5">
                {topics.map((topic) => (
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

          <section className="lg:col-span-2">
            <h3 className="mb-2 text-[11px] font-semibold uppercase tracking-[0.06em] text-muted">
              Papers in this run ({positions.length || papers.length})
            </h3>
            {positions.length ? (
              <ul className="space-y-1.5">
                {positions.map((item, index) => (
                  <li
                    key={`${item.doi || item.title}-${index}`}
                    className="rounded-sm border border-line bg-paper px-3 py-2 text-[12px] leading-relaxed text-ink-soft"
                  >
                    <div className="flex items-start justify-between gap-2">
                      <span className="min-w-0">
                        {item.title}
                        {item.year ? ` (${item.year})` : ''}
                      </span>
                      <Badge title={`Author position ${item.position} of ${item.total_authors} on this paper`}>
                        {bylineLabel(item.position, item.total_authors)}
                      </Badge>
                    </div>
                    <div className="mt-1 flex flex-wrap items-center gap-x-2 gap-y-0.5 text-[10.5px] text-faint">
                      {item.venue ? <span>{item.venue}</span> : null}
                      <span className="num">{num(item.citations)} citations</span>
                      {item.corresponding ? (
                        <span className="font-semibold uppercase tracking-[0.06em] text-muted">
                          corresponding
                        </span>
                      ) : null}
                      {item.doi ? (
                        <a
                          href={`https://doi.org/${item.doi}`}
                          target="_blank"
                          rel="noreferrer"
                          className="font-mono text-accent hover:underline"
                        >
                          {item.doi}
                        </a>
                      ) : null}
                    </div>
                  </li>
                ))}
              </ul>
            ) : (
              <ul className="space-y-1.5">
                {papers.map((paper) => {
                  const match = paper.match(/\[(10\.[^\]]+)\]$/)
                  const label = match ? paper.replace(match[0], '').trim() : paper
                  return (
                    <li
                      key={paper}
                      className="rounded-sm border border-line bg-paper px-3 py-2 text-[12px] leading-relaxed text-ink-soft"
                    >
                      {label}
                      {match ? (
                        <a
                          href={`https://doi.org/${match[1]}`}
                          target="_blank"
                          rel="noreferrer"
                          className="mt-0.5 block font-mono text-[10.5px] text-accent hover:underline"
                        >
                          {match[1]}
                        </a>
                      ) : null}
                    </li>
                  )
                })}
              </ul>
            )}
            {positions.length && papers.length > positions.length ? (
              <p className="mt-1.5 text-[11px] text-faint">
                Showing the {positions.length} most cited of {papers.length} papers in this run.
              </p>
            ) : null}
          </section>

          <section>
            <h3 className="mb-1 text-[11px] font-semibold uppercase tracking-[0.06em] text-muted">Sources</h3>
            <p className="text-[11px] text-muted">
              {splitList(researcher.sources, ';').map(sourceLabel).join(' · ') || '—'}
            </p>
          </section>
        </div>
        </div>

        <footer className="flex items-center gap-2 border-t border-line bg-surface px-4 py-3.5 sm:px-8 lg:px-12">
          <button onClick={copy} className="btn btn-sm">
            <Clipboard className="size-3.5" />
            {copied ? 'Copied' : 'Copy row'}
          </button>
          <span className="num ml-auto text-[11px] text-faint">
            updated {researcher.last_updated?.slice(0, 10)}
          </span>
        </footer>
      </aside>
    </div>
  )
}
