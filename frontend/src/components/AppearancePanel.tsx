import { useState } from 'react'
import { Check, Monitor, Moon, Sun } from 'lucide-react'
import {
  readThemePreference,
  saveThemePreference,
  type ThemePreference,
} from '../lib/theme'

const OPTIONS: {
  id: ThemePreference
  label: string
  hint: string
  icon: typeof Sun
  swatch: string
  dot: string
}[] = [
  {
    id: 'light',
    label: 'Light',
    hint: 'Warm paper background, dark text.',
    icon: Sun,
    swatch: 'bg-[#faf9f6] border-[#e2dfd8]',
    dot: 'bg-[#2c4a7c]',
  },
  {
    id: 'dark',
    label: 'Dark',
    hint: 'Charcoal background, light text.',
    icon: Moon,
    swatch: 'bg-[#1b1b1d] border-[#38383c]',
    dot: 'bg-[#9dc0f5]',
  },
  {
    id: 'system',
    label: 'System',
    hint: 'Follow this device’s setting.',
    icon: Monitor,
    swatch: 'bg-gradient-to-r from-[#faf9f6] from-50% to-[#1b1b1d] to-50% border-[#38383c]',
    dot: 'bg-[#2c4a7c]',
  },
]

/** Theme picker in Settings -> Appearance. Applies at once and is saved on this device. */
export function AppearancePanel() {
  const [preference, setPreference] = useState<ThemePreference>(readThemePreference)

  const choose = (next: ThemePreference) => {
    saveThemePreference(next)
    setPreference(next)
  }

  return (
    <section className="card p-4" aria-label="Appearance">
      <h2 className="text-[12px] font-semibold uppercase tracking-[0.06em] text-muted">
        Appearance
      </h2>
      <p className="mt-1 max-w-[560px] text-[11.5px] leading-relaxed text-faint">
        Choose how Research Scout looks. The change applies at once and is saved on this
        device.
      </p>

      <div className="mt-3 grid gap-3 sm:grid-cols-3" role="radiogroup" aria-label="Theme">
        {OPTIONS.map((option) => {
          const Icon = option.icon
          const active = preference === option.id
          return (
            <button
              key={option.id}
              type="button"
              role="radio"
              aria-checked={active}
              onClick={() => choose(option.id)}
              className={`flex flex-col rounded-sm border p-3.5 text-left transition ${
                active
                  ? 'border-accent bg-accent-soft'
                  : 'border-line bg-paper hover:border-line-strong hover:bg-wash'
              }`}
            >
              <span
                aria-hidden="true"
                className={`flex h-12 w-full items-center justify-center rounded-sm border ${option.swatch}`}
              >
                <span className={`size-2.5 rounded-full ${option.dot}`} />
              </span>
              <span className="mt-2.5 flex items-center justify-between gap-2">
                <span className="inline-flex items-center gap-1.5 text-[13px] font-medium text-ink">
                  <Icon className="size-3.5" aria-hidden="true" />
                  {option.label}
                </span>
                {active ? (
                  <span className="inline-flex items-center gap-1 text-[10.5px] font-semibold uppercase tracking-[0.04em] text-accent">
                    <Check className="size-3.5" aria-hidden="true" />
                    On
                  </span>
                ) : null}
              </span>
              <span className="mt-0.5 text-[11.5px] leading-relaxed text-muted">
                {option.hint}
              </span>
            </button>
          )
        })}
      </div>
    </section>
  )
}
