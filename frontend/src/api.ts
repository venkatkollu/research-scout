import type {
  AccountState,
  Campaign,
  CampaignConfig,
  CampaignEvent,
  CampaignMessage,
  CampaignStats,
  ConnectorsResponse,
  Contact,
  CountryOption,
  Coverage,
  DashboardStats,
  EmailTemplates,
  Job,
  JobRequest,
  MailStatus,
  MessageKind,
  Paper,
  ProviderResponse,
  Researcher,
  ResearcherProfile,
  Suppression,
  TaskState,
  Venue,
} from './types'

export const API = (import.meta.env.VITE_API_BASE as string | undefined) ?? 'http://127.0.0.1:8000'

async function get<T>(path: string): Promise<T> {
  const response = await fetch(`${API}${path}`)
  if (!response.ok) {
    const detail = await response.text().catch(() => '')
    throw new Error(detail || `Request failed (${response.status})`)
  }
  return response.json() as Promise<T>
}

export interface CreateJobResponse {
  id: string
  status?: string
  cached?: boolean
  stale?: boolean
  finished_at?: number
  refresh_id?: string | null
}

export async function createJob(payload: JobRequest): Promise<CreateJobResponse> {
  const response = await fetch(`${API}/api/jobs`, {
    method: 'POST',
    headers: { 'content-type': 'application/json' },
    body: JSON.stringify(payload),
  })
  if (!response.ok) {
    let message = `Could not start the run (${response.status})`
    try {
      const body = await response.json()
      if (typeof body.detail === 'string') message = body.detail
      else if (Array.isArray(body.detail)) message = body.detail[0]?.msg ?? message
    } catch {
      /* keep the default message */
    }
    throw new Error(message)
  }
  return response.json() as Promise<CreateJobResponse>
}

export const fetchJob = (id: string) => get<Job>(`/api/jobs/${id}`)
export const fetchHistory = () => get<{ jobs: Job[] }>('/api/jobs?limit=6')
export const fetchProviders = (live = false) => get<ProviderResponse>(`/api/providers${live ? '?live=1' : ''}`)
export const fetchCountries = () => get<{ countries: CountryOption[] }>('/api/countries')

export async function deleteJob(id: string): Promise<void> {
  await fetch(`${API}/api/jobs/${id}`, { method: 'DELETE' })
}

export interface ResultsResponse {
  rows: Researcher[] | Paper[]
  total: number
  ready: boolean
  status?: string
  coverage?: Coverage | null
}

export const fetchResults = (id: string, view: 'researchers' | 'papers') =>
  get<ResultsResponse>(`/api/jobs/${id}/results?view=${view}`)

export const fetchResearcherProfile = (jobId: string, researcherId: string) =>
  get<ResearcherProfile>(
    `/api/jobs/${encodeURIComponent(jobId)}/researchers/${encodeURIComponent(researcherId)}/profile`,
  )

export const fetchCoverage = (id: string) => get<Coverage>(`/api/jobs/${id}/coverage`)

export interface VenuesResponse {
  rows: Venue[]
  total: number
  ready: boolean
  schema_version?: number
}

export const fetchVenues = (id: string) => get<VenuesResponse>(`/api/jobs/${id}/venues`)

export type ExportKind = 'researchers' | 'papers' | 'venues' | 'leads'

export const exportUrl = (id: string, view: ExportKind) =>
  `${API}/api/jobs/${id}/export?view=${view}`

export interface EmailFinderStatus {
  running: boolean
  started?: number
  before?: number | null
  after?: number | null
  gained?: number
  exit?: number | null
  log?: string[]
}

/** Start (or join) the free email-source sweep over a finished run. */
export async function startEmailFinder(
  id: string,
  options: { limit?: number; deep?: boolean; all?: boolean } = {},
): Promise<EmailFinderStatus> {
  const params = new URLSearchParams()
  if (options.limit) params.set('limit', String(options.limit))
  if (options.deep) params.set('deep', '1')
  if (options.all) params.set('all', '1')
  const suffix = params.toString() ? `?${params.toString()}` : ''
  const response = await fetch(`${API}/api/jobs/${id}/find-emails${suffix}`, { method: 'POST' })
  if (!response.ok) {
    const detail = await response.text().catch(() => '')
    throw new Error(detail || `Could not start the email finder (${response.status})`)
  }
  return response.json() as Promise<EmailFinderStatus>
}

export const fetchEmailFinder = (id: string) => get<EmailFinderStatus>(`/api/jobs/${id}/find-emails`)

// ---------------------------------------------------------------- outreach

