import { useEffect, useMemo, useState } from 'react'
import { ChevronDown, Globe, Loader2, Mail, Search } from 'lucide-react'
import { fetchCountries } from '../api'
import { DEPTH_OPTIONS, SOURCES, WORK_TYPES, flag, num } from '../lib/format'

// Mirrors backend `agents/plan.DEPTH_LIMITS`: (works per non-OpenAlex source, OpenAlex pages).
// Used only to tell people what a run will actually reach before they start it.
const DEPTH_SCALE: Record<number, { perSource: number; pages: number }> = {
  1: { perSource: 50, pages: 1 },
  2: { perSource: 100, pages: 2 },
  3: { perSource: 200, pages: 6 },
  4: { perSource: 600, pages: 30 },
}
import type { CountryOption, JobRequest } from '../types'

const EXAMPLES = [
  'perovskite stability',
  'federated learning medical imaging',
  'CRISPR delivery solid tumors',
  'quantum error correction',
  'urban heat island mitigation',
]

const YEAR_NOW = new Date().getFullYear()

export function SearchForm({
  onSubmit,
  busy,
  error,
  initialTopic = '',
}: {
  onSubmit: (payload: JobRequest) => void
  busy: boolean
  error: string | null
  initialTopic?: string
}) {
  const [topic, setTopic] = useState(initialTopic)
  const [open, setOpen] = useState(false)
  const [yearFrom, setYearFrom] = useState(YEAR_NOW - 7)
  const [yearTo, setYearTo] = useState(YEAR_NOW)
  const [maxWorks, setMaxWorks] = useState(200)
  // Set only when Maximum raised the size for us, so the note disappears the moment
  // the user picks their own number.
  const [sizeRaised, setSizeRaised] = useState(false)
  const [minPapers, setMinPapers] = useState(1)
  const [depth, setDepth] = useState(2)
  const [venueEnrich, setVenueEnrich] = useState(true)
  const [emailOnly, setEmailOnly] = useState(true)
  const [sources, setSources] = useState<string[]>(SOURCES.map((source) => source.id))
  const [workTypes, setWorkTypes] = useState<string[]>([])
  const [countries, setCountries] = useState<string[]>([])
  const [countryOptions, setCountryOptions] = useState<CountryOption[]>([])
  const [countryQuery, setCountryQuery] = useState('')

  useEffect(() => {
    fetchCountries()
      .then((response) => setCountryOptions(response.countries))
      .catch(() => undefined) // the picker simply stays empty; the run still works worldwide
  }, [])

  const toggleSource = (id: string) => {
    setSources((current) =>
      current.includes(id) ? current.filter((item) => item !== id) : [...current, id],
    )
  }

  const toggleType = (id: string) => {
    setWorkTypes((current) =>
      current.includes(id) ? current.filter((item) => item !== id) : [...current, id],
    )
  }

  const toggleCountry = (code: string) => {
    setCountries((current) =>
      current.includes(code) ? current.filter((item) => item !== code) : [...current, code],
    )
  }

  const countryNames = useMemo(
    () => new Map(countryOptions.map((option) => [option.code, option.name])),
    [countryOptions],
  )

  const visibleCountries = useMemo(() => {
    const needle = countryQuery.trim().toLowerCase()
    if (!needle) return countryOptions
    return countryOptions.filter((option) => option.name.toLowerCase().includes(needle))
  }, [countryOptions, countryQuery])

  const countrySummary = countries.length
    ? countries.length <= 2
      ? countries.map((code) => countryNames.get(code) ?? code).join(', ')
      : `${countryNames.get(countries[0]) ?? countries[0]} +${countries.length - 1}`
    : 'Worldwide'

  const depthHint = DEPTH_OPTIONS.find((option) => option.value === depth)?.hint ?? ''
  const scale = DEPTH_SCALE[depth] ?? DEPTH_SCALE[2]
  const openalexSelected = sources.includes('openalex')
  const openalexWorks = openalexSelected
    ? Math.min(maxWorks * (depth >= 3 ? 2 : 1), scale.pages * 200)
    : 0
  const otherSources = sources.filter((source) => source !== 'openalex').length
  const estimatedWorks = openalexWorks + otherSources * Math.min(maxWorks, scale.perSource)

  const submit = (event: React.FormEvent) => {
    event.preventDefault()
    if (!topic.trim() || busy || !sources.length) return
    onSubmit({
      topic: topic.trim(),
      year_from: Math.min(yearFrom, yearTo),
      year_to: Math.max(yearFrom, yearTo),
      max_works: maxWorks,
      min_papers: minPapers,
      sources,
      venue_enrich: venueEnrich,
      countries,
      work_types: workTypes,
      email_only: emailOnly,
      depth,
    })
  }

  return (
    <section className="card fade-in p-5 pb-4" aria-label="Search">
      <form onSubmit={submit}>
        <div className="flex flex-col gap-2.5 sm:flex-row">
          <div className="relative flex-1">
            <Search
              className="pointer-events-none absolute left-3.5 top-1/2 size-4 -translate-y-1/2 text-muted"
              aria-hidden="true"
            />
            <input
              id="topic-input"
              autoFocus
              value={topic}
              onChange={(event) => setTopic(event.target.value)}
              placeholder="Enter a research topic, e.g. federated learning healthcare"
              aria-label="Research topic"
              autoComplete="off"
              spellCheck={false}
              className="field h-[46px] w-full rounded pl-10 pr-3 text-[16px]"
            />
          </div>
          <button
            type="submit"
            disabled={!topic.trim() || busy || !sources.length}
            className="btn btn-primary h-[46px] px-6 text-[14px]"
          >
            {busy ? <Loader2 className="size-4 animate-spin" /> : null}
            {busy ? 'Starting…' : 'Find researchers'}
          </button>
        </div>

        <div className="mt-3 flex flex-wrap items-center gap-1.5">
          <span className="mr-1 text-[11px] uppercase tracking-[0.05em] text-faint">Try</span>
          {EXAMPLES.map((example) => (
            <button
              key={example}
              type="button"
              onClick={() => setTopic(example)}
              className="rounded-sm border border-line bg-paper px-2 py-0.5 text-[12px] text-muted transition hover:border-line-strong hover:text-ink"
            >
              {example}
            </button>
          ))}
        </div>

        <div className="mt-3.5 flex flex-wrap items-center gap-x-6 gap-y-3 border-t border-line pt-3.5 text-[13px]">
          <div className="flex flex-wrap items-center gap-x-3 gap-y-1.5">
            <span className="text-[11px] font-semibold uppercase tracking-[0.05em] text-muted">
              Sources
            </span>
            {SOURCES.map((source) => (
              <label
                key={source.id}
                title={source.hint}
                className="inline-flex cursor-pointer select-none items-center gap-1.5 text-ink"
              >
                <input
                  type="checkbox"
                  checked={sources.includes(source.id)}
                  onChange={() => toggleSource(source.id)}
                  className="size-3.5 accent-accent"
                />
                {source.label}
              </label>
            ))}
          </div>
        </div>

        <div className="mt-3 flex flex-wrap items-center gap-x-6 gap-y-3 border-t border-line pt-3 text-[13px]">
          <div className="flex items-center gap-2">
            <span className="text-[11px] font-semibold uppercase tracking-[0.05em] text-muted">
              Year
            </span>
            <input
              type="number"
              value={yearFrom}
              min={1990}
              max={YEAR_NOW + 1}
              aria-label="From year"
              onChange={(event) => setYearFrom(Number(event.target.value))}
              className="field w-20 text-center"
            />
            <span className="text-muted">–</span>
            <input
              type="number"
              value={yearTo}
              min={1990}
              max={YEAR_NOW + 1}
              aria-label="To year"
              onChange={(event) => setYearTo(Number(event.target.value))}
              className="field w-20 text-center"
            />
          </div>

          <div className="flex items-center gap-2">
            <span className="text-[11px] font-semibold uppercase tracking-[0.05em] text-muted">
              Country
            </span>
            <details className="group relative">
              <summary
                title="Keep only works with at least one author institution in these countries. A work with no institution record is dropped, never guessed."
                className="field inline-flex h-[30px] cursor-pointer select-none list-none items-center gap-1.5"
              >
                <Globe className="size-3.5 shrink-0 text-muted" aria-hidden="true" />
                <span className="max-w-[190px] truncate">{countrySummary}</span>
                <ChevronDown
                  className="size-3.5 shrink-0 text-muted transition-transform group-open:rotate-180"
                  aria-hidden="true"
                />
              </summary>
              <div className="absolute left-0 top-full z-40 mt-1 w-[290px] rounded-sm border border-line bg-surface p-2 shadow-xl">
                <input
                  value={countryQuery}
                  onChange={(event) => setCountryQuery(event.target.value)}
                  placeholder="Search countries"
                  aria-label="Search countries"
                  className="field h-[30px] w-full"
                />
                <ul className="mt-2 max-h-56 overflow-y-auto">
                  {visibleCountries.map((option) => (
                    <li key={option.code}>
                      <label className="flex cursor-pointer select-none items-center gap-2 rounded-sm px-1.5 py-1 text-[12.5px] text-ink hover:bg-wash">
                        <input
                          type="checkbox"
                          checked={countries.includes(option.code)}
                          onChange={() => toggleCountry(option.code)}
                          className="size-3.5 accent-accent"
                        />
                        <span className="truncate">
                          {flag(option.code)} {option.name}
                        </span>
                      </label>
                    </li>
                  ))}
                  {!visibleCountries.length ? (
                    <li className="px-1.5 py-2 text-[12px] text-muted">
                      {countryOptions.length ? 'No country matches.' : 'Country list unavailable — runs stay worldwide.'}
                    </li>
                  ) : null}
                </ul>
                <div className="mt-2 flex items-center justify-between border-t border-line pt-2 text-[11.5px] text-muted">
                  <span>{countries.length ? `${countries.length} selected` : 'Worldwide'}</span>
                  <button
                    type="button"
                    onClick={() => setCountries([])}
                    className="text-accent hover:underline"
                  >
                    Clear
                  </button>
                </div>
              </div>
            </details>
          </div>

          <div className="flex items-center gap-2">
            <span className="text-[11px] font-semibold uppercase tracking-[0.05em] text-muted">
              Depth
            </span>
            <select
              value={depth}
              aria-label="Search depth"
              title={depthHint}
              onChange={(event) => {
                const value = Number(event.target.value)
                setDepth(value)
                // Maximum depth exists to reach as many people as possible; leaving the
                // size at 200 would cap it before it started.
                if (value >= 4 && maxWorks < 2000) {
                  setMaxWorks(2000)
                  setSizeRaised(true)
                }
              }}
              className="field"
            >
              {DEPTH_OPTIONS.map((option) => (
                <option key={option.value} value={option.value}>
                  {option.label}
                </option>
              ))}
            </select>
          </div>

          <div className="flex items-center gap-2">
            <span
              className="text-[11px] font-semibold uppercase tracking-[0.05em] text-muted"
              title="Overall works cap for the run. OpenAlex is pushed to twice this at Exhaustive and Maximum; the other sources stop at the depth's per-source cap."
            >
              Max works
            </span>
            <select
              value={maxWorks}
              aria-label="Maximum works"
              title="Overall works cap for the run. OpenAlex is pushed to twice this at Exhaustive and Maximum; the other sources stop at the depth's per-source cap."
              onChange={(event) => {
                setMaxWorks(Number(event.target.value))
                setSizeRaised(false)
              }}
              className="field"
            >
              {[50, 100, 200, 400, 600, 1000, 2000, 4000, 8000].map((value) => (
                <option key={value} value={value}>
                  {value}
                </option>
              ))}
            </select>
          </div>

          <button
            type="button"
            onClick={() => setOpen((value) => !value)}
            className="ml-auto inline-flex items-center gap-1 text-[12px] text-muted transition hover:text-ink"
          >
            Advanced
            <ChevronDown className={`size-3.5 transition-transform ${open ? 'rotate-180' : ''}`} />
          </button>
        </div>

        {/* What this run will actually reach, before it starts. A Maximum run is very
            different from a Quick one, and the old hint only showed on wide screens. */}
        <p className="mt-2 flex flex-wrap items-center gap-x-2 gap-y-1 text-[11.5px] text-faint" aria-live="polite">
          <span className="text-muted">{depthHint}</span>
          <span aria-hidden="true">·</span>
          <span>
            up to ~{num(estimatedWorks)} works from {sources.length}{' '}
            {sources.length === 1 ? 'source' : 'sources'}
          </span>
          {sizeRaised ? (
            <span className="text-muted">· Maximum raised the cap to {num(maxWorks)}</span>
          ) : null}
          {depth >= 4 ? (
            <span className="text-warn">· the largest pool, and the slowest run (many minutes)</span>
          ) : null}
          {emailOnly ? (
            <span title="Turn Email mandatory off under Types to keep researchers with no published address.">
              · email mandatory hides people with no published address
            </span>
          ) : null}
        </p>

        <div className="mt-3 flex flex-wrap items-center gap-x-3 gap-y-2 border-t border-line pt-3 text-[13px]">
          <span className="text-[11px] font-semibold uppercase tracking-[0.05em] text-muted">
            Types
          </span>
          {WORK_TYPES.map((type) => {
            const active = workTypes.includes(type.id)
            return (
              <button
                key={type.id}
                type="button"
                title={type.hint}
                aria-pressed={active}
                onClick={() => toggleType(type.id)}
                className={`rounded-sm border px-2 py-0.5 text-[12px] transition ${
                  active
                    ? 'border-accent bg-accent/10 text-accent'
                    : 'border-line bg-paper text-muted hover:border-line-strong hover:text-ink'
                }`}
              >
                {type.label}
              </button>
            )
          })}
          <span className="text-[11px] text-faint">
            {workTypes.length ? '' : 'Nothing selected means every type.'}
          </span>

          <button
            type="button"
            aria-pressed={emailOnly}
            title="Email is mandatory: keep only researchers with a published email address. Addresses still come only from published metadata — nothing is guessed."
            onClick={() => setEmailOnly((value) => !value)}
            className={`ml-auto inline-flex items-center gap-1.5 rounded-sm border px-2.5 py-0.5 text-[12px] transition ${
              emailOnly
                ? 'border-accent bg-accent-soft text-accent'
                : 'border-line bg-paper text-muted hover:border-line-strong hover:text-ink'
            }`}
          >
            <Mail className="size-3.5" aria-hidden="true" />
            Email mandatory
            <span className="text-[11px] opacity-70">{emailOnly ? 'on' : 'off'}</span>
          </button>
        </div>

        {open ? (
          <div className="mt-3 flex flex-wrap items-center gap-x-6 gap-y-2 border-t border-line pt-3 text-[13px]">
            <div className="flex items-center gap-2">
              <span className="text-[11px] font-semibold uppercase tracking-[0.05em] text-muted">
                Min papers / author
              </span>
              <select
                value={minPapers}
                aria-label="Minimum papers per author"
                onChange={(event) => setMinPapers(Number(event.target.value))}
                className="field"
              >
                {[1, 2, 3].map((value) => (
                  <option key={value} value={value}>
                    {value}
                  </option>
                ))}
              </select>
            </div>
            <label
              className="inline-flex cursor-pointer select-none items-center gap-2 text-ink"
              title="Look up ISSN, APC and Diamond status in OpenAlex and DOAJ, and verify one homepage per venue. Adds a few seconds on a cold cache."
            >
              <input
                type="checkbox"
                checked={venueEnrich}
                onChange={(event) => setVenueEnrich(event.target.checked)}
                className="size-3.5 accent-accent"
              />
              Venue enrichment
              <span className="text-[11px] text-faint">APC + verified links</span>
            </label>
            <label
              className="inline-flex cursor-pointer select-none items-center gap-2 text-ink"
              title="Drop researchers with no published email. Addresses still come only from published metadata — nothing is guessed."
            >
              <input
                type="checkbox"
                checked={emailOnly}
                onChange={(event) => setEmailOnly(event.target.checked)}
                className="size-3.5 accent-accent"
              />
              Only published emails
              <span className="text-[11px] text-faint">outreach-ready list</span>
            </label>
          </div>
        ) : null}
      </form>

      {error ? (
        <p className="mt-3 rounded-sm border border-bad-line bg-bad-soft px-3 py-2 text-[13px] text-bad">
          {error}
        </p>
      ) : null}
    </section>
  )
}
