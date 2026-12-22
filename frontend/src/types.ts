export interface VenueRef {
  venue_id: string
  display_name: string
  venue_type: string
  is_diamond: boolean | null
  apc_usd: number | null
  homepage_url: string
  oa_status: string
  url_source?: string
  url_status?: string
  ambiguous?: boolean
  candidates?: unknown[]
  match_confidence: number
  provenance?: Record<string, unknown>
}

export interface Venue {
  venue_id: string
  display_name: string
  aliases: string
  venue_type: string
  issn_l: string
  issns: string
  eissn: string
  publisher: string
  society: string
  publisher_country: string
  oa_status: string
  is_diamond: boolean | null
  apc_usd: number | null
  apc_currency: string
  apc_note: string
  license: string
  homepage_url: string
  submission_url: string
  doaj_url: string
  url_source: string
  url_status: string
  url_verified_at: string
  openalex_source_id: string
  wikidata_qid: string
  doaj_id: string
  works_count: number
  cited_by_count: number
  h_index: number
  two_yr_mean_citedness: number
  papers_in_run: number
  researchers_in_run: number
  topics: string
  ambiguous: boolean
  candidates: string
  provenance: string
}

export interface PaperPosition {
  title: string
  year: number | string
  doi: string
  venue: string
  venue_type: string
  citations: number
  /** 1-based slot on this paper's byline: 1 = first author. */
  position: number
  total_authors: number
  corresponding: boolean
}

export interface ResearcherAffiliation {
  name: string
  ror: string
  openalex_id: string
  country_code: string
  works_count: number
  last_year: number | string
  source: string
}

export interface ResearcherProfile {
  available: boolean
  source: string
  id?: string
  display_name?: string
  orcid?: string
  works_count?: number | null
  cited_by_count?: number | null
  h_index?: number | null
  i10_index?: number | null
  last_known_institutions?: { name: string; country_code: string; ror: string; id: string }[]
  topics?: string[]
  updated_date?: string
  profile_url?: string
}

export interface Researcher {
  researcher_id: string
  full_name: string
  name_variants: string
  orcid: string
  institution: string
  department: string
  city: string
  country: string
  country_code: string
  position: string
  email_public: string
  email_source: string
  homepage_url: string
  profile_url: string
  scholar_profile_url: string
  paper_count: number
  first_year: number | string
  last_year: number | string
  citation_count: number
  primary_topic: string
  topics: string
  papers: string
  paper_titles: string
  co_author_count: number
  country_source: string
  country_confidence: number
  identity_confidence: number
  sources: string
  last_updated: string
  primary_venue: string
  top_venues: string
  n_journal: number
  n_preprint: number
  n_diamond_venue: number
  diamond_share: number
  venues_evidence: string
  venue_detail?: VenueRef | null
  /** Papers where this researcher sat in the first byline slot. */
  first_author_papers?: number
  /** Papers where this researcher was the last (senior) author. */
  last_author_papers?: number
  /** Papers where this researcher is flagged as corresponding author. */
  corresponding_papers?: number
  /** Compact distribution, e.g. "1st×4 · 2nd×2 · middle×1 · last×1". */
  author_position_summary?: string
  /** Semicolon-separated venue ids of every venue this researcher published in (API only). */
  _venue_ids?: string
  _affiliation_raw?: string
  /** Institution/country evidence summarized from this run's papers (API only). */
  _affiliations?: ResearcherAffiliation[]
  /** Per-paper authorship for the outreach brief (API only, never a CSV column). */
  _paper_positions?: PaperPosition[]
}

export interface Paper {
  paper_id: string
  doi: string
  arxiv_id: string
  title: string
  year: number | string
  publication_date: string
  venue: string
  publisher: string
  type: string
  is_open_access: boolean | string
  citation_count: number
  primary_topic: string
  topics: string
  author_position: number
  is_corresponding: boolean
  author_name: string
  author_orcid: string
  author_email: string
  author_email_source: string
  author_institution: string
  author_country_code: string
  abstract_short: string
  url: string
  sources: string
  venue_id: string
  venue_name_raw: string
  venue_type: string
  is_diamond: boolean | null
  apc_usd: number | null
  venue_homepage_url: string
  preprint_server: string
  published_version_doi: string
  work_group_id: string
  venue_oa_status: string
  venue_match_confidence: number
  venue_provenance: string
  venue_detail?: VenueRef | null
}