async function send<T>(method: string, path: string, body?: unknown): Promise<T> {
  const response = await fetch(`${API}${path}`, {
    method,
    headers: body === undefined ? undefined : { 'content-type': 'application/json' },
    body: body === undefined ? undefined : JSON.stringify(body),
  })
  if (!response.ok) {
    let message = `Request failed (${response.status})`
    try {
      const payload = await response.json()
      if (typeof payload.detail === 'string') message = payload.detail
      else if (Array.isArray(payload.detail)) message = payload.detail[0]?.msg ?? message
    } catch {
      /* keep the default message */
    }
    throw new Error(message)
  }
  return response.json() as Promise<T>
}

export const fetchSettings = () => get<MailStatus>('/api/settings')
export const saveSettings = (payload: Record<string, unknown>) =>
  send<MailStatus>('PUT', '/api/settings', payload)
export const testSmtp = (sendTo = '') =>
  send<{ ok: boolean; host: string; sent_to: string; ms: number }>(
    'POST',
    `/api/settings/smtp/test${sendTo ? `?send_to=${encodeURIComponent(sendTo)}` : ''}`,
  )
export const testImap = () =>
  send<{ ok: boolean; host: string; folder: string; status: string }>('POST', '/api/settings/imap/test')
export const fetchMailStatus = () => get<MailStatus>('/api/mail/status')

export interface WriterRow {
  id: string
  label: string
  base_url: string
  model: string
  docs: string
  env: string
  configured: boolean
  key_hint: string
  source: 'stored' | 'env' | ''
  active: boolean
}

export interface WritersResponse {
  writers: WriterRow[]
  active: { label: string; model: string; base_url: string } | null
}

export const fetchWriters = () => get<WritersResponse>('/api/writers')
export const saveWriter = (payload: {
  id: string
  api_key?: string
  base_url?: string
  model?: string
  label?: string
}) => send<WritersResponse>('PUT', '/api/writers', payload)
export const deleteWriter = (id: string) => send<WritersResponse>('DELETE', `/api/writers/${id}`)
export const testWriter = () =>
  send<{ ok: boolean; label: string; model: string; ms: number }>('POST', '/api/writers/test')

export const fetchTemplates = () => get<EmailTemplates>('/api/templates')
export const saveTemplates = (payload: EmailTemplates) =>
  send<EmailTemplates>('PUT', '/api/templates', payload)
export const improveTemplates = (payload: EmailTemplates & { instruction: string }) =>
  send<EmailTemplates & { warnings?: string }>('POST', '/api/templates/improve', payload)

export const fetchDashboard = () => get<DashboardStats>('/api/dashboard')

export const fetchCampaigns = () => get<{ campaigns: Campaign[] }>('/api/campaigns')
export const fetchCampaign = (id: string) => get<Campaign>(`/api/campaigns/${id}`)
export const createCampaign = (payload: {
  job_id: string
  name: string
  countries?: string[]
  min_citations?: number
  limit?: number
  config?: Partial<CampaignConfig>
}) => send<Campaign>('POST', '/api/campaigns', payload)
export const patchCampaign = (id: string, payload: Record<string, unknown>) =>
  send<Campaign>('PATCH', `/api/campaigns/${id}`, payload)
export const deleteCampaign = (id: string) => send<{ deleted: boolean }>('DELETE', `/api/campaigns/${id}`)

export interface ContactsResponse {
  rows: Contact[]
  total: number
  stats: CampaignStats
}

export const fetchContacts = (
  id: string,
  params: { status?: string[]; q?: string; sort?: string; order?: string; limit?: number; offset?: number } = {},
) => {
  const query = new URLSearchParams()
  for (const status of params.status ?? []) query.append('status', status)
  if (params.q) query.set('q', params.q)
  if (params.sort) query.set('sort', params.sort)
  if (params.order) query.set('order', params.order)
  query.set('limit', String(params.limit ?? 500))
  query.set('offset', String(params.offset ?? 0))
  return get<ContactsResponse>(`/api/campaigns/${id}/contacts?${query.toString()}`)
}

export const setContactStatus = (campaignId: string, contactId: string, status: string, note = '') =>
  send<Contact>('PATCH', `/api/campaigns/${campaignId}/contacts/${contactId}`, { status, note })

export const startDraft = (id: string, payload: { kind?: MessageKind; contact_ids?: string[]; limit?: number } = {}) =>
  send<TaskState>('POST', `/api/campaigns/${id}/draft`, payload)
