export const flag = (code?: string): string => {
  if (!code || code.length !== 2) return ''
  return String.fromCodePoint(...[...code.toUpperCase()].map((c) => 0x1f1e6 + c.charCodeAt(0) - 65))
}

const compact = new Intl.NumberFormat('en', { notation: 'compact', maximumFractionDigits: 1 })
const plain = new Intl.NumberFormat('en')

export const num = (value: number | string | null | undefined): string => {
  const parsed = typeof value === 'number' ? value : Number(value ?? 0)
  if (!Number.isFinite(parsed)) return '—'
  return parsed >= 10000 ? compact.format(parsed) : plain.format(parsed)
}

export type Tier = 'high' | 'medium' | 'low' | 'none'

export const confidenceTier = (value: number | null | undefined): Tier => {
  if (!value) return 'none'
  if (value >= 0.8) return 'high'
  if (value >= 0.5) return 'medium'
  return 'low'
}

export const confidenceLabel = (tier: Tier): string =>
  ({ high: 'High', medium: 'Medium', low: 'Low', none: 'Unresolved' })[tier]

export interface SourceOption {
  id: string
  label: string
  hint: string
}

/// Must match ALL_SOURCES in backend/app/agents/plan.py.
export const SOURCES: SourceOption[] = [
  { id: 'openalex', label: 'OpenAlex', hint: 'metadata + institutions' },
  { id: 'crossref', label: 'Crossref', hint: 'DOI authority' },
  { id: 'pubmed', label: 'PubMed', hint: 'MEDLINE + affiliations' },
  { id: 'europepmc', label: 'Europe PMC', hint: 'life sciences' },
  { id: 'arxiv', label: 'arXiv', hint: 'preprints' },
  { id: 'doaj', label: 'DOAJ', hint: 'open access journals' },
  { id: 'hal', label: 'HAL', hint: 'French open archive' },
  { id: 'semantic_scholar', label: 'Semantic Scholar', hint: 'needs free key' },
]

export interface WorkTypeOption {
  id: string
  label: string
  hint: string
}

/// Must match TYPE_BUCKETS in backend/app/core/workfilter.py.
export const WORK_TYPES: WorkTypeOption[] = [
  { id: 'article', label: 'Articles', hint: 'journal articles, letters, editorials' },
  { id: 'preprint', label: 'Preprints', hint: 'arXiv, bioRxiv, medRxiv, SSRN, …' },
  { id: 'conference', label: 'Conference papers', hint: 'proceedings and conference venues' },
  { id: 'review', label: 'Reviews', hint: 'reviews, systematic reviews, meta-analyses' },
  { id: 'book', label: 'Book chapters', hint: 'books, chapters, monographs' },
]

export const WORK_TYPE_LABELS: Record<string, string> = {
  ...Object.fromEntries(WORK_TYPES.map((type) => [type.id, type.label])),
  other: 'Other',
}

export interface DepthOption {
  value: number
  label: string
  hint: string
}

export const DEPTH_OPTIONS: DepthOption[] = [
  { value: 1, label: 'Quick', hint: 'up to 50 works per source, one OpenAlex page' },
  { value: 2, label: 'Standard', hint: 'up to 100 works per source, two OpenAlex pages' },
  { value: 3, label: 'Exhaustive', hint: 'up to 200 works per source, six OpenAlex pages' },
  {
    value: 4,
    label: 'Maximum',
    hint: 'every person the sources have: 600 works per source, 30 OpenAlex pages',
  },
]

export const SERVICES: SourceOption[] = [
  { id: 'doaj_journals', label: 'DOAJ journals', hint: 'APC + licence records' },
  { id: 'url_verifier', label: 'URL verifier', hint: 'venue links, 30-day cache' },
]

export const sourceLabel = (id: string): string =>
  SOURCES.find((source) => source.id === id)?.label ??
  SERVICES.find((service) => service.id === id)?.label ??
  id

export const SOURCE_LABELS: Record<string, string> = {
  openalex_institution: 'OpenAlex institution',
  paper_affiliation: 'Paper affiliation',
  orcid_employment: 'ORCID employment',
  web_page: 'Web page',
  llm_inferred: 'LLM inferred',
  unresolved: 'Unresolved',
}

export const VENUE_TYPE_LABELS: Record<string, string> = {
  journal: 'Journal',
  conference: 'Conference',
  preprint: 'Preprint',
  repository: 'Repository',
  book_series: 'Book series',
  unknown: 'Venue',
}

export const OA_STATUS_LABELS: Record<string, string> = {
  diamond: 'Diamond',
  gold: 'Gold',
  hybrid: 'Hybrid',
  bronze: 'Bronze',
  closed: 'Closed',
  unknown: 'OA unknown',
}

export const VENUE_URL_SOURCE_LABELS: Record<string, string> = {
  doaj: 'DOAJ',
  openalex: 'OpenAlex',
  crossref: 'Crossref',
  static_table: 'Known server',
  wikidata: 'Wikidata',
}

export const EMAIL_SOURCE_LABELS: Record<string, string> = {
  affiliation: 'Published in the paper affiliation',
  orcid: 'Published on the researcher ORCID record',
  pmc: 'Published in the PMC full text',
  arxiv: 'Published in the arXiv PDF',
  pdf: 'Published in the paper PDF (open access)',
  web: 'Published on the open web',
}

/// Compact labels for table badges; the long form stays in tooltips.
export const EMAIL_SOURCE_SHORT: Record<string, string> = {
  affiliation: 'Paper',
  orcid: 'ORCID',
  pmc: 'PMC',
  arxiv: 'arXiv',
  pdf: 'PDF',
  web: 'Web',
}

