import type { ReactNode } from 'react'
import { Mail } from 'lucide-react'
import {
  confidenceLabel,
  confidenceTier,
  EMAIL_SOURCE_LABELS,
  EMAIL_SOURCE_SHORT,
  type Tier,
} from '../lib/format'

export function Button({
  children,
  variant = 'primary',
  size,
  className = '',
  ...props
}: React.ButtonHTMLAttributes<HTMLButtonElement> & {
  variant?: 'primary' | 'ghost' | 'outline'
  size?: 'sm'
}) {
  const variants = {
    primary: 'btn btn-primary',
    outline: 'btn',
    ghost: 'btn btn-ghost',
  }
  return (
    <button
      className={`${variants[variant]} ${size === 'sm' ? 'btn-sm' : ''} ${className}`}
      {...props}
    >
      {children}
    </button>
  )
}

const DOT_COLORS: Record<Tier, string> = {
  high: 'bg-good',
  medium: 'bg-warn',
  low: 'bg-bad',
  none: 'bg-line-strong',
}

export function ConfidenceDot({
  value,
  title,
}: {
  value: number | null | undefined
  title?: string
}) {
  const tier = confidenceTier(value)
  return (
    <span
      title={title ?? `Confidence: ${confidenceLabel(tier)}`}
      className={`inline-block size-1.5 shrink-0 rounded-full align-middle ${DOT_COLORS[tier]}`}
    />
  )
}

const CHIP_STYLES: Record<Tier, string> = {
  high: 'border-good-line bg-good-soft text-good',
  medium: 'border-warn-line bg-warn-soft text-warn',
  low: 'border-bad-line bg-bad-soft text-bad',
  none: 'border-line text-faint',
}

export function ConfidenceChip({ value }: { value: number | null | undefined }) {
  const tier = confidenceTier(value)
  return (
    <span
      className={`inline-flex items-center gap-1.5 rounded-sm border px-1.5 py-0.5 text-[11px] font-medium ${CHIP_STYLES[tier]}`}
    >
      <span className={`inline-block size-1.5 rounded-full ${DOT_COLORS[tier]}`} />
      {confidenceLabel(tier)}
    </span>
  )
}

export function CountryCell({
  code,
  name,
  confidence,
}: {
  code: string
  name: string
  confidence?: number | null
}) {
  if (!code) {
    return <span className="text-line-strong">—</span>
  }
  return (
    <span className="inline-flex items-center gap-1.5 whitespace-nowrap">
      <ConfidenceDot
        value={confidence}
        title={`Country confidence: ${confidenceLabel(confidenceTier(confidence))}`}
      />
      <span className="text-ink">{name || code}</span>
      <span className="font-mono text-[10.5px] text-faint">{code}</span>
    </span>
  )
}

export function Badge({ children, title }: { children: ReactNode; title?: string }) {
  return (
    <span
      title={title}
      className="inline-block rounded-sm border border-line-strong bg-paper px-1.5 py-px text-[10px] font-semibold uppercase tracking-[0.03em] text-muted"
    >
      {children}
    </span>
  )
}

export function EmailCell({
  email,
  source,
  name,
}: {
  email: string
  source?: string
  name: string
}) {
  if (!email) {
    return (
      <span className="text-[12px] text-line-strong" title="No public email was published">
        —
      </span>
    )
  }

  const short = source ? EMAIL_SOURCE_SHORT[source] ?? source : ''
  const detail = source ? EMAIL_SOURCE_LABELS[source] ?? source : 'Published address'

  return (
    <div className="min-w-0">
      <a
        href={`mailto:${email}`}
        onClick={(event) => event.stopPropagation()}
        title={`${name} — ${detail}`}
        className="inline-flex max-w-full items-center gap-1.5 text-[12.5px] font-medium text-accent hover:underline"
      >
        <Mail className="size-3.5 shrink-0 opacity-80" />
        <span className="truncate font-mono">{email}</span>
      </a>
      {short ? (
        <span
          className="mt-0.5 block text-[9.5px] font-semibold uppercase tracking-[0.08em] text-faint"
          title={detail}
        >
          {short}
        </span>
      ) : null}
    </div>
  )
}

export function EmptyState({
  icon,
  title,
  body,
  action,
}: {
  icon?: ReactNode
  title: string
  body: string
  action?: ReactNode
}) {
  return (
    <div className="flex flex-col items-center justify-center gap-2 px-6 py-16 text-center">
      {icon ? <div className="mb-1 text-line-strong">{icon}</div> : null}
      <h3 className="serif text-[18px] font-normal text-ink">{title}</h3>
      <p className="max-w-[420px] text-[13px] leading-relaxed text-muted">{body}</p>
      {action ? <div className="mt-3">{action}</div> : null}
    </div>
  )
}
