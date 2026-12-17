import { useCallback, useEffect, useState } from 'react'
import { API, fetchAccount, skipLogin } from '../api'
import type { AccountState } from '../types'

function GoogleMark({ className = 'size-4' }: { className?: string }) {
  return (
    <svg viewBox="0 0 48 48" className={className} aria-hidden="true">
      <path
        fill="#FFC107"
        d="M43.6 20.5H42V20H24v8h11.3C33.7 32.7 29.2 36 24 36c-6.6 0-12-5.4-12-12s5.4-12 12-12c3.1 0 5.9 1.2 8 3.1l5.7-5.7C34.5 6.1 29.5 4 24 4 12.9 4 4 12.9 4 24s8.9 20 20 20 20-8.9 20-20c0-1.3-.1-2.4-.4-3.5z"
      />
      <path
        fill="#FF3D00"
        d="M6.3 14.7l6.6 4.8C14.7 15.1 19 12 24 12c3.1 0 5.9 1.2 8 3.1l5.7-5.7C34.5 6.1 29.5 4 24 4 15.9 4 9 8.6 6.3 14.7z"
      />
      <path
        fill="#4CAF50"
        d="M24 44c5.2 0 9.9-2 13.4-5.2l-6.2-5.2C29.2 35.1 26.7 36 24 36c-5.2 0-9.6-3.3-11.3-8l-6.5 5C9 39.4 15.9 44 24 44z"
      />
      <path
        fill="#1976D2"
        d="M43.6 20.5H42V20H24v8h11.3c-.8 2.2-2.2 4.1-4.1 5.6l6.2 5.2C36.9 39.2 44 34 44 24c0-1.3-.1-2.4-.4-3.5z"
      />
    </svg>
  )
}

function popupFeatures(): string {
  const width = 500
  const height = 650
  const left = Math.max(0, window.screenX + (window.outerWidth - width) / 2)
  const top = Math.max(0, window.screenY + (window.outerHeight - height) / 2)
  return `popup=yes,width=${width},height=${height},left=${Math.round(left)},top=${Math.round(top)}`
}

export function LoginGate({
  onDone,
  onSkip,
}: {
  onDone: (state: AccountState) => void
  onSkip: (state: AccountState) => void
}) {
  const [busy, setBusy] = useState(false)
  const [skipping, setSkipping] = useState(false)
  const [error, setError] = useState<string | null>(null)

  const refresh = useCallback(async () => {
    try {
      const state = await fetchAccount()
      if (state.signed_in) {
        setBusy(false)
        setError(null)
        onDone(state)
      }
    } catch {
      /* keep the gate visible */
    }
  }, [onDone])

  useEffect(() => {
    const onMessage = (event: MessageEvent) => {
      const apiOrigin = API ? new URL(API).origin : window.location.origin
      if (event.origin !== window.location.origin && event.origin !== apiOrigin) return
      const payload = event.data as { type?: string; provider?: string; error?: string } | null
      if (!payload || payload.provider !== 'google_login') return
      if (payload.type === 'OAUTH_SUCCESS') {
        refresh()
      } else if (payload.type === 'OAUTH_ERROR') {
        setBusy(false)
        setError(String(payload.error || 'Google sign-in did not finish.'))
      }
    }
    const onFocus = () => {
      if (busy) refresh()
    }
    window.addEventListener('message', onMessage)
    window.addEventListener('focus', onFocus)
    return () => {
      window.removeEventListener('message', onMessage)
      window.removeEventListener('focus', onFocus)
    }
  }, [busy, refresh])

  const signIn = () => {
    setError(null)
    const base = (API || '').replace(/\/+$/, '')
    const url = `${base}/api/auth/google_login/login?origin=${encodeURIComponent(window.location.origin)}`
    const popup = window.open(url, 'rs-google-login', popupFeatures())
    if (!popup) {
      setError('The browser blocked the sign-in popup. Allow popups for this page, then try again.')
      return
    }
    setBusy(true)
  }

  const skip = async () => {
    setSkipping(true)
    setError(null)
    try {
      onSkip(await skipLogin())
    } catch (err) {
      setError((err as Error).message)
    } finally {
      setSkipping(false)
    }
  }

  return (
    <div className="flex min-h-screen items-center justify-center px-4 py-10 text-ink">
      <div className="w-full max-w-[420px]">
        <div className="mb-6 flex flex-col items-center text-center">
          <span
            aria-hidden="true"
            className="mb-3 grid size-10 place-items-center rounded-md border-[1.5px] border-accent text-[14px] font-bold leading-none tracking-[0.04em] text-accent"
          >
            RS
          </span>
          <h1 className="serif text-[22px] leading-snug tracking-[-0.01em] text-ink">
            Welcome to Research Scout
          </h1>
          <p className="mt-1.5 max-w-[340px] text-[13px] leading-relaxed text-muted">
            Sign in with Google to create your local account. You can also skip and start
            searching right away.
          </p>
        </div>

        <div className="card space-y-3 p-6">
          {error ? (
            <div className="rounded-sm border border-bad/40 bg-bad/5 px-3 py-2 text-[12px] text-bad">
              {error}
            </div>
          ) : null}

          <button
            type="button"
            onClick={signIn}
            disabled={busy || skipping}
            className="flex h-10 w-full items-center justify-center gap-2.5 rounded-md border border-line-strong bg-surface px-4 text-[13.5px] font-medium text-ink transition hover:bg-wash disabled:opacity-60"
          >
            <GoogleMark className="size-4" />
            {busy ? 'Waiting for Google sign-in…' : 'Continue with Google'}
          </button>

          <button
            type="button"
            onClick={skip}
            disabled={busy || skipping}
            className="h-9 w-full rounded-md px-4 text-[13px] text-muted transition hover:bg-wash hover:text-ink disabled:opacity-60"
          >
            {skipping ? 'Saving…' : 'Skip for now'}
          </button>

          <p className="border-t border-line pt-3 text-center text-[11.5px] leading-relaxed text-faint">
            Sending email through Gmail needs a Google sign-in and a connected Gmail connector.
            Your account and data are saved on this computer.
          </p>
        </div>
      </div>
    </div>
  )
}
