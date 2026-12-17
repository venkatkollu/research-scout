import { useRef, useState } from 'react'
import {
  AlertTriangle,
  Download,
  RotateCcw,
  ShieldCheck,
  Upload,
} from 'lucide-react'
import { downloadBackup, restoreBackup } from '../api'
import type { BackupRestoreResult } from '../api'
import { Button } from './ui'

const INPUT = 'field w-full py-1.5 text-[12.5px]'

export function BackupPanel() {
  const [passphrase, setPassphrase] = useState('')
  const [importPassphrase, setImportPassphrase] = useState('')
  const [file, setFile] = useState<File | null>(null)
  const [busy, setBusy] = useState<string | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [flash, setFlash] = useState<string | null>(null)
  const [result, setResult] = useState<BackupRestoreResult | null>(null)
  const fileInput = useRef<HTMLInputElement | null>(null)

  const download = async () => {
    setBusy('download')
    setError(null)
    setFlash(null)
    try {
      const out = await downloadBackup(passphrase.trim())
      const url = URL.createObjectURL(out.blob)
      const link = document.createElement('a')
      link.href = url
      link.download = out.filename
      document.body.appendChild(link)
      link.click()
      link.remove()
      window.setTimeout(() => URL.revokeObjectURL(url), 2000)
      setFlash(
        out.encrypted
          ? `Encrypted backup downloaded: ${out.filename}`
          : `Backup downloaded: ${out.filename}`,
      )
    } catch (err) {
      setError((err as Error).message)
    } finally {
      setBusy(null)
    }
  }

  const restore = async () => {
    if (!file) {
      setError('Choose a backup file first.')
      return
    }
    if (
      !window.confirm(
        'Restore this backup? Current searches, campaigns, emails, and settings are replaced. ' +
          'A copy of the current data is saved in data/backups first.',
      )
    ) {
      return
    }
    setBusy('restore')
    setError(null)
    setFlash(null)
    setResult(null)
    try {
      const dataUrl = await new Promise<string>((resolve, reject) => {
        const reader = new FileReader()
        reader.onload = () => resolve(String(reader.result || ''))
        reader.onerror = () => reject(new Error('Could not read the file.'))
        reader.readAsDataURL(file)
      })
      const outcome = await restoreBackup(dataUrl, importPassphrase.trim())
      setResult(outcome)
      setFlash('Backup restored. Click Reload app to use the restored data.')
    } catch (err) {
      setError((err as Error).message)
    } finally {
      setBusy(null)
    }
  }

  const onPick = (picked: File | null) => {
    setFile(picked)
    setResult(null)
    setError(null)
    setFlash(null)
  }

  const counts = result?.restored.counts ?? {}
  const countLabels: [string, string][] = [
    ['jobs', 'Searches'],
    ['campaigns', 'Campaigns'],
    ['contacts', 'Contacts'],
    ['messages', 'Messages'],
    ['author_emails', 'Saved emails'],
    ['connector_tokens', 'Connected accounts'],
  ]

  return (
    <div className="w-full space-y-4">
      <div>
        <h1 className="serif text-[22px] leading-snug tracking-[-0.01em] text-ink">
          Backup &amp; restore
        </h1>
        <p className="mt-0.5 max-w-2xl text-[13px] leading-relaxed text-muted">
          Save everything in one file, then import it on another computer to continue where
          you stopped.
        </p>
      </div>

      <div className="card flex items-start gap-3 border-warn-line bg-warn-soft px-4 py-3 text-[12px] leading-relaxed text-warn">
        <AlertTriangle className="mt-0.5 size-4 shrink-0" />
        <span>
          A backup contains your searches, results, found emails, outreach campaigns, account,
          AI writer keys, mail settings, and connector tokens. It can include passwords and API
          keys. Keep the file private. Add a passphrase to encrypt it.
        </span>
      </div>

      {error ? (
        <div className="card border-bad/40 px-4 py-3 text-[12.5px] text-bad">{error}</div>
      ) : null}
      {flash ? (
        <div className="card border-good-line bg-good-soft px-4 py-2.5 text-[12.5px] text-good">
          {flash}
        </div>
      ) : null}

      <section className="card space-y-3 p-4">
        <div className="flex items-center gap-2">
          <Download className="size-4 text-muted" />
          <h2 className="text-[12px] font-semibold uppercase tracking-[0.06em] text-muted">
            Download backup
          </h2>
        </div>
        <p className="text-[12px] leading-relaxed text-muted">
          Includes the database (searches, results, saved emails, campaigns, contacts, messages,
          activity, connected accounts), <code className="font-mono">data/local.json</code>,
          every CSV in <code className="font-mono">data/exports</code>, and{' '}
          <code className="font-mono">.env</code> when present. The download cache is not
          included.
        </p>
        <label className="block">
          <span className="mb-1 block text-[11.5px] font-medium text-muted">
            Passphrase (optional — encrypts the file)
          </span>
          <input
            className={INPUT}
            type="password"
            value={passphrase}
            onChange={(event) => setPassphrase(event.target.value)}
            placeholder="leave blank for a plain backup file"
            autoComplete="new-password"
          />
        </label>
        <div className="flex items-center gap-2">
          <Button size="sm" onClick={download} disabled={Boolean(busy)}>
            <Download className="size-3.5" />
            {busy === 'download' ? 'Building backup…' : 'Download backup'}
          </Button>
          {passphrase.trim() ? (
            <span className="inline-flex items-center gap-1 text-[11.5px] text-muted">
              <ShieldCheck className="size-3.5" /> Encrypted with AES-256-GCM
            </span>
          ) : (
            <span className="text-[11.5px] text-faint">Plain file — keep it private</span>
          )}
        </div>
      </section>

      <section className="card space-y-3 p-4">
        <div className="flex items-center gap-2">
          <Upload className="size-4 text-muted" />
          <h2 className="text-[12px] font-semibold uppercase tracking-[0.06em] text-muted">
            Restore from backup
          </h2>
        </div>
        <p className="text-[12px] leading-relaxed text-muted">
          Pick a <code className="font-mono">.rsbackup</code> or{' '}
          <code className="font-mono">.zip</code> file. The file is checked first. Current data
          is replaced only when the file is valid, and a safety copy of the current data is
          saved in <code className="font-mono">data/backups</code>.
        </p>
        <label className="block">
          <span className="mb-1 block text-[11.5px] font-medium text-muted">Backup file</span>
          <input
            ref={fileInput}
            type="file"
            accept=".rsbackup,.zip,application/zip,application/octet-stream"
            onChange={(event) => onPick(event.target.files?.[0] ?? null)}
            className="block w-full cursor-pointer rounded-sm border border-line-strong bg-surface px-3 py-2 text-[12px] text-ink file:mr-3 file:rounded-sm file:border-0 file:bg-wash file:px-2.5 file:py-1 file:text-[12px] file:text-ink"
          />
        </label>
        {file ? (
          <p className="text-[11.5px] text-faint">
            {file.name} · {(file.size / 1024).toFixed(1)} KB
          </p>
        ) : null}
        <label className="block">
          <span className="mb-1 block text-[11.5px] font-medium text-muted">
            Passphrase (only if the backup is encrypted)
          </span>
          <input
            className={INPUT}
            type="password"
            value={importPassphrase}
            onChange={(event) => setImportPassphrase(event.target.value)}
            placeholder="leave blank for a plain backup"
            autoComplete="new-password"
          />
        </label>
        <Button size="sm" onClick={restore} disabled={Boolean(busy) || !file}>
          <RotateCcw className="size-3.5" />
          {busy === 'restore' ? 'Restoring…' : 'Restore backup'}
        </Button>

        {result?.ok ? (
          <div className="space-y-2 rounded-sm border border-good-line bg-good-soft p-3">
            <p className="text-[12.5px] font-medium text-good">Restore complete.</p>
            <div className="flex flex-wrap gap-x-4 gap-y-1 text-[11.5px] text-muted">
              <span>Database: {result.restored.database ? 'yes' : 'no'}</span>
              <span>Settings: {result.restored.local_settings ? 'yes' : 'no'}</span>
              <span>CSV files: {result.restored.exports}</span>
              {Object.entries(countLabels).map(([key, label]) => (
                <span key={key}>
                  {label}: {counts[key] ?? 0}
                </span>
              ))}
            </div>
            <Button size="sm" onClick={() => window.location.reload()}>
              Reload app
            </Button>
          </div>
        ) : null}
      </section>
    </div>
  )
}
