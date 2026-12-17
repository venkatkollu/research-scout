import { TriangleAlert } from 'lucide-react'
import {
  EMAIL_SOURCE_LABELS,
  SOURCE_LABELS,
  WORK_TYPE_LABELS,
  duration,
  flag,
  num,
  sourceLabel,
} from '../lib/format'
import type { Coverage } from '../types'

export function CoveragePanel({ coverage }: { coverage: Coverage }) {
  const countryRows = Object.entries(coverage.country_sources).sort((a, b) => b[1] - a[1])
  const totalAuthors = coverage.authors.total || 1
  const sourceHints: Record<string, string> = {
    openalex: 'works, institutions, country codes',
    semantic_scholar: 'extra coverage, abstracts',
    arxiv: 'preprints',
    crossref: 'DOI authority',
    europepmc: 'life sciences',
    pubmed: 'MEDLINE + affiliations',
    doaj: 'open access journals',
    hal: 'French open archive',
  }

  return (
    <div className="grid gap-3 lg:grid-cols-2">
      {coverage.warnings.length ? (
        <div className="space-y-2 lg:col-span-2">
          {coverage.warnings.map((warning) => (
            <div
              key={warning}
              className="flex items-start gap-2 rounded-sm border border-warn-line bg-warn-soft px-3 py-2.5 text-[12px] leading-relaxed text-warn"
            >
              <TriangleAlert className="mt-0.5 size-3.5 shrink-0" />
              {warning}
            </div>
          ))}
        </div>
      ) : null}

      {coverage.filters ? (
        <section className="card p-4">
          <h2 className="text-[13px] font-semibold text-ink">Search filters</h2>
          <p className="mt-0.5 text-[11px] text-muted">
            {coverage.filters.countries.length || coverage.filters.work_types.length
              ? `Kept ${num(coverage.filters.works_out)} of ${num(coverage.filters.works_in)} unique works after filtering.`
              : `No country or type filter — all ${num(coverage.filters.works_out)} unique works were searched.`}
          </p>
          {coverage.filters.countries.length || coverage.filters.work_types.length ? (
            <div className="mt-3 flex flex-wrap items-center gap-1.5">
              {coverage.filters.countries.length ? (
                <span className="rounded-sm border border-line bg-paper px-1.5 py-0.5 text-[11px] text-ink">
                  {coverage.filters.countries.map((code) => `${flag(code)} ${code}`).join(' · ')}
                </span>
              ) : null}
              {coverage.filters.work_types.map((type) => (
                <span
                  key={type}
                  className="rounded-sm border border-accent/40 bg-accent/10 px-1.5 py-0.5 text-[11px] text-accent"
                >
                  {WORK_TYPE_LABELS[type] ?? type}
                </span>
              ))}
            </div>
          ) : null}
          <div className="mt-3 grid grid-cols-3 gap-2 border-b border-line pb-3 text-center">
            <div>
              <div className="num text-[18px] font-semibold text-ink">{num(coverage.filters.dropped_type)}</div>
              <div className="text-[10px] uppercase tracking-[0.06em] text-muted">wrong type</div>
            </div>
            <div>
              <div className="num text-[18px] font-semibold text-ink">{num(coverage.filters.dropped_country)}</div>
              <div className="text-[10px] uppercase tracking-[0.06em] text-muted">other country</div>
            </div>
            <div>
              <div className="num text-[18px] font-semibold text-ink">{num(coverage.filters.unknown_country)}</div>
              <div className="text-[10px] uppercase tracking-[0.06em] text-muted">no country evidence</div>
            </div>
          </div>
          <ul className="mt-3 space-y-1 text-[11.5px] text-muted">
            {Object.entries(coverage.filters.type_counts ?? {})
              .sort((a, b) => b[1] - a[1])
              .map(([type, count]) => (
                <li key={type} className="flex justify-between">
                  <span>{WORK_TYPE_LABELS[type] ?? type}</span>
                  <span className="num">{count}</span>
                </li>
              ))}
          </ul>
          <p className="mt-3 border-t border-line pt-2 text-[11px] leading-relaxed text-muted">
            A work is credited to a country only through its own author institution records. Works with
            no institution are dropped by a country filter, not assumed.
          </p>
        </section>
      ) : null}

      <section className="card p-4">
        <h2 className="text-[13px] font-semibold text-ink">Sources queried</h2>
        <p className="mt-0.5 text-[11px] text-muted">Every row is a free API call, cached on disk by request hash.</p>
        <table className="mt-3 w-full text-[12px]">
          <thead>
            <tr className="border-b-2 border-ink text-left text-[10px] uppercase tracking-[0.06em] text-muted">
              <th className="pb-1.5 font-semibold">Source</th>
              <th className="pb-1.5 text-right font-semibold">Returned</th>
              <th className="pb-1.5 text-right font-semibold">Latency</th>
              <th className="pb-1.5 text-right font-semibold">Status</th>
            </tr>
          </thead>
          <tbody>
            {coverage.sources.map((source) => (
              <tr key={source.source} className="border-b border-line last:border-b-0">
                <td className="py-2 text-ink">
                  <span className="flex items-center gap-2">
                    <span
                      className={`inline-block size-1.5 rounded-full ${source.status === 'ok' ? 'bg-good' : 'bg-bad'}`}
                    />
                    {sourceLabel(source.source)}
                    <span className="hidden text-[10.5px] text-faint sm:inline">
                      {sourceHints[source.source] ?? ''}
                    </span>
                  </span>
                </td>
                <td className="num py-2 text-right text-ink">{num(source.returned)}</td>
                <td className="num py-2 text-right text-muted">{duration(source.ms)}</td>
                <td className="py-2 text-right" title={source.error ?? ''}>
                  <span className={`text-[11px] font-medium ${source.status === 'ok' ? 'text-good' : 'text-bad'}`}>
                    {source.status === 'ok' ? 'ok' : 'failed'}
                  </span>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </section>

      <section className="card p-4">
        <h2 className="text-[13px] font-semibold text-ink">Country evidence</h2>
        <p className="mt-0.5 text-[11px] text-muted">
          {coverage.authors.with_country} of {coverage.authors.total} researchers ({coverage.authors.pct_country}%)
          carry an evidenced institution country.
        </p>
        <div className="mt-4 space-y-2.5">
          {countryRows.map(([source, count]) => (
            <div key={source}>
              <div className="flex items-baseline justify-between text-[12px]">
                <span className="text-ink">{SOURCE_LABELS[source] ?? source}</span>
                <span className="num text-muted">
                  {count} · {Math.round((100 * count) / totalAuthors)}%
                </span>
              </div>
              <div className="mt-1 h-1.5 overflow-hidden rounded-full bg-line">
                <div
                  className={`h-full rounded-full ${source === 'unresolved' ? 'bg-line-strong' : 'bg-accent/80'}`}
                  style={{ width: `${Math.max(1, (100 * count) / totalAuthors)}%` }}
                />
              </div>
            </div>
          ))}
        </div>
      </section>

      <section className="card p-4">
        <h2 className="text-[13px] font-semibold text-ink">Email evidence</h2>
        <p className="mt-0.5 text-[11px] text-muted">
          {coverage.authors.with_email ?? 0} of {coverage.authors.total} researchers (
          {Math.round((100 * (coverage.authors.with_email ?? 0)) / totalAuthors)}%) carry a public email.
        </p>
        <div className="mt-4 space-y-2.5">
          {Object.entries(coverage.authors.email_sources ?? {})
            .sort((a, b) => b[1] - a[1])
            .map(([source, count]) => (
              <div key={source}>
                <div className="flex items-baseline justify-between text-[12px]">
                  <span className="text-ink">{EMAIL_SOURCE_LABELS[source] ?? source}</span>
                  <span className="num text-muted">
                    {count} · {Math.round((100 * count) / totalAuthors)}%
                  </span>
                </div>
                <div className="mt-1 h-1.5 overflow-hidden rounded-full bg-line">
                  <div
                    className="h-full rounded-full bg-accent/80"
                    style={{ width: `${Math.max(1, (100 * count) / totalAuthors)}%` }}
                  />
                </div>
              </div>
            ))}
          {Object.keys(coverage.authors.email_sources ?? {}).length === 0 ? (
            <p className="text-[11.5px] text-muted">No public email was published in the metadata for this run.</p>
          ) : null}
        </div>
      </section>

      {coverage.venues ? (
        <section className="card p-4">
          <h2 className="text-[13px] font-semibold text-ink">Venue coverage</h2>
          <p className="mt-0.5 text-[11px] text-muted">
            {coverage.venues.pct_papers}% of papers matched a venue;{' '}
            {coverage.venues.pct_with_url}% of venues have a verified homepage.
          </p>
          <div className="mt-3 grid grid-cols-4 gap-2 border-b border-line pb-3 text-center">
            <div>
              <div className="num text-[18px] font-semibold text-ink">{num(coverage.venues.total)}</div>
              <div className="text-[10px] uppercase tracking-[0.06em] text-muted">venues</div>
            </div>
            <div>
              <div className="num text-[18px] font-semibold text-ink">{num(coverage.venues.diamond)}</div>
              <div className="text-[10px] uppercase tracking-[0.06em] text-muted">diamond</div>
            </div>
            <div>
              <div className="num text-[18px] font-semibold text-ink">{num(coverage.venues.with_url)}</div>
              <div className="text-[10px] uppercase tracking-[0.06em] text-muted">with site</div>
            </div>
            <div>
              <div className="num text-[18px] font-semibold text-ink">{num(coverage.venues.ambiguous)}</div>
              <div className="text-[10px] uppercase tracking-[0.06em] text-muted">ambiguous</div>
            </div>
          </div>
          <ul className="mt-3 space-y-1 text-[11.5px] text-muted">
            <li className="flex justify-between"><span>enriched from OpenAlex</span><span className="num">{coverage.venues.openalex_enriched}</span></li>
            <li className="flex justify-between"><span>enriched from DOAJ</span><span className="num">{coverage.venues.doaj_enriched}</span></li>
            <li className="flex justify-between"><span>APC evidence known</span><span className="num">{coverage.venues.diamond_known}</span></li>
            <li className="flex justify-between"><span>links verified</span><span className="num">{coverage.venues.url_verified}</span></li>
            <li className="flex justify-between"><span>links blocked by bot wall (kept, flagged)</span><span className="num">{coverage.venues.url_blocked ?? 0}</span></li>
            <li className="flex justify-between"><span>links unreachable (kept, flagged)</span><span className="num">{coverage.venues.url_unreachable}</span></li>
          </ul>
          <p className="mt-3 border-t border-line pt-2 text-[11px] leading-relaxed text-muted">
            Diamond means DOAJ or OpenAlex evidence of zero APC. Missing APC evidence stays unknown,
            and an ambiguous venue name never gets a single auto-picked homepage.
          </p>
        </section>
      ) : null}

      <section className="card p-4">
        <h2 className="text-[13px] font-semibold text-ink">Deduplication</h2>
        <div className="mt-3 grid grid-cols-3 gap-3 border-b border-line pb-3 text-center">
          <div>
            <div className="num text-[18px] font-semibold text-ink">{num(coverage.dedupe.input)}</div>
            <div className="text-[10px] uppercase tracking-[0.06em] text-muted">records</div>
          </div>
          <div>
            <div className="num text-[18px] font-semibold text-ink">{num(coverage.dedupe.unique)}</div>
            <div className="text-[10px] uppercase tracking-[0.06em] text-muted">unique</div>
          </div>
          <div>
            <div className="num text-[18px] font-semibold text-ink">{num(coverage.dedupe.duplicates_removed)}</div>
            <div className="text-[10px] uppercase tracking-[0.06em] text-muted">merged</div>
          </div>
        </div>
        <ul className="mt-3 space-y-1 text-[11.5px] text-muted">
          <li className="flex justify-between"><span>matched by DOI</span><span className="num">{coverage.dedupe.by_doi}</span></li>
          <li className="flex justify-between"><span>matched by arXiv ID</span><span className="num">{coverage.dedupe.by_arxiv}</span></li>
          <li className="flex justify-between"><span>matched by title + year</span><span className="num">{coverage.dedupe.by_title}</span></li>
          <li className="flex justify-between"><span>matched fuzzy</span><span className="num">{coverage.dedupe.by_fuzzy}</span></li>
        </ul>
      </section>

      <section className="card p-4">
        <h2 className="text-[13px] font-semibold text-ink">Run details</h2>
        <dl className="mt-3 space-y-1.5 text-[12px]">
          <div className="flex justify-between"><dt className="text-muted">Total time</dt><dd className="num text-ink">{duration(coverage.timings_ms.total)}</dd></div>
          <div className="flex justify-between"><dt className="text-muted">Works enriched with OpenAlex</dt><dd className="num text-ink">{coverage.enriched_works}</dd></div>
          <div className="flex justify-between"><dt className="text-muted">Years</dt><dd className="num text-ink">{coverage.plan.year_from}–{coverage.plan.year_to}</dd></div>
          <div className="flex justify-between gap-4"><dt className="shrink-0 text-muted">Keywords</dt><dd className="text-right text-ink">{coverage.plan.keywords.join(', ') || '—'}</dd></div>
          <div className="flex justify-between gap-4"><dt className="shrink-0 text-muted">Sources</dt><dd className="text-right text-ink">{(coverage.plan.sources ?? []).map(sourceLabel).join(', ') || '—'}</dd></div>
        </dl>
        <p className="mt-3 border-t border-line pt-2 text-[11px] leading-relaxed text-muted">
          Blank countries mean the upstream metadata had no affiliation — nothing was inferred from names.
        </p>
      </section>
    </div>
  )
}
