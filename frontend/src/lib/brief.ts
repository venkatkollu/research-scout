import type { PaperPosition, Researcher } from '../types'
import { EMAIL_SOURCE_LABELS, ordinal, splitList } from './format'

/** The invitation template is edited in the drawer and kept across sessions. */
export const TEMPLATE_STORAGE_KEY = 'researcher-atlas:invitation-template'

export const DEFAULT_TEMPLATE = `Subject: Invitation to submit to [Journal name] — your work on {field}

Dear {name},

I came across your paper "{lead_paper}" and your wider body of work ({papers_phrase}, {citations} citations, {years}) — {position_phrase} — and wanted to reach out personally.

Your research on {topics} at {institution}, {country} is exactly the kind of work our readers follow, and we would be glad to invite you to submit a manuscript to [Journal name].

You can review the submission guidelines here: [submission link]. I would be happy to answer any questions.

Best regards,
[Your name]
[Journal name]`

/** Every placeholder the renderer resolves; unknown {tags} stay as typed. */
export const TEMPLATE_PLACEHOLDERS = [
  'name',
  'first_name',
  'email',
  'institution',
  'country',
  'field',
  'topics',
  'lead_paper',
  'papers',
  'papers_phrase',
  'citations',
  'years',
  'position_phrase',
  'position_summary',
  'venue',
  'venues',
  'journals',
  'preprints',
  'orcid',
  'profile_url',
] as const

const plural = (count: number, noun: string): string =>
  `${count} ${noun}${count === 1 ? '' : 's'}`

/** "first author on 4 papers, last author on 1 paper, corresponding author on 2 papers". */
export function positionPhrase(person: Researcher): string {
  const first = person.first_author_papers ?? 0
  const last = person.last_author_papers ?? 0
  const corresponding = person.corresponding_papers ?? 0
  const parts: string[] = []
  if (first) parts.push(`first author on ${plural(first, 'paper')}`)
  if (last) parts.push(`last author on ${plural(last, 'paper')}`)
  if (corresponding) parts.push(`corresponding author on ${plural(corresponding, 'paper')}`)
  if (!parts.length) return `author on ${plural(person.paper_count, 'paper')}`
  return parts.join(', ')
}

export const paperList = (person: Researcher): PaperPosition[] => person._paper_positions ?? []

/** Every template variable for one researcher, resolved from evidenced fields only. */
export function briefFields(person: Researcher): Record<string, string> {
  const positions = paperList(person)
  const titleFallback = splitList(person.paper_titles, '|')
  const leadPaper = positions[0]?.title ?? titleFallback[0] ?? ''
  const topics = splitList(person.topics, ';')
  const years =
    person.first_year && person.last_year ? `${person.first_year}–${person.last_year}` : ''

  return {
    name: person.full_name,
    first_name: person.full_name.split(/\s+/)[0] ?? person.full_name,
    email: person.email_public,
    email_source: person.email_source
      ? EMAIL_SOURCE_LABELS[person.email_source] ?? person.email_source
      : '',
    institution: person.institution,
    department: person.department,
    city: person.city,
    country: person.country,
    country_code: person.country_code,
    orcid: person.orcid,
    profile_url: person.profile_url,
    field: person.primary_topic,
    topics: topics.join(', '),
    venue: person.primary_venue,
    venues: person.top_venues,
    journals: String(person.n_journal ?? 0),
    preprints: String(person.n_preprint ?? 0),
    papers: String(person.paper_count),
    papers_phrase: plural(person.paper_count, 'paper'),
    citations: String(person.citation_count),
    years,
    coauthors: String(person.co_author_count ?? 0),
    first_author_papers: String(person.first_author_papers ?? 0),
    last_author_papers: String(person.last_author_papers ?? 0),
    corresponding_papers: String(person.corresponding_papers ?? 0),
    position_summary: person.author_position_summary ?? '',
    position_phrase: positionPhrase(person),
    author_positions: positions
      .map(
        (item, index) =>
          `${index + 1}. "${item.title}" (${item.year || 'n.d.'}${
            item.venue ? `, ${item.venue}` : ''
          }) — ${ordinal(item.position)} author of ${item.total_authors}${
            item.corresponding ? ', corresponding' : ''
          }`,
      )
      .join('\n'),
    paper_titles: titleFallback.join(' | '),
    lead_paper: leadPaper,
  }
}

/** Fill {placeholders}; unknown tags stay visible so custom ones are obvious. */
export const renderTemplate = (template: string, fields: Record<string, string>): string =>
  template.replace(/\{(\w+)\}/g, (match, key: string) => (key in fields ? fields[key] : match))