export interface SourceCoverage {
  source: string
  returned: number
  requests: number
  cached: number
  ms: number
  status: 'ok' | 'error'
  error: string | null
}

export interface CountryOption {
  code: string
  name: string
}

export interface FilterStats {
  works_in: number
  works_out: number
  dropped_type: number
  dropped_country: number
  unknown_country: number
  countries: string[]
  work_types: string[]
  type_counts: Record<string, number>
  authors_in?: number
  authors_out?: number
  papers_in?: number
  papers_out?: number
  authors_no_country?: number
  email_only?: boolean
}

export interface Coverage {
  sources: SourceCoverage[]
  dedupe: { input: number; unique: number; duplicates_removed: number; by_doi: number; by_arxiv: number; by_title: number; by_fuzzy: number }
  authors: { total: number; with_country: number; pct_country: number; with_email: number; emails_found: number; email_sources: Record<string, number> }
  country_sources: Record<string, number>
  enriched_works: number
  filters?: FilterStats
  schema_version?: number
  venues?: {
    total: number
    ambiguous: number
    papers_resolved: number
    pct_papers: number
    with_url: number
    pct_with_url: number
    diamond: number
    diamond_known: number
    pct_diamond_known: number
    openalex_enriched: number
    doaj_enriched: number
    url_verified: number
    url_blocked?: number
    url_unreachable: number
    url_skipped?: number
    email_sources?: Record<string, number>
  }
  warnings: string[]
  timings_ms: { total: number }
  plan: {
    topic: string
    keywords: string[]
    sources: string[]
    year_from: number
    year_to: number
    max_works: number
    min_papers: number
    deep: boolean
    countries?: string[]
    work_types?: string[]
    depth?: number
  }
}

export interface JobStats {
  works: number
  authors: number
  papers: number
  countries_resolved: number
  country_pct: number
  sources_ok: number
  sources_total: number
  duration_ms: number
  venues?: number
  diamond_venues?: number
  venues_with_url?: number
  papers_with_venue_pct?: number
}

export interface Job {
  id: string
  topic: string
  status: 'queued' | 'running' | 'done' | 'partial' | 'failed'
  stage: string
  progress: number
  error: string | null
  created_at: number
  finished_at: number | null
  stats: JobStats | null
  params: Record<string, unknown>
}

export interface JobEvent {
  seq: number
  ts: number
  stage: string
  message: string
  data: Record<string, unknown> | null
}

export interface Provider {
  name: string
  configured: boolean
  note: string
  ok?: boolean | null
  latency_ms?: number
}

export interface ProviderResponse {
  providers: Provider[]
  llm: Record<string, boolean>
  web_search: Record<string, boolean>
}

export interface JobRequest {
  topic: string
  year_from: number
  year_to: number
  max_works: number
  min_papers: number
  sources: string[]
  deep?: boolean
  venue_enrich: boolean
  countries: string[]
  work_types: string[]
  email_only?: boolean
  depth: number
}

// ---------------------------------------------------------------- outreach

export type CampaignStatus = 'draft' | 'active' | 'paused' | 'done'

export type ContactStatus =
  | 'pending'
  | 'drafted'
  | 'approved'
  | 'sent'
  | 'replied'
  | 'bounced'
  | 'opted_out'
  | 'do_not_contact'

export type MessageStatus = 'draft' | 'approved' | 'sending' | 'sent' | 'failed' | 'skipped'

export type MessageKind = 'initial' | 'followup' | 'reply'

export interface CampaignConfig {
  sender_name: string
  sender_title: string
  sender_email: string
  reply_to: string
  journal_name: string
  journal_scope: string
  journal_url: string
  invite_kind: string
  subject_template: string
  body_template: string
  followup_subject: string
  followup_body: string
  use_llm: boolean
  followup_enabled: boolean
  followup_days: number[]
  auto_draft_followups: boolean
  auto_handoff: boolean
  handoff_email: string
  daily_cap: number
  delay_seconds: number
  max_initial: number
}

/** Saved default copy for new campaigns (`GET|PUT /api/templates`). */
export interface EmailTemplates {
  subject_template: string
  body_template: string
  followup_subject: string
  followup_body: string
}

export interface CampaignStats {
  contacts: number
  by_status: Record<ContactStatus, number>
  messages: Record<string, Record<string, number>>
  sent_contacts: number
  initial_sent: number
  followup_sent: number
  followups_total: number
  replied: number
  bounced: number
  opted_out: number
  handed_off: number
  drafts_waiting: number
  approved_waiting: number
  due_followups: number
  needs_review?: number
  response_rate: number
  last_sent_at: number | null
}