export const draftStatus = (id: string) => get<TaskState>(`/api/campaigns/${id}/draft-status`)
export const approveMessages = (id: string, message_ids?: string[]) =>
  send<{ approved: number }>('POST', `/api/campaigns/${id}/approve`, { message_ids })
export const startSend = (id: string, limit = 0) =>
  send<TaskState>('POST', `/api/campaigns/${id}/send`, { limit })
export const sendStatus = (id: string) => get<TaskState>(`/api/campaigns/${id}/send-status`)
export const startFollowups = (id: string) =>
  send<TaskState>('POST', `/api/campaigns/${id}/followups`, {})
export const handoffReplies = (id: string, email = '') =>
  send<{ handed_off: number; failed: number; errors?: string[] }>(
    'POST',
    `/api/campaigns/${id}/handoff`,
    { email },
  )
export const pollReplies = (id: string) =>
  send<TaskState>('POST', `/api/campaigns/${id}/poll`)
export const fetchActivity = (id: string, limit = 200) =>
  get<{ events: CampaignEvent[] }>(`/api/campaigns/${id}/activity?limit=${limit}`)
export const fetchMessages = (id: string, contactId?: string) =>
  get<{ messages: CampaignMessage[] }>(
    `/api/campaigns/${id}/messages?${contactId ? `contact_id=${contactId}&` : ''}limit=500`,
  )
/** Hand-edit a draft; the backend refuses once the message has been sent. */
export const updateMessage = (id: string, messageId: string, payload: { subject?: string; body?: string }) =>
  send<CampaignMessage>('PATCH', `/api/campaigns/${id}/messages/${messageId}`, payload)
export const campaignExportUrl = (id: string) => `${API}/api/campaigns/${id}/export`

/** Add leads to a campaign from pasted CSV/rows (name, email, institution, country, topic). */
export const importContacts = (id: string, text: string) =>
  send<{ added: number; skipped: number; suppressed: number; stats: CampaignStats }>(
    'POST',
    `/api/campaigns/${id}/contacts`,
    { text },
  )

/** Suggested subject + body answering a contact's reply. Never sends. */
export const draftReply = (campaignId: string, contactId: string) =>
  send<{ subject: string; body: string; via: string; error?: string | null }>(
    'POST',
    `/api/campaigns/${campaignId}/contacts/${contactId}/reply-draft`,
    {},
  )

/** Send the edited reply in the same mail thread. */
export const sendReply = (
  campaignId: string,
  contactId: string,
  payload: { subject: string; body: string },
) =>
  send<{ ok: boolean; message: CampaignMessage }>(
    'POST',
    `/api/campaigns/${campaignId}/contacts/${contactId}/reply`,
    payload,
  )

// ---------------------------------------------------------------- suppressions

export const fetchSuppressions = () =>
  get<{ suppressions: Suppression[] }>('/api/suppressions')
export const addSuppression = (payload: { email: string; name?: string; reason?: string }) =>
  send<{ suppressions: Suppression[] }>('POST', '/api/suppressions', payload)
export const removeSuppression = (email: string) =>
  send<{ removed: boolean; suppressions: Suppression[] }>(
    'DELETE',
    `/api/suppressions?email=${encodeURIComponent(email)}`,
  )

// ---------------------------------------------------------------- account

export const fetchAccount = () => get<AccountState>('/api/account')
export const skipLogin = () => send<AccountState>('POST', '/api/account/skip')
export const logoutAccount = () => send<AccountState>('POST', '/api/account/logout')

// ---------------------------------------------------------------- backup

export interface BackupDownload {
  blob: Blob
  filename: string
  encrypted: boolean
}

/** One file with database, settings, secrets, exports and .env. */
export async function downloadBackup(passphrase: string): Promise<BackupDownload> {
  const response = await fetch(`${API}/api/backup`, {
    method: 'POST',
    headers: { 'content-type': 'application/json' },
    body: JSON.stringify({ passphrase }),
  })
  if (!response.ok) {
    let message = `Backup failed (${response.status})`
    try {
      const payload = await response.json()
      if (typeof payload.detail === 'string') message = payload.detail
    } catch {
      /* keep the default message */
    }
    throw new Error(message)
  }
  const disposition = response.headers.get('content-disposition') || ''
  const match = disposition.match(/filename="([^"]+)"/)
  return {
    blob: await response.blob(),
    filename: match?.[1] ?? 'research-scout-backup.rsbackup',
    encrypted: response.headers.get('x-backup-encrypted') === '1',
  }
}

export interface BackupRestoreResult {
  ok: boolean
  restored: {
    manifest: Record<string, unknown>
    database: boolean
    local_settings: boolean
    env: boolean
    exports: number
    counts: Record<string, number>
  }
}

