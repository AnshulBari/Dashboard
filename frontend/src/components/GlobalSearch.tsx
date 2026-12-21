import { useEffect, useId, useRef, useState, type FormEvent, type KeyboardEvent } from 'react'
import { useLocation, useNavigate } from 'react-router-dom'
import { useQuery } from '@tanstack/react-query'
import { ArrowUpRight, Loader2, Search, Trophy, UserRound } from 'lucide-react'
import { competitionApi, searchApi, type SearchSuggestion } from '@/lib/api'

export default function GlobalSearch({ format }: { format: string }) {
  const [query, setQuery] = useState('')
  const [debounced, setDebounced] = useState('')
  const [open, setOpen] = useState(false)
  const [active, setActive] = useState(-1)
  const [submitting, setSubmitting] = useState(false)
  const form = useRef<HTMLFormElement>(null)
  const input = useRef<HTMLInputElement>(null)
  const submission = useRef(0)
  const navigate = useNavigate()
  const location = useLocation()
  const listId = useId()
  const term = query.trim()
  const expanded = open && term.length >= 2

  useEffect(() => {
    const focusSearch = (event: globalThis.KeyboardEvent) => {
      const editable = event.target instanceof HTMLElement && Boolean(event.target.closest('input, textarea, select, [contenteditable]:not([contenteditable="false"])'))
      if (editable || event.defaultPrevented || event.isComposing || event.repeat || event.altKey) return
      const shortcut = event.key === '/' && !event.ctrlKey && !event.metaKey
        || event.key.toLowerCase() === 'k' && (event.ctrlKey || event.metaKey) && !event.shiftKey
      // Reading pages can hide the header on phones. Do not intercept browser
      // shortcuts when its search input is not actually visible.
      if (!shortcut || !input.current?.getClientRects().length) return
      event.preventDefault()
      input.current.focus()
      input.current.select()
    }
    document.addEventListener('keydown', focusSearch)
    return () => document.removeEventListener('keydown', focusSearch)
  }, [])

  useEffect(() => {
    const timeout = window.setTimeout(() => setDebounced(term), 220)
    return () => window.clearTimeout(timeout)
  }, [term])

  useEffect(() => {
    setOpen(false)
    setActive(-1)
    submission.current += 1
    setSubmitting(false)
  }, [location.pathname, location.search])

  useEffect(() => {
    const dismiss = (event: PointerEvent) => {
      if (!form.current?.contains(event.target as Node)) setOpen(false)
    }
    document.addEventListener('pointerdown', dismiss)
    return () => document.removeEventListener('pointerdown', dismiss)
  }, [])

  const suggestions = useQuery({
    queryKey: ['search', 'suggestions', debounced, format],
    queryFn: ({ signal }) => searchApi.suggestions(debounced, format, signal),
    enabled: expanded && debounced.length >= 2 && term === debounced,
    staleTime: 5 * 60 * 1000,
    retry: 1,
  })
  const current = term === debounced
  const results = current ? suggestions.data?.suggestions || [] : []
  const loading = !current || suggestions.isFetching

  useEffect(() => { setActive(-1) }, [query, format])
  useEffect(() => {
    if (active >= 0) document.getElementById(`${listId}-${active}`)?.scrollIntoView({ block: 'nearest' })
  }, [active, listId])

  const select = (item: SearchSuggestion) => {
    submission.current += 1
    setOpen(false)
    setActive(-1)
    setQuery(item.label)
    input.current?.blur()
    navigate(item.href)
  }

  const searchAll = async () => {
    if (!term || submitting) return
    const token = ++submission.current
    setSubmitting(true)
    setOpen(false)
    const playerResults = () => {
      const params = new URLSearchParams({ search: term })
      if (format !== 'International') params.set('format', format)
      navigate(`/players?${params}`)
    }
    try {
      const resolved = await competitionApi.resolve(term)
      if (token !== submission.current) return
      input.current?.blur()
      if (resolved.match) navigate(`/competitions/${resolved.match.id}?season=${resolved.match.season_id}`)
      else playerResults()
    } catch {
      if (token === submission.current) playerResults()
    } finally {
      if (token === submission.current) setSubmitting(false)
    }
  }

  const submit = (event: FormEvent) => {
    event.preventDefault()
    if (expanded && active >= 0 && results[active]) select(results[active])
    else void searchAll()
  }
  const onKeyDown = (event: KeyboardEvent<HTMLInputElement>) => {
    if (event.nativeEvent.isComposing) return
    if (event.key === 'Escape') {
      event.preventDefault()
      setOpen(false)
      setActive(-1)
    } else if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
      event.preventDefault()
      setOpen(true)
      if (results.length) setActive(index => event.key === 'ArrowDown'
        ? (index + 1) % results.length
        : (index < 0 ? results.length - 1 : (index - 1 + results.length) % results.length))
    }
  }

  return (
    <form ref={form} className="global-search search-autocomplete" onSubmit={submit} role="search"
      onBlur={event => { if (!event.currentTarget.contains(event.relatedTarget as Node)) setOpen(false) }}>
      <Search className="h-4 w-4 shrink-0" aria-hidden="true" />
      <input ref={input} value={query} maxLength={100} autoComplete="off" spellCheck={false} aria-keyshortcuts="/ Control+k Meta+k"
        placeholder="Players or tournaments..." aria-label="Search players or tournaments"
        role="combobox" aria-autocomplete="list" aria-expanded={expanded} aria-controls={listId}
        aria-activedescendant={expanded && active >= 0 && results[active] ? `${listId}-${active}` : undefined}
        onChange={event => { submission.current += 1; setSubmitting(false); setQuery(event.target.value); setOpen(true) }}
        onFocus={() => setOpen(true)} onClick={() => setOpen(true)} onKeyDown={onKeyDown} />
      {submitting ? <Loader2 className="h-3.5 w-3.5 shrink-0 animate-spin" aria-label="Searching" /> : <kbd title="Focus search with / or Ctrl/⌘ K">/</kbd>}
      {expanded && (
        <div className="search-suggestions">
          <p className="search-suggestions-label">Players & tournaments</p>
          <ul id={listId} role="listbox" aria-label="Search suggestions" aria-busy={loading}>
            {results.map((item, index) => (
              <li key={`${item.kind}-${item.id}-${item.href}`} role="presentation">
                <button type="button" role="option" id={`${listId}-${index}`} aria-selected={active === index}
                  tabIndex={-1} className="search-suggestion" onMouseDown={event => event.preventDefault()}
                  onMouseEnter={() => setActive(index)} onClick={() => select(item)}>
                  <span className={`search-suggestion-icon search-suggestion-${item.kind}`} aria-hidden="true">
                    {item.kind === 'competition' ? <Trophy size={17} /> : <UserRound size={17} />}
                  </span>
                  <span className="search-suggestion-copy"><strong>{item.label}</strong><small>{item.subtitle}</small></span>
                  <ArrowUpRight className="search-suggestion-arrow" size={13} aria-hidden="true" />
                </button>
              </li>
            ))}
          </ul>
          {loading && !results.length && <p className="search-suggestions-status" role="status">Finding suggestions…</p>}
          {!loading && !results.length && <p className="search-suggestions-status" role="status">
            {suggestions.isError ? 'Suggestions are unavailable. Press Enter to search.' : 'No matching players or tournaments.'}
          </p>}
          <button className="search-all-results" type="button"
            onMouseDown={event => event.preventDefault()} onClick={() => void searchAll()}>
            Search for “{term}” <ArrowUpRight size={13} aria-hidden="true" />
          </button>
        </div>
      )}
    </form>
  )
}