/** The structured detail block: everything an LLM needs to draft the email. */
export function llmBrief(person: Researcher): string {
  const fields = briefFields(person)
  const positions = paperList(person)
  const lines: string[] = [
    'OUTREACH BRIEF — details for generating a tailored invitation email',
    '',
    'IDENTITY',
    `  Name: ${fields.name}`,
    `  Email: ${fields.email || '— none published —'}`,
    `  Email source: ${fields.email_source || '—'}`,
    `  Institution: ${fields.institution || '—'}${fields.department ? ` · ${fields.department}` : ''}`,
    `  Location: ${[fields.city, fields.country].filter(Boolean).join(', ') || '—'}`,
    `  ORCID: ${fields.orcid || '—'}`,
    `  Profile: ${fields.profile_url || '—'}`,
    '',
    'FIELD & VENUE SCOPE',
    `  Field: ${fields.field || '—'}`,
    `  Topics: ${fields.topics || '—'}`,
    `  Main venue: ${fields.venue || '—'}`,
    `  Top venues: ${fields.venues || '—'}`,
    `  Journal papers: ${fields.journals} · preprints: ${fields.preprints} · diamond: ${
      person.n_diamond_venue ?? 0
    }`,
    '',
    'AUTHORSHIP & OUTPUT',
    `  Papers in run: ${fields.papers} · citations: ${fields.citations} · years: ${
      fields.years || '—'
    } · co-authors: ${fields.coauthors}`,
    `  Position distribution: ${fields.position_summary || '—'}`,
    `  ${positionPhrase(person)}`,
  ]

  if (positions.length) {
    lines.push('  Publications (most cited first):')
    positions.forEach((item, index) => {
      const doi = item.doi ? ` · doi ${item.doi}` : ''
      lines.push(
        `    ${index + 1}. "${item.title}" (${item.year || 'n.d.'}${
          item.venue ? `, ${item.venue}` : ''
        }) — ${ordinal(item.position)} author of ${item.total_authors}${
          item.corresponding ? ', corresponding' : ''
        } · ${item.citations} citations${doi}`,
      )
    })
  } else if (fields.paper_titles) {
    lines.push('  Publications (most cited first):')
    splitList(fields.paper_titles, '|').forEach((title, index) => {
      lines.push(`    ${index + 1}. ${title}`)
    })
  }

  lines.push(
    '',
    'EVIDENCE',
    `  Identity confidence: ${person.identity_confidence ?? '—'} · country confidence: ${
      person.country_confidence ?? '—'
    } (${person.country_source || '—'})`,
    `  Email provenance: ${fields.email_source || '—'}`,
    `  Sources: ${splitList(person.sources, ';').join(', ') || '—'}`,
  )
  return lines.join('\n')
}

/** The same brief as JSON, ready to paste straight into an LLM call. */
export function briefJson(person: Researcher): string {
  const positions = paperList(person)
  const payload = {
    identity: {
      name: person.full_name,
      email: person.email_public || null,
      email_source: person.email_source || null,
      institution: person.institution || null,
      department: person.department || null,
      city: person.city || null,
      country: person.country || null,
      country_code: person.country_code || null,
      orcid: person.orcid || null,
      profile_url: person.profile_url || null,
    },
    field: {
      primary: person.primary_topic || null,
      topics: splitList(person.topics, ';'),
    },
    scope: {
      main_venue: person.primary_venue || null,
      top_venues: splitList(person.top_venues, '|'),
      journal_papers: person.n_journal ?? 0,
      preprint_papers: person.n_preprint ?? 0,
      diamond_papers: person.n_diamond_venue ?? 0,
    },
    authorship: {
      summary: person.author_position_summary || null,
      first_author_papers: person.first_author_papers ?? 0,
      last_author_papers: person.last_author_papers ?? 0,
      corresponding_papers: person.corresponding_papers ?? 0,
      phrase: positionPhrase(person),
    },
    output: {
      papers: person.paper_count,
      citations: person.citation_count,
      first_year: person.first_year || null,
      last_year: person.last_year || null,
      co_authors: person.co_author_count ?? 0,
    },
    publications: positions.map((item) => ({
      title: item.title,
      year: item.year || null,
      venue: item.venue || null,
      venue_type: item.venue_type || null,
      position: item.position,
      total_authors: item.total_authors,
      corresponding: item.corresponding,
      citations: item.citations,
      doi: item.doi || null,
    })),
    evidence: {
      identity_confidence: person.identity_confidence ?? null,
      country_confidence: person.country_confidence ?? null,
      country_source: person.country_source || null,
      sources: splitList(person.sources, ';'),
    },
  }
  return JSON.stringify(payload, null, 2)
}

export const loadTemplate = (): string => {
  try {
    return window.localStorage.getItem(TEMPLATE_STORAGE_KEY) || DEFAULT_TEMPLATE
  } catch {
    return DEFAULT_TEMPLATE
  }
}

export const saveTemplate = (value: string): void => {
  try {
    window.localStorage.setItem(TEMPLATE_STORAGE_KEY, value)
  } catch {
    /* private mode — the template still works for this session */
  }
}

export const copyText = async (value: string): Promise<boolean> => {
  try {
    await navigator.clipboard.writeText(value)
    return true
  } catch {
    return false
  }
}
