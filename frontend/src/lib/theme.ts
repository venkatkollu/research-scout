export type ThemePreference = 'light' | 'dark' | 'system'
export type ResolvedTheme = 'light' | 'dark'

const STORAGE_KEY = 'researcher-atlas:theme'
const DARK_QUERY = '(prefers-color-scheme: dark)'

export function readThemePreference(): ThemePreference {
  try {
    const saved = window.localStorage.getItem(STORAGE_KEY)
    if (saved === 'light' || saved === 'dark' || saved === 'system') return saved
  } catch {
    /* storage may be blocked; fall back to light */
  }
  return 'light'
}

export function resolveTheme(preference: ThemePreference): ResolvedTheme {
  if (preference === 'system') {
    return window.matchMedia?.(DARK_QUERY).matches ? 'dark' : 'light'
  }
  return preference
}

export function applyTheme(preference: ThemePreference): ResolvedTheme {
  const resolved = resolveTheme(preference)
  document.documentElement.dataset.theme = resolved
  document.documentElement.style.colorScheme = resolved
  return resolved
}

export function saveThemePreference(preference: ThemePreference): ResolvedTheme {
  try {
    window.localStorage.setItem(STORAGE_KEY, preference)
  } catch {
    /* still apply for this session */
  }
  return applyTheme(preference)
}

/** Apply the saved theme before the first render and follow system changes. */
export function initTheme(): () => void {
  applyTheme(readThemePreference())
  const media = window.matchMedia?.(DARK_QUERY)
  if (!media) return () => undefined
  const onChange = () => {
    if (readThemePreference() === 'system') applyTheme('system')
  }
  media.addEventListener('change', onChange)
  return () => media.removeEventListener('change', onChange)
}
