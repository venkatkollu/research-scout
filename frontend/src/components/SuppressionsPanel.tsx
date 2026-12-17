import { useCallback, useEffect, useState } from 'react'
import { Ban, Plus, RefreshCw, Trash2 } from 'lucide-react'
import { addSuppression, fetchSuppressions, removeSuppression } from '../api'
import type { Suppression } from '../types'
import { dateTime, num } from '../lib/format'
import { Button, EmptyState } from './ui'

/** Global do-not-contact list. Every campaign skips these addresses. */
export function SuppressionsPanel() {
  const [rows, setRows] = useState<Suppression[]>([])
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState<string | null>(null)
  const [email, setEmail] = useState('')
  const [name, setName] = useState('')
  const [reason, setReason] = useState('')
  const [query, setQuery] = useState('')

  const load = useCallback(() => {
    setLoading(true)
    fetchSuppressions()
      .then((data) => {
        setRows(data.suppressions)
        setError(null)
      })
      .catch((err) => setError((err as Error).message))
      .finally(() => setLoading(false))
  }, [])

  useEffect(() => {
    load()
  }, [load])

  const add = async () => {
    const address = email.trim()
    if (!address || !address.includes('@')) {
      setError('Enter a valid email address.')
      return
    }
    setBusy('add')
    setError(null)
    try {
      const data = await addSuppression({
        email: address,
        name: name.trim(),
        reason: reason.trim() || 'added by hand',
      })
      setRows(data.suppressions)
      setEmail('')
      setName('')
      setReason('')
    } catch (err) {
      setError((err as Error).message)
    } finally {
      setBusy(null)
    }
  }

  const remove = async (address: string) => {
    setBusy(address)
    setError(null)
    try {
      const data = await removeSuppression(address)
      setRows(data.suppressions)
    } catch (err) {
      setError((err as Error).message)
    } finally {
      setBusy(null)
    }
  }

  const needle = query.trim().toLowerCase()
  const visible = needle
    ? rows.filter((row) =>
        `${row.email} ${row.name} ${row.reason}`.toLowerCase().includes(needle),
      )
    : rows

  return (
    <div className="space-y-4">
      <section className="card p-4">
        <div className="flex flex-wrap items-start justify-between gap-2">
          <div>
            <h2 className="flex items-center gap-1.5 text-[12px] font-semibold uppercase tracking-[0.06em] text-muted">
              <Ban className="size-3.5" /> Do not contact
            </h2>
            <p className="mt-1 max-w-[620px] text-[11.5px] leading-relaxed text-faint">
              Addresses on this list never get mail from any campaign and are skipped when a
              campaign imports contacts. A reply that asks to unsubscribe, and any contact marked
              opted out, do-not-contact or bounced, is added here automatically. Remove an entry
              only if the person asks to be contacted again.
            </p>
          </div>
          <span className="rounded-sm border border-line bg-wash px-2 py-0.5 text-[11.5px] text-muted">
            {num(rows.length)} blocked
          </span>
        </div>

        <div className="mt-4 grid gap-2 sm:grid-cols-[1.1fr_1fr_1fr_auto]">
          <input
            value={email}
            onChange={(event) => setEmail(event.target.value)}
            placeholder="email@university.edu"
            aria-label="Email to block"
            className="field w-full py-1.5 text-[12.5px]"
          />
          <input
            value={name}
            onChange={(event) => setName(event.target.value)}
            placeholder="Name (optional)"
            aria-label="Name"
            className="field w-full py-1.5 text-[12.5px]"
          />
          <input
            value={reason}
            onChange={(event) => setReason(event.target.value)}
            placeholder="Reason (optional)"
            aria-label="Reason"
            className="field w-full py-1.5 text-[12.5px]"
          />
          <Button onClick={add} disabled={Boolean(busy) || !email.trim()} size="sm">
            <Plus className="size-3.5" /> {busy === 'add' ? 'Adding…' : 'Block address'}
          </Button>
        </div>

        {error ? (
          <p className="mt-2 text-[12px] text-bad">{error}</p>
        ) : null}
      </section>

      <section className="card">
        <div className="flex flex-wrap items-center justify-between gap-2 border-b border-line px-4 py-2.5">
          <input
            value={query}
            onChange={(event) => setQuery(event.target.value)}
            placeholder="Filter by email, name or reason…"
            aria-label="Search do-not-contact list"
            className="field w-[240px] py-1.5 text-[12.5px]"
          />
          <Button variant="ghost" size="sm" onClick={load} disabled={loading}>
            <RefreshCw className={`size-3.5 ${loading ? 'animate-spin' : ''}`} /> Refresh
          </Button>
        </div>

        {visible.length === 0 ? (
          <EmptyState
            icon={<Ban className="size-6" />}
            title={needle ? 'Nothing matches' : 'No blocked addresses'}
            body={
              needle
                ? 'Clear the filter to see the whole list.'
                : 'Unsubscribe replies and manually blocked contacts will show up here.'
            }
          />
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full min-w-[640px] text-left text-[12.5px]">
              <thead>
                <tr className="border-b border-line text-[11px] uppercase tracking-[0.05em] text-muted">
                  <th className="px-4 py-2.5 font-semibold">Email</th>
                  <th className="px-3 py-2.5 font-semibold">Name</th>
                  <th className="px-3 py-2.5 font-semibold">Reason</th>
                  <th className="px-3 py-2.5 font-semibold">Added</th>
                  <th className="px-4 py-2.5" />
                </tr>
              </thead>
              <tbody className="divide-y divide-line">
                {visible.map((row) => (
                  <tr key={row.email} className="transition hover:bg-wash">
                    <td className="px-4 py-2.5 font-mono text-[12px] text-ink">{row.email}</td>
                    <td className="px-3 py-2.5 text-muted">{row.name || '—'}</td>
                    <td className="px-3 py-2.5 text-muted">{row.reason || '—'}</td>
                    <td className="whitespace-nowrap px-3 py-2.5 text-faint">
                      {dateTime(row.created_at)}
                    </td>
                    <td className="px-4 py-2.5 text-right">
                      <button
                        type="button"
                        onClick={() => remove(row.email)}
                        disabled={busy === row.email}
                        title={`Remove ${row.email} from the list`}
                        className="inline-flex items-center gap-1 rounded-sm px-2 py-1 text-[11.5px] text-bad transition hover:bg-bad-soft disabled:opacity-50"
                      >
                        <Trash2 className="size-3.5" /> Remove
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>
    </div>
  )
}