export const STAGE_LABELS: Record<string, string> = {
  queued: 'Queued',
  planning: 'Planning query',
  harvesting: 'Harvesting sources',
  deduping: 'Deduplicating',
  enriching: 'Enriching identities',
  filtering: 'Applying filters',
  'venues:resolve': 'Resolving venues',
  'venues:enrich': 'Enriching venue metadata',
  'venues:verify': 'Verifying venue links',
  resolving_authors: 'Resolving authors',
  exporting: 'Building exports',
  done: 'Done',
  failed: 'Failed',
}

export const STAGE_ORDER = [
  'planning',
  'harvesting',
  'deduping',
  'enriching',
  'filtering',
  'venues:resolve',
  'venues:enrich',
  'venues:verify',
  'resolving_authors',
  'exporting',
]

export const timeAgo = (timestamp: number): string => {
  const seconds = Math.max(1, Math.floor(Date.now() / 1000 - timestamp))
  if (seconds < 60) return `${seconds}s ago`
  if (seconds < 3600) return `${Math.floor(seconds / 60)}m ago`
  if (seconds < 86400) return `${Math.floor(seconds / 3600)}h ago`
  return `${Math.floor(seconds / 86400)}d ago`
}

export const duration = (ms: number): string =>
  ms < 1000 ? `${ms}ms` : `${(ms / 1000).toFixed(1)}s`

export const splitList = (value: string, separator: string): string[] =>
  value ? value.split(separator).map((part) => part.trim()).filter(Boolean) : []

/// 1 -> "1st", 2 -> "2nd", 3 -> "3rd", 11 -> "11th" — byline slots in prose.
export const ordinal = (value: number | string | null | undefined): string => {
  const n = Number(value)
  if (!Number.isFinite(n) || n < 1) return ''
  const mod100 = n % 100
  if (mod100 >= 11 && mod100 <= 13) return `${n}th`
  const suffix = n % 10 === 1 ? 'st' : n % 10 === 2 ? 'nd' : n % 10 === 3 ? 'rd' : 'th'
  return `${n}${suffix}`
}

/// "1st author", "3rd author" — a person's slot on one paper.
export const authorSlot = (position: number | null | undefined, total?: number): string => {
  const label = ordinal(position)
  if (!label) return ''
  if (total && Number(total) > 1 && Number(position) === Number(total)) return `${label} / last author`
  return `${label} author`
}

/// Loose key for matching an author name against a researcher row:
/// case, accents, punctuation and extra spaces are ignored.
export const nameKey = (value: string): string =>
  (value || '')
    .normalize('NFKD')
    .replace(/\p{M}/gu, '')
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, ' ')
    .trim()

// ---------------------------------------------------------------- outreach

/// Must match CONTACT_STATUSES in backend/app/campaigns.py.
export const CONTACT_STATUS_LABELS: Record<string, string> = {
  pending: 'Not drafted',
  drafted: 'Draft ready',
  approved: 'Approved',
  sent: 'Awaiting reply',
  replied: 'Replied',
  bounced: 'Bounced',
  opted_out: 'Opted out',
  do_not_contact: 'Do not contact',
}

/// Complete class strings — Tailwind scans source text, so never build them up.
export const CONTACT_STATUS_STYLES: Record<string, string> = {
  pending: 'border-line-strong bg-paper text-muted',
  drafted: 'border-info-line bg-accent-soft text-accent',
  approved: 'border-info-line bg-accent-soft text-accent',
  sent: 'border-warn-line bg-warn-soft text-warn',
  replied: 'border-good-line bg-good-soft text-good',
  bounced: 'border-bad-line bg-bad-soft text-bad',
  opted_out: 'border-bad-line bg-bad-soft text-bad',
  do_not_contact: 'border-line-strong bg-wash text-muted',
}

export const CAMPAIGN_STATUS_LABELS: Record<string, string> = {
  draft: 'Draft',
  active: 'Active',
  paused: 'Paused',
  done: 'Finished',
}

export const MESSAGE_STATUS_LABELS: Record<string, string> = {
  draft: 'Needs review',
  approved: 'Approved',
  sending: 'Sending',
  sent: 'Sent',
  failed: 'Failed',
  skipped: 'Skipped',
}

export const EVENT_LABELS: Record<string, string> = {
  created: 'Created',
  drafted: 'Drafted',
  approved: 'Approved',
  sent: 'Sent',
  send_failed: 'Send failed',
  replied: 'Replied',
  bounced: 'Bounced',
  auto_reply: 'Auto-reply',
  handed_off: 'Handed over',
  status: 'Status changed',
  updated: 'Settings changed',
  contacts_added: 'Contacts added',
  reply_sent: 'Reply sent',
  opted_out: 'Unsubscribed',
}

export const EVENT_DOTS: Record<string, string> = {
  created: 'bg-line-strong',
  drafted: 'bg-accent',
  approved: 'bg-accent',
  sent: 'bg-warn',
  send_failed: 'bg-bad',
  replied: 'bg-good',
  bounced: 'bg-bad',
  auto_reply: 'bg-line-strong',
  handed_off: 'bg-good',
  status: 'bg-line-strong',
  updated: 'bg-line-strong',
  contacts_added: 'bg-accent',
  reply_sent: 'bg-accent',
  opted_out: 'bg-bad',
}

export const pct = (part: number, whole: number): string =>
  whole > 0 ? `${Math.round((100 * part) / whole)}%` : '0%'

export const dateTime = (timestamp: number | null | undefined): string => {
  if (!timestamp) return '—'
  return new Date(timestamp * 1000).toLocaleString(undefined, {
    day: '2-digit',
    month: 'short',
    year: 'numeric',
    hour: '2-digit',
    minute: '2-digit',
  })
}