export const restoreBackup = (data: string, passphrase: string) =>
  send<BackupRestoreResult>('POST', '/api/backup/restore', { data, passphrase })

// ---------------------------------------------------------------- connectors

export const fetchConnectors = () => get<ConnectorsResponse>('/api/connectors')
export const saveConnector = (id: string, config: Record<string, unknown>) =>
  send<ConnectorsResponse>('PUT', `/api/connectors/${id}`, { config })
export const disconnectConnector = (id: string) =>
  send<ConnectorsResponse>('DELETE', `/api/connectors/${id}`)
export const resetConnector = (id: string) =>
  send<ConnectorsResponse>('POST', `/api/connectors/${id}/reset`)
/** Revoke and delete tokens from the popup OAuth flow (Gmail, Drive, Notion). */
export const disconnectOAuth = (provider: string) =>
  send<ConnectorsResponse & { ok: boolean; provider: string; revoked: boolean }>(
    'POST',
    `/api/auth/${provider}/disconnect`,
  )
export const connectConnector = (id: string, redirectUri = '') =>
  send<{ url: string; state: string; redirect_uri: string }>(
    'POST',
    `/api/connectors/${id}/connect`,
    redirectUri ? { redirect_uri: redirectUri } : {},
  )
export const completeConnector = (id: string, code: string, redirectUri = '', state = '') =>
  send<{ connector: unknown; connectors: ConnectorsResponse['connectors']; transport: ConnectorsResponse['transport'] }>(
    'POST',
    `/api/connectors/${id}/complete`,
    { code, redirect_uri: redirectUri, state },
  )
export const testConnector = (id: string) =>
  send<{ ok: boolean; label: string; note: string; ms: number }>(
    'POST',
    `/api/connectors/${id}/test`,
  )
export const pushJobToSheets = (
  jobId: string,
  payload: { view: string; spreadsheet_id?: string; sheet_name?: string; title?: string },
) =>
  send<{ ok: boolean; url: string; sheet: string; rows: number; created: boolean }>(
    'POST',
    `/api/jobs/${jobId}/connectors/sheets`,
    payload,
  )
export const pushCampaignToSheets = (id: string) =>
  send<{ ok: boolean; url: string; sheet: string; rows: number; created: boolean }>(
    'POST',
    `/api/campaigns/${id}/connectors/sheets`,
    {},
  )
export const campaignToCalendar = (id: string) =>
  send<{ ok: boolean; created: number; calendar_id: string; items: unknown[] }>(
    'POST',
    `/api/campaigns/${id}/connectors/calendar`,
  )
export const notifyCampaign = (id: string, connector = 'slack') =>
  send<{ ok: boolean; connector: string }>(
    'POST',
    `/api/campaigns/${id}/connectors/notify`,
    { connector },
  )
export const markMessageReview = (campaignId: string, messageId: string, needs_review: boolean, note = '') =>
  send<CampaignMessage>(
    'POST',
    `/api/campaigns/${campaignId}/messages/${messageId}/review`,
    { needs_review, note },
  )

// ---------------------------------------------------------------- autonomy
export type AutonomyPolicy = {
  kill_switch: boolean
  dry_run: boolean
  daily_cap: number
  per_domain_cap: number
  warmup_enabled: boolean
  warmup_schedule?: number[]
  cooldown_days: number
  bounce_rate_threshold: number
  min_sends_for_bounce_rate?: number
  consecutive_bounce_limit?: number
  manual_review_countries?: string[]
  blocked_countries?: string[]
  paused_campaigns: { campaign_id: string; name: string; reason: string }[]
}

export type GoalConfig = {
  topic: string
  journal_name: string
  countries: string[]
  target_invitations: number
  daily_cap: number
  stop_date: string
  relevance_threshold: number
  contact_limit: number
  search: Record<string, unknown>
  sender: Record<string, unknown>
  draft_batch: number
}

export type Goal = {
  id: string
  tenant_id: string
  name: string
  config: GoalConfig
  stage: string
  state: string
  autonomy_level: string
  job_id: string | null
  campaign_id: string | null
  last_error: string | null
  created_at: number
  updated_at: number
  finished_at: number | null
}

export type GoalEvent = {
  seq: number
  goal_id: string
  ts: number
  stage: string
  message: string
  data?: unknown
}

export type ScheduledJob = {
  id: string
  kind: string
  schedule_seconds: number
  next_run_at: number
  last_run_at: number | null
  last_result: unknown
  payload: Record<string, unknown>
  enabled: number | boolean
  created_at: number
}

