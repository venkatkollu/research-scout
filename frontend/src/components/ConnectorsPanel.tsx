import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import {
  CalendarDays,
  CheckCircle2,
  ExternalLink,
  FileSpreadsheet,
  FileText,
  HardDrive,
  Mail,
  MessageSquare,
  MoreHorizontal,
  RefreshCw,
  Save,
  Trash2,
  Webhook,
} from 'lucide-react'
import {
  API,
  connectConnector,
  disconnectConnector,
  disconnectOAuth,
  fetchAccount,
  fetchConnectors,
  saveConnector,
  saveSettings,
  testConnector,
} from '../api'
import type { AccountState, ConnectorRow, ConnectorsResponse } from '../types'
import { Button } from './ui'

const INPUT = 'field w-full py-1.5 text-[12.5px]'

/** Providers that use the OAuth popup flow: /api/auth/{provider}/login. */
const POPUP_FLOW = new Set(['gmail', 'google_drive', 'notion'])
const PROVIDER_LABELS: Record<string, string> = {
  gmail: 'Gmail',
  google_drive: 'Google Drive',
  notion: 'Notion',
  google_login: 'Google',
}

const TRANSPORT_LABELS: Record<string, string> = {
  auto: 'Automatic — use a connected mail account',
  gmail: 'Gmail',
  outlook: 'Microsoft 365 (Outlook)',
}

const FIELD_LABELS: Record<string, string> = {
  client_id: 'OAuth client ID',
  client_secret: 'OAuth client secret',
  spreadsheet_id: 'Spreadsheet ID (blank = create one)',
  sheet_name: 'Tab name (optional)',
  calendar_id: 'Calendar ID (blank = primary)',
  webhook_url: 'Incoming webhook URL',
  url: 'Webhook URL',
  token: 'Bearer token (optional)',
}

function ownerLabel(row: ConnectorRow): string {
  if (row.provider === 'google') return 'Google'
  if (row.provider === 'microsoft') return 'Microsoft'
  if (row.provider === 'notion') return 'Notion'
  if (row.provider === 'slack') return 'Slack'
  return 'Research Scout'
}

function logoFor(row: ConnectorRow): { tile: string; icon: React.ReactNode } {
  switch (row.id) {
    case 'gmail':
      return { tile: 'bg-[#EA4335] text-white', icon: <Mail className="size-[18px]" /> }
    case 'google_drive':
      return { tile: 'bg-[#FBBC04] text-white', icon: <HardDrive className="size-[18px]" /> }
    case 'notion':
      return { tile: 'bg-[#111111] text-white', icon: <FileText className="size-[18px]" /> }
    case 'google_sheets':
      return { tile: 'bg-[#0F9D58] text-white', icon: <FileSpreadsheet className="size-[18px]" /> }
    case 'google_calendar':
      return { tile: 'bg-[#4285F4] text-white', icon: <CalendarDays className="size-[18px]" /> }
    case 'outlook':
      return { tile: 'bg-[#0F6CBD] text-white', icon: <Mail className="size-[18px]" /> }
    case 'slack':
      return { tile: 'bg-[#4A154B] text-white', icon: <MessageSquare className="size-[18px]" /> }
    default:
      return { tile: 'bg-wash text-muted border border-line', icon: <Webhook className="size-[18px]" /> }
  }
}

function popupFeatures(): string {
  const width = 500
  const height = 650
  const left = Math.max(0, window.screenX + (window.outerWidth - width) / 2)
  const top = Math.max(0, window.screenY + (window.outerHeight - height) / 2)
  return `popup=yes,width=${width},height=${height},left=${Math.round(left)},top=${Math.round(top)}`
}