export interface TaskState {
  running: boolean
  kind?: string
  total?: number
  done?: number
  sent?: number
  failed?: number
  skipped?: number
  llm?: number
  template?: number
  started?: number
  finished?: number
  error?: string | null
  stopped_at?: string | null
  log?: string[]
  note?: string
}

export interface Campaign {
  id: string
  job_id: string
  name: string
  status: CampaignStatus
  config: CampaignConfig
  created_at: number
  updated_at: number
  stats?: CampaignStats
  job_topic?: string
  job_status?: string
  draft_state?: TaskState
  send_state?: TaskState
  imported?: { added: number; skipped: number }
}

export interface Contact {
  id: string
  campaign_id: string
  researcher_id: string
  name: string
  email: string
  institution: string
  country: string
  country_code: string
  topic: string
  orcid: string
  citation_count: number
  paper_count: number
  payload: Partial<Researcher> & Record<string, unknown>
  status: ContactStatus
  followups_sent: number
  last_sent_at: number | null
  reply_at: number | null
  reply_snippet: string | null
  reply_from: string | null
  reply_class?: string | null
  reply_confidence?: number | null
  relevance_score?: number | null
  relevance_components?: Record<string, number>
  email_checks?: Record<string, unknown>
  verified?: number | boolean | null
  bounced_at: number | null
  handed_off_at: number | null
  handed_off_to: string | null
  created_at: number
  updated_at: number
}

export interface CampaignMessage {
  id: string
  campaign_id: string
  contact_id: string
  kind: MessageKind
  step: number
  subject: string
  body: string
  generated_by: string
  status: MessageStatus
  error: string | null
  rfc_message_id: string | null
  sent_at: number | null
  needs_review?: number | boolean
  review_note?: string | null
  created_at: number
  updated_at: number
}

export interface Suppression {
  email: string
  name: string
  reason: string
  source_campaign_id: string
  created_at: number
}

export interface CampaignEvent {
  seq: number
  campaign_id: string
  contact_id: string | null
  ts: number
  kind: string
  message: string
  data: Record<string, unknown> | null
}

export interface DashboardStats {
  searches: { total: number; done: number; running: number; failed: number; runs_with_results: number }
  campaigns: { total: number; active: number; draft: number; paused: number; done: number }
  funnel: { contacts: number; drafted: number; approved: number; sent: number; replied: number }
  messages: Record<string, Record<string, number>>
  sent: number
  replied: number
  bounced: number
  opted_out: number
  do_not_contact: number
  handed_off: number
  followups_sent: number
  drafts_waiting: number
  approved_waiting: number
  response_rate: number
  last_sent_at: number | null
  recent: CampaignEvent[]
}

export interface MailEndpoint {
  host: string
  port: number
  user: string
  folder?: string
  from_addr?: string
  reply_to?: string
  starttls?: boolean
  ssl?: boolean
  password_set: boolean
  password_hint: string
  ready: boolean
  last_uid?: number
}

export interface MailStatus {
  smtp: MailEndpoint | null
  imap: MailEndpoint | null
  identity: Record<string, string>
  llm: { label: string; model: string; base_url: string } | null
  handoff_email: string
  polling?: { running: boolean; at?: number; error?: string | null; last?: Record<string, number> | null }
  transport?: MailTransport
}

export interface MailTransport {
  pref: string
  send: string
  read: string
  gmail: boolean
  outlook: boolean
  smtp: boolean
  imap: boolean
}

export interface ConnectorSecret {
  set: boolean
  hint: string
  label: string
}

export interface ConnectorRow {
  id: string
  label: string
  category: string
  kind: 'oauth' | 'webhook' | 'token'
  provider: string
  description: string
  actions: string[]
  docs: string
  connected: boolean
  account: string
  fields: Record<string, string>
  secrets: Record<string, ConnectorSecret>
  redirect_uri: string
  shared_with: string[]
  /** "popup" = /api/auth/{id}/login popup flow; "legacy" = connect API. */
  auth_flow?: 'popup' | 'legacy'
}

export interface ConnectorsResponse {
  connectors: ConnectorRow[]
  transport: MailTransport
}

export interface AccountUser {
  id: string
  email: string
  name: string
  picture: string
  provider: string
  created_at?: number | string
}

export interface AccountState {
  signed_in: boolean
  skipped: boolean
  user: AccountUser | null
}