export type SetupStatus = {
  sender_email: string
  sender_identity_set: boolean
  journal_set: boolean
  smtp_configured: boolean
  imap_configured: boolean
  writer_configured: boolean
  openalex_key: boolean
  email_auth: {
    domain: string
    spf: string | null
    dmarc: string | null
    dkim: { selector: string; found: boolean }
    spf_ok?: boolean
    dmarc_ok?: boolean
    dkim_ok?: boolean
    note?: string
  } | null
  dry_run: boolean
  kill_switch: boolean
  note: string
}

export type ApiBudget = {
  source: string
  limit_per_day: number
  used_today: number
  remaining: number | null
  day: string
  blocked_until: number
  updated_at: number
}

export type RetentionResult = {
  dry_run: boolean
  days: number
  cutoff: number
  jobs: string[]
  exports: string[]
  audit_rows: number
}

export type AuditEntry = {
  seq: number
  ts: number
  actor: string
  action: string
  entity: string
  entity_id: string
  decision: string
  reason: string
  inputs: unknown
}

export function fetchAutonomySettings() {
  return get<AutonomyPolicy>('/api/autonomy/settings')
}
export function saveAutonomySettings(payload: Partial<AutonomyPolicy>) {
  return send<AutonomyPolicy>('PUT', '/api/autonomy/settings', payload)
}
export function setKillSwitch(on: boolean) {
  return send<{ kill_switch: boolean }>('POST', '/api/autonomy/kill-switch', { on })
}
export function fetchAutonomyHealth() {
  return get<Record<string, unknown>>('/api/autonomy/health')
}
export function fetchAudit(limit = 60) {
  return get<{ entries: AuditEntry[] }>(`/api/autonomy/audit?limit=${limit}`)
}
export function recoverOutbox() {
  return send<{ checked: number; found: number; needs_review: number }>(
    'POST',
    '/api/outbox/recover',
    {},
  )
}

// goals
export const fetchGoals = () => get<{ goals: Goal[] }>('/api/goals')
export const fetchGoal = (id: string) =>
  get<Goal & { events: GoalEvent[] }>(`/api/goals/${id}`)
export const createGoal = (payload: {
  name: string
  topic: string
  journal_name?: string
  countries?: string[]
  target_invitations?: number
  daily_cap?: number
  stop_date?: string
  relevance_threshold?: number
  autonomy_level?: string
  contact_limit?: number
}) => send<Goal>('POST', '/api/goals', payload)
export const patchGoal = (id: string, payload: Record<string, unknown>) =>
  send<Goal>('PATCH', `/api/goals/${id}`, payload)
export const deleteGoal = (id: string) => send<{ deleted: boolean }>('DELETE', `/api/goals/${id}`)
export const advanceGoal = (id: string, steps = 1) =>
  send<{ goal: Goal; action: string; message: string }>(
    'POST',
    `/api/goals/${id}/advance?steps=${steps}`,
    {},
  )
export const pauseGoal = (id: string) => send<Goal>('POST', `/api/goals/${id}/pause`, {})
export const resumeGoal = (id: string) => send<Goal>('POST', `/api/goals/${id}/resume`, {})

// scheduler
export const fetchScheduler = () => get<{ jobs: ScheduledJob[] }>('/api/scheduler')
export const createSavedSearch = (payload: {
  name: string
  topic: string
  search?: Record<string, unknown>
  schedule_seconds?: number
  new_only?: boolean
}) => send<ScheduledJob>('POST', '/api/scheduler/saved-searches', payload)
export const patchScheduledJob = (
  id: string,
  payload: { enabled?: boolean; schedule_seconds?: number; payload?: Record<string, unknown> },
) => send<ScheduledJob>('PATCH', `/api/scheduler/${id}`, payload)
export const deleteScheduledJob = (id: string) =>
  send<{ deleted: boolean }>('DELETE', `/api/scheduler/${id}`)
export const tickScheduler = () =>
  send<{ ran: unknown[] }>('POST', '/api/scheduler/tick', {})

// setup, budgets, retention
export const fetchSetupStatus = () => get<SetupStatus>('/api/setup/status')
export const fetchBudgets = () => get<{ budgets: ApiBudget[] }>('/api/autonomy/budgets')
export const setBudget = (source: string, limitPerDay: number) =>
  send<ApiBudget>('PUT', '/api/autonomy/budgets', { source, limit_per_day: limitPerDay })
export const applyRetention = (days: number, dryRun = true) =>
  send<RetentionResult>('POST', '/api/maintenance/retention', { days, dry_run: dryRun })
