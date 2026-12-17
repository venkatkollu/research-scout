import { useEffect, useState } from 'react'
import { fetchProviders } from '../api'
import { sourceLabel } from '../lib/format'
import type { Provider } from '../types'

export function ProviderDots({ live = false }: { live?: boolean }) {
  const [providers, setProviders] = useState<Provider[]>([])

  useEffect(() => {
    let cancelled = false
    fetchProviders(live)
      .then((response) => !cancelled && setProviders(response.providers))
      .catch(() => undefined)
    return () => {
      cancelled = true
    }
  }, [live])

  if (!providers.length) return null
  const ready = providers.filter((provider) => provider.ok !== false).length

  return (
    <div className="flex items-center gap-2.5">
      <div className="flex items-center gap-1">
        {providers.map((provider) => {
          const state = provider.ok === true ? 'ok' : provider.ok === false ? 'down' : 'unknown'
          return (
            <span
              key={provider.name}
              title={`${sourceLabel(provider.name)} — ${provider.note}${
                provider.latency_ms ? ` · ${provider.latency_ms}ms` : ''
              }`}
              className={`size-1.5 rounded-full ${
                state === 'ok'
                  ? 'bg-good'
                  : state === 'down'
                    ? 'bg-warn'
                    : provider.configured
                      ? 'bg-accent/50'
                      : 'bg-line-strong'
              }`}
            />
          )
        })}
      </div>
      <span className="hidden text-[11px] text-muted sm:inline">
        {live ? `${ready}/${providers.length} services reachable` : `${providers.length} free services`}
      </span>
    </div>
  )
}