export function ConnectorsPanel() {
  const [data, setData] = useState<ConnectorsResponse | null>(null)
  const [account, setAccount] = useState<AccountState | null>(null)
  const [drafts, setDrafts] = useState<Record<string, Record<string, string>>>({})
  const [setupId, setSetupId] = useState<string | null>(null)
  const [menuId, setMenuId] = useState<string | null>(null)
  const [busy, setBusy] = useState<string | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [flash, setFlash] = useState<string | null>(null)
  const [transportDraft, setTransportDraft] = useState('auto')
  const cancelPoll = useRef<{ cancelled: boolean } | null>(null)

  const apply = useCallback((response: ConnectorsResponse) => {
    setData(response)
    const pref = response.transport.pref || 'auto'
    setTransportDraft(pref in TRANSPORT_LABELS ? pref : 'auto')
    setDrafts((previous) => {
      const next: Record<string, Record<string, string>> = {}
      for (const row of response.connectors) {
        const base = { ...row.fields }
        const kept: Record<string, string> = {}
        for (const key of Object.keys(row.secrets)) {
          if (previous[row.id]?.[key]) kept[key] = previous[row.id][key]
        }
        next[row.id] = { ...base, ...kept }
      }
      return next
    })
  }, [])

  const load = useCallback(() => {
    fetchConnectors()
      .then(apply)
      .catch((err) => setError((err as Error).message))
  }, [apply])

  const loadAccount = useCallback(() => {
    fetchAccount()
      .then(setAccount)
      .catch(() => undefined)
  }, [])

  useEffect(() => {
    load()
    loadAccount()
    const onFocus = () => load()
    const onMessage = (event: MessageEvent) => {
      // The popup is served by the FastAPI origin (same origin in desktop builds).
      const apiOrigin = API ? new URL(API).origin : window.location.origin
      if (event.origin !== window.location.origin && event.origin !== apiOrigin) return
      const payload = event.data as {
        type?: string
        id?: string
        provider?: string
        error?: string
      } | null
      if (!payload) return
      if (payload.type === 'OAUTH_SUCCESS' && payload.provider) {
        if (payload.provider === 'google_login') {
          setError(null)
          setFlash('Signed in with Google.')
          loadAccount()
        } else {
          const name = PROVIDER_LABELS[payload.provider] ?? payload.provider
          setError(null)
          setFlash(`Connected to ${name}.`)
          load()
          loadAccount()
        }
      } else if (payload.type === 'OAUTH_ERROR' && payload.provider) {
        setError(String(payload.error || 'The connection did not finish.'))
        load()
      } else if (payload.type === 'rs-connector') {
        load()
      }
    }
    window.addEventListener('focus', onFocus)
    window.addEventListener('message', onMessage)
    return () => {
      window.removeEventListener('focus', onFocus)
      window.removeEventListener('message', onMessage)
      if (cancelPoll.current) cancelPoll.current.cancelled = true
    }
  }, [load, loadAccount])

  useEffect(() => {
    if (!flash) return
    const timer = window.setTimeout(() => setFlash(null), 5000)
    return () => window.clearTimeout(timer)
  }, [flash])

  const run = useCallback(async (label: string, fn: () => Promise<unknown>) => {
    setBusy(label)
    setError(null)
    try {
      await fn()
    } catch (err) {
      setError((err as Error).message)
    } finally {
      setBusy(null)
    }
  }, [])

  const setField = (id: string, key: string, value: string) =>
    setDrafts((previous) => ({
      ...previous,
      [id]: { ...(previous[id] ?? {}), [key]: value },
    }))

  const payloadFor = (row: ConnectorRow): Record<string, string> => {
    const draft = drafts[row.id] ?? {}
    const payload: Record<string, string> = {}
    for (const key of Object.keys(row.fields)) payload[key] = draft[key] ?? ''
    for (const key of Object.keys(row.secrets)) {
      if (draft[key]) payload[key] = draft[key]
    }
    return payload
  }

  const save = (row: ConnectorRow) =>
    run(`save-${row.id}`, async () => {
      const response = await saveConnector(row.id, payloadFor(row))
      apply(response)
      setFlash(`${row.label} saved.`)
      setSetupId(null)
    })

  const openSignIn = () => {
    const base = (API || '').replace(/\/+$/, '')
    const url =
      `${base}/api/auth/google_login/login?origin=` +
      encodeURIComponent(window.location.origin)
    const popup = window.open(url, 'rs-google-login', popupFeatures())
    if (!popup) {
      setError('The browser blocked the sign-in popup. Allow popups for this page, then try again.')
      return
    }
    setError(null)
    setFlash('Sign in with Google in the popup.')
  }

  const connect = (row: ConnectorRow) => {
    setMenuId(null)
    if (POPUP_FLOW.has(row.id)) {
      // Synchronous window.open in the click handler: avoids popup blockers.
      const base = (API || '').replace(/\/+$/, '')
      const loginUrl =
        `${base}/api/auth/${row.id}/login?origin=` +
        encodeURIComponent(window.location.origin)
      const popup = window.open(loginUrl, `rs-oauth-${row.id}`, popupFeatures())
      if (!popup) {
        setError('The browser blocked the sign-in popup. Allow popups for this page, then try again.')
        return
      }
      setError(null)
      setFlash(`Sign in to ${row.label} in the popup, then allow access.`)
      return
    }
    // Legacy OAuth connectors (Sheets, Calendar, Outlook) use the connect API.
    const popup = window.open('about:blank', `rs-connector-${row.id}`, popupFeatures())
    if (popup) {
      popup.document.write(
        '<html><body style="font-family:sans-serif;padding:2rem;text-align:center">Opening sign-in…</body></html>',
      )
    }
    run(`connect-${row.id}`, async () => {
      const response = await saveConnector(row.id, payloadFor(row))
      apply(response)
      const fresh = response.connectors.find((item) => item.id === row.id) ?? row
      const started = await connectConnector(row.id, fresh.redirect_uri)
      if (popup && !popup.closed) {
        popup.location.href = started.url
      } else {
        window.open(started.url, '_blank', 'noopener')
      }
      setFlash(`Sign in to ${row.label} in the popup, then allow access.`)
      const token = { cancelled: false }
      cancelPoll.current = token
      for (let attempt = 0; attempt < 75 && !token.cancelled; attempt += 1) {
        await new Promise((resolve) => window.setTimeout(resolve, 1500))
        if (token.cancelled) break
        try {
          const next = await fetchConnectors()
          apply(next)
          const updated = next.connectors.find((item) => item.id === row.id)
          if (updated?.connected) {
            if (popup && !popup.closed) popup.close()
            setFlash(`Connected to ${row.label}${updated.account ? ` as ${updated.account}` : ''}.`)
            return
          }
        } catch {
          /* keep polling */
        }
      }
    })
  }

  const disconnect = (row: ConnectorRow) => {
    setMenuId(null)
    if (!window.confirm(`Disconnect ${row.label}? Stored tokens for it are removed.`)) return
    run(`disconnect-${row.id}`, async () => {
      const response = POPUP_FLOW.has(row.id)
        ? await disconnectOAuth(row.id)
        : await disconnectConnector(row.id)
      apply(response)
      setFlash(`${row.label} disconnected.`)
    })
  }

  const test = (row: ConnectorRow) => {
    setMenuId(null)
    return run(`test-${row.id}`, async () => {
      const result = await testConnector(row.id)
      setFlash(`${result.label} OK — ${result.note} (${result.ms} ms).`)
    })
  }

  const saveTransport = () =>
    run('transport', async () => {
      await saveSettings({ mail_transport: transportDraft })
      const next = await fetchConnectors()
      apply(next)
      setFlash('Mail account preference saved.')
    })

  const rows = useMemo(() => data?.connectors ?? [], [data])
  const active = rows.filter((row) => row.connected)
  const inactive = rows.filter((row) => !row.connected)

  if (!data) {
    return (
      <div className="flex items-center justify-center gap-2 py-16 text-[13px] text-muted">
        {error ? <span className="text-bad">{error}</span> : 'Loading connectors…'}
      </div>
    )
  }

  const transport = data.transport
  const isBusy = Boolean(busy)

  const renderRow = (row: ConnectorRow) => {
    const draft = drafts[row.id] ?? {}
    const logo = logoFor(row)
    const open = setupId === row.id
    const hasOAuthApp = Boolean(row.fields.client_id || row.secrets.client_secret?.set)
    const fieldKeys = Object.keys(row.fields)

    return (
      <section key={row.id} className="card overflow-visible">
        <div className="flex items-center gap-3 px-4 py-3.5">
          <span
            className={`grid size-10 shrink-0 place-items-center rounded-[10px] ${logo.tile}`}
            aria-hidden="true"
          >
            {logo.icon}
          </span>
          <div className="min-w-0 flex-1">
            <div className="flex flex-wrap items-baseline gap-x-2">
              <h3 className="text-[13.5px] font-medium text-ink">{row.label}</h3>
              <span className="text-[12px] text-muted">Connector · By {ownerLabel(row)}</span>
            </div>
            <p className="mt-0.5 truncate text-[12px] text-faint" title={row.description}>
              {row.connected && row.account ? row.account : row.description}
            </p>
          </div>
          <div className="relative flex shrink-0 items-center gap-2">
            {row.kind === 'oauth' ? (
              row.connected ? (
                <>
                  <span className="hidden items-center gap-1 text-[12px] text-good sm:inline-flex">
                    <CheckCircle2 className="size-3.5" /> Connected
                  </span>
                  <button
                    type="button"
                    aria-label={`${row.label} actions`}
                    onClick={() => setMenuId(menuId === row.id ? null : row.id)}
                    className="grid size-8 place-items-center rounded-md border border-line-strong bg-surface text-muted transition hover:bg-wash hover:text-ink"
                  >
                    <MoreHorizontal className="size-4" />
                  </button>
                </>
              ) : (
                <Button size="sm" onClick={() => connect(row)} disabled={isBusy}>
                  {busy === `connect-${row.id}` ? 'Waiting…' : 'Connect'}
                </Button>
              )
            ) : row.connected ? (
              <>
                <span className="hidden items-center gap-1 text-[12px] text-good sm:inline-flex">
                  <CheckCircle2 className="size-3.5" /> Connected
                </span>
                <button
                  type="button"
                  aria-label={`${row.label} actions`}
                  onClick={() => setMenuId(menuId === row.id ? null : row.id)}
                  className="grid size-8 place-items-center rounded-md border border-line-strong bg-surface text-muted transition hover:bg-wash hover:text-ink"
                >
                  <MoreHorizontal className="size-4" />
                </button>
              </>
            ) : (
              <Button size="sm" onClick={() => save(row)} disabled={isBusy}>
                {busy === `save-${row.id}` ? 'Saving…' : 'Connect'}
              </Button>
            )}

            {menuId === row.id ? (
              <>
                <button
                  type="button"
                  className="fixed inset-0 z-10 cursor-default"
                  aria-label="Close menu"
                  onClick={() => setMenuId(null)}
                />
                <div className="absolute right-0 top-9 z-20 w-44 overflow-hidden rounded-md border border-line bg-surface py-1 shadow-lg">
                  {row.kind === 'oauth' ? (
                    <button
                      type="button"
                      onClick={() => connect(row)}
                      className="flex w-full items-center gap-2 px-3 py-1.5 text-left text-[12.5px] text-ink hover:bg-wash"
                    >
                      <RefreshCw className="size-3.5" /> Reconnect
                    </button>
                  ) : null}
                  <button
                    type="button"
                    onClick={() => test(row)}
                    className="flex w-full items-center gap-2 px-3 py-1.5 text-left text-[12.5px] text-ink hover:bg-wash"
                  >
                    <CheckCircle2 className="size-3.5" /> Test
                  </button>
                  <button
                    type="button"
                    onClick={() => {
                      setMenuId(null)
                      setSetupId(open ? null : row.id)
                    }}
                    className="flex w-full items-center gap-2 px-3 py-1.5 text-left text-[12.5px] text-ink hover:bg-wash"
                  >
                    <Save className="size-3.5" /> Setup
                  </button>
                  <button
                    type="button"
                    onClick={() => disconnect(row)}
                    className="flex w-full items-center gap-2 px-3 py-1.5 text-left text-[12.5px] text-bad hover:bg-wash"
                  >
                    <Trash2 className="size-3.5" /> Disconnect
                  </button>
                </div>
              </>
            ) : null}

            {!row.connected ? (
              <button
                type="button"
                aria-label={`${row.label} setup`}
                title="Setup"
                onClick={() => setSetupId(open ? null : row.id)}
                className="hidden rounded-md border border-line-strong bg-surface px-2 py-1 text-[11.5px] text-muted transition hover:bg-wash hover:text-ink sm:inline-block"
              >
                Setup
              </button>
            ) : null}
          </div>
        </div>

        {open ? (
          <div className="space-y-3 border-t border-line px-4 py-3">
            {row.connected && row.shared_with.length ? (
              <p className="text-[11.5px] text-faint">
                Shares the Google sign-in with {row.shared_with.join(' and ')}.
              </p>
            ) : null}
            {row.kind === 'oauth' && hasOAuthApp ? (
              <p className="text-[11.5px] text-faint">
                A {ownerLabel(row)} OAuth client is saved. Paste a new client ID and secret
                to replace it — leave the secret blank to keep the stored one.
              </p>
            ) : null}
            {fieldKeys.map((key) => (
              <label key={key} className="block">
                <span className="mb-1 block text-[11.5px] font-medium text-muted">
                  {FIELD_LABELS[key] ?? key}
                </span>
                <input
                  className={INPUT}
                  value={draft[key] ?? row.fields[key] ?? ''}
                  onChange={(event) => setField(row.id, key, event.target.value)}
                  autoComplete="off"
                />
              </label>
            ))}
            {Object.entries(row.secrets).map(([key, info]) => (
              <label key={key} className="block">
                <span className="mb-1 block text-[11.5px] font-medium text-muted">
                  {FIELD_LABELS[key] ?? info.label.replace(/_/g, ' ')}
                  {info.set ? (
                    <span className="ml-1 font-normal text-faint">stored {info.hint}</span>
                  ) : null}
                </span>
                <input
                  className={INPUT}
                  type="password"
                  value={draft[key] ?? ''}
                  onChange={(event) => setField(row.id, key, event.target.value)}
                  placeholder={info.set ? '•••••• (blank keeps it)' : 'paste here'}
                  autoComplete="new-password"
                />
              </label>
            ))}
            {row.kind === 'oauth' ? (
              <>
                <label className="block">
                  <span className="mb-1 block text-[11.5px] font-medium text-muted">
                    Authorized redirect URI — add this exact URL in the provider console
                  </span>
                  <input
                    className={`${INPUT} font-mono text-[11px]`}
                    value={row.redirect_uri}
                    readOnly
                    onFocus={(event) => event.target.select()}
                  />
                </label>
                <div className="flex flex-wrap items-center gap-2">
                  <Button
                    variant="outline"
                    size="sm"
                    onClick={() => save(row)}
                    disabled={isBusy}
                  >
                    <Save className="size-3.5" />
                    {busy === `save-${row.id}` ? 'Saving…' : 'Save setup'}
                  </Button>
                  {row.docs ? (
                    <a
                      href={row.docs}
                      target="_blank"
                      rel="noreferrer"
                      className="ml-auto inline-flex items-center gap-1 text-[12px] text-accent hover:underline"
                    >
                      <ExternalLink className="size-3" /> Provider console
                    </a>
                  ) : null}
                </div>
              </>
            ) : row.docs ? (
              <a
                href={row.docs}
                target="_blank"
                rel="noreferrer"
                className="inline-flex items-center gap-1 text-[12px] text-accent hover:underline"
              >
                <ExternalLink className="size-3" /> Setup guide
              </a>
            ) : null}
          </div>
        ) : null}
      </section>
    )
  }

  return (
    <div className="w-full space-y-5">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h1 className="serif text-[22px] leading-snug tracking-[-0.01em] text-ink">Connectors</h1>
          <p className="mt-0.5 max-w-xl text-[13px] leading-relaxed text-muted">
            Connect the services you use. Sign in with Google to send email through Gmail and
            save files to Google Drive.
          </p>
        </div>
        <Button variant="outline" size="sm" onClick={load} disabled={isBusy}>
          <RefreshCw className="size-3.5" /> Refresh
        </Button>
      </div>

      {!account?.signed_in ? (
        <div className="card flex flex-wrap items-center justify-between gap-2 px-4 py-3">
          <span className="text-[12px] leading-relaxed text-muted">
            You are not signed in. To send email through Gmail, sign in with Google and connect
            Gmail.
          </span>
          <Button variant="outline" size="sm" onClick={openSignIn}>
            Sign in with Google
          </Button>
        </div>
      ) : (
        <p className="text-[12px] text-faint">
          Signed in as <span className="text-muted">{account.user?.email}</span>
        </p>
      )}

      {error ? (
        <div className="card border-bad/40 px-4 py-3 text-[12.5px] text-bad">{error}</div>
      ) : null}
      {flash ? (
        <div className="fixed bottom-5 left-1/2 z-[60] -translate-x-1/2 rounded-full border border-line bg-surface px-4 py-2 text-[12.5px] text-ink shadow-lg">
          {flash}
        </div>
      ) : null}

      {active.length ? (
        <section className="space-y-2">
          <h2 className="px-1 text-[11px] font-semibold uppercase tracking-[0.06em] text-faint">
            Active
          </h2>
          <div className="space-y-2">{active.map(renderRow)}</div>
        </section>
      ) : null}

      <section className="space-y-2">
        <h2 className="px-1 text-[11px] font-semibold uppercase tracking-[0.06em] text-faint">
          {active.length ? 'Not active' : 'Connectors'}
        </h2>
        <div className="space-y-2">{inactive.map(renderRow)}</div>
      </section>

      <div className="card flex flex-wrap items-end gap-2 p-4">
        <label className="block min-w-[260px] flex-1">
          <span className="mb-1 block text-[11.5px] font-medium text-muted">
            Send and read campaigns with
          </span>
          <select
            className={INPUT}
            value={transportDraft}
            onChange={(event) => setTransportDraft(event.target.value)}
          >
            {Object.entries(TRANSPORT_LABELS).map(([value, label]) => (
              <option key={value} value={value}>
                {label}
              </option>
            ))}
          </select>
        </label>
        <Button size="sm" onClick={saveTransport} disabled={isBusy}>
          <Save className="size-3.5" /> {busy === 'transport' ? 'Saving…' : 'Save'}
        </Button>
        <div className="flex items-center gap-1.5">
          <span className="rounded-sm border border-line-strong bg-wash px-2 py-0.5 text-[11px] font-medium text-muted">
            Send: {transport.send ? transport.send.toUpperCase() : 'not connected'}
          </span>
          <span className="rounded-sm border border-line-strong bg-wash px-2 py-0.5 text-[11px] font-medium text-muted">
            Read: {transport.read ? transport.read.toUpperCase() : 'not connected'}
          </span>
        </div>
      </div>
    </div>
  )
}
