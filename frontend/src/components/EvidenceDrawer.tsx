import { ArrowUpRight, Braces, Clipboard, Mail, Pencil, RotateCcw, X } from 'lucide-react'
import { useState } from 'react'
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
import type { Researcher } from '../types'
import { Badge, ConfidenceChip } from './ui'

export function EvidenceDrawer({ researcher, onClose }: { researcher: Researcher; onClose: () => void }) {
  const [copied, setCopied] = useState(false)
  const [briefCopied, setBriefCopied] = useState(false)
  const [jsonCopied, setJsonCopied] = useState(false)
  const [editingTemplate, setEditingTemplate] = useState(false)
  const [template, setTemplate] = useState(loadTemplate)
  const papers = splitList(researcher.papers, '|')
  const topics = splitList(researcher.topics, ';')
  const positions = researcher._paper_positions ?? []
  const rendered = renderTemplate(template, briefFields(researcher))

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
        className="slide-in relative flex h-full w-full flex-col overflow-hidden bg-surface"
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
            <span className="num text-[11px] text-muted">
              identity {researcher.identity_confidence?.toFixed(2)}
            </span>
            {researcher.orcid ? <Badge title={researcher.orcid}>ORCID {researcher.orcid}</Badge> : null}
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
          </div>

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
                Byline distribution {researcher.author_position_summary} — {positionPhrase(researcher)}.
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
              Country is the country of the researcher's institution, not their nationality. Multi-affiliation
              authors resolve to the most recent affiliation we can evidence.
            </p>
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
                      <Badge title={`Author ${item.position} of ${item.total_authors} on this paper`}>
                        {ordinal(item.position)}
                        {item.total_authors > 1 ? ` of ${item.total_authors}` : ''}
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
