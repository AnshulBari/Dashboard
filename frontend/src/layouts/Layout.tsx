import { FormEvent, useEffect, useRef, useState } from 'react'
import { NavLink, Outlet, useLocation, useNavigate, useSearchParams } from 'react-router-dom'
import {
  BarChart3, LayoutDashboard, MapPin,
  Database, Home, MoreHorizontal, Radio, Search, Shield, Swords, Trophy, Users, X,
} from 'lucide-react'
import { competitionApi } from '@/lib/api'
import { useCatalogUpdates } from '@/hooks/useQueries'

const navItems = [
  { to: '/', label: 'Overview', icon: LayoutDashboard },
  { to: '/live', label: 'Live', icon: Radio, live: true },
  { to: '/matches', label: 'Matches', icon: Trophy },
  { to: '/players', label: 'Players', icon: Users },
  { to: '/teams', label: 'Teams', icon: Shield },
  { to: '/matchups', label: 'Matchups', icon: Swords },
  { to: '/venues', label: 'Venues', icon: MapPin },
  { to: '/rankings', label: 'Rankings', icon: BarChart3 },
]

const FORMATS = [
  { value: 'International', label: 'INTL' },
  { value: 'T20I', label: 'T20I' },
  { value: 'ODI', label: 'ODI' },
  { value: 'Test', label: 'TEST' },
  { value: 'T20', label: 'T20' },
]

export default function Layout() {
  useCatalogUpdates()
  const [query, setQuery] = useState('')
  const [searchPending, setSearchPending] = useState(false)
  const [moreOpen, setMoreOpen] = useState(false)
  const moreButton = useRef<HTMLButtonElement>(null)
  const closeMoreButton = useRef<HTMLButtonElement>(null)
  const [searchParams, setSearchParams] = useSearchParams()
  const navigate = useNavigate()
  const location = useLocation()
  const isLanding = location.pathname === '/'
  const moreActive = ['/teams', '/matchups', '/venues', '/rankings', '/coverage', '/competitions']
    .some(path => location.pathname.startsWith(path))
  const currentFormat = searchParams.get('format') || 'International'
  const routeLabel = location.pathname === '/'
    ? 'Overview'
    : location.pathname === '/coverage' ? 'Data coverage'
    : navItems.find((item) => item.to !== '/' && location.pathname.startsWith(item.to))?.label || 'Intelligence'

  useEffect(() => { setMoreOpen(false) }, [location.pathname, location.search])

  useEffect(() => {
    if (!moreOpen) return
    closeMoreButton.current?.focus()
    const dismiss = (event: KeyboardEvent) => {
      if (event.key === 'Escape') {
        setMoreOpen(false)
        moreButton.current?.focus()
      }
    }
    document.addEventListener('keydown', dismiss)
    return () => document.removeEventListener('keydown', dismiss)
  }, [moreOpen])

  const setFormat = (format: string) => {
    const params = new URLSearchParams(searchParams)
    if (format === 'International') params.delete('format')
    else params.set('format', format)
    setSearchParams(params)
  }

  const submitSearch = async (event: FormEvent) => {
    event.preventDefault()
    const term = query.trim()
    if (!term) return
    setSearchPending(true)
    try {
      const resolved = await competitionApi.resolve(term)
      if (resolved.match) {
        navigate(`/competitions/${resolved.match.id}?season=${resolved.match.season_id}`)
      } else {
        const params = new URLSearchParams()
        params.set('search', term)
        if (currentFormat !== 'International') params.set('format', currentFormat)
        navigate(`/players?${params.toString()}`)
      }
    } catch {
      const params = new URLSearchParams()
      params.set('search', term)
      if (currentFormat !== 'International') params.set('format', currentFormat)
      navigate(`/players?${params.toString()}`)
    } finally {
      setSearchPending(false)
    }
  }

  return (
    <div className={`app-shell crease-theme${isLanding ? '' : ' mobile-detail-page'}`}>
      <div className="stadium-backdrop" aria-hidden="true" />
      <header className="app-header">
        <div className="topbar">
          <NavLink to="/" className="brand-lockup" aria-label="Crease home">
            <span className="brand-mark">
              <img src="/crease-ball.webp" alt="" width="38" height="38" decoding="async" />
            </span>
            <span className="brand-copy">
              <span className="brand-name">CREASE</span>
              <span className="brand-subtitle">Cricket, clearly</span>
            </span>
          </NavLink>

          <form className="global-search" onSubmit={submitSearch} role="search">
            <Search className="h-4 w-4" />
            <input
              value={query}
              onChange={(event) => setQuery(event.target.value)}
              placeholder="Players or tournaments..."
              aria-label="Search players or tournaments"
              disabled={searchPending}
            />
            <kbd>Enter</kbd>
          </form>

          <nav className="desktop-nav" aria-label="Primary navigation">
            {navItems.map((item) => (
              <NavLink
                key={item.to}
                to={item.to}
                end={item.to === '/'}
                title={item.label}
                className={({ isActive }) => `nav-pill ${isActive ? 'nav-pill-active' : ''}`}
              >
                <item.icon />
                <span>{item.label}</span>
                {item.live && <i className="signal-dot" />}
              </NavLink>
            ))}
          </nav>

        </div>

        <div className="context-bar">
          <div className="context-route">
            <span className="signal-dot" />
            <span>{routeLabel}</span>
          </div>
          <div className="format-switch" aria-label="Match format filter">
            {FORMATS.map((format) => (
              <button
                key={format.value}
                onClick={() => setFormat(format.value)}
                className={currentFormat === format.value ? 'active' : ''}
                title={format.value === 'International' ? 'International: T20I + ODI + Test' : format.value}
              >
                {format.label}
              </button>
            ))}
          </div>
          <NavLink to="/coverage" className="coverage-link" aria-label="Data coverage and updates">
            <Database className="h-3.5 w-3.5" aria-hidden="true" />
            <span>Coverage & updates</span>
          </NavLink>
        </div>
      </header>

      <main className="app-main">
        <div className="content-frame">
          <Outlet context={{ format: currentFormat }} />
        </div>
      </main>

      {!isLanding && (
        <div className="mobile-page-navigation">
          {moreOpen && (
            <>
              <button className="mobile-more-backdrop" aria-label="Close more navigation" onClick={() => { setMoreOpen(false); moreButton.current?.focus() }} />
              <section id="mobile-more-menu" className="mobile-more-menu" aria-label="More navigation options">
                <div className="mobile-more-heading">
                  <h2>Explore Crease</h2>
                  <button ref={closeMoreButton} type="button" aria-label="Close more navigation" onClick={() => { setMoreOpen(false); moreButton.current?.focus() }}><X size={18} /></button>
                </div>
                <nav aria-label="More destinations" className="mobile-more-links">
                  {navItems.filter(item => ['/teams', '/matchups', '/venues', '/rankings'].includes(item.to)).map(item => (
                    <NavLink key={item.to} to={item.to} onClick={() => setMoreOpen(false)} className={({ isActive }) => isActive ? 'active' : ''}>
                      <item.icon size={18} />{item.label}
                    </NavLink>
                  ))}
                  <NavLink to="/coverage" onClick={() => setMoreOpen(false)}><Database size={18} />Data coverage</NavLink>
                </nav>
                <p className="mobile-more-label">Match format</p>
                <div className="mobile-more-formats">
                  {FORMATS.map(format => (
                    <button key={format.value} onClick={() => { setFormat(format.value); setMoreOpen(false) }} aria-pressed={currentFormat === format.value}>
                      {format.label}
                    </button>
                  ))}
                </div>
              </section>
            </>
          )}
          <nav className="mobile-bottom-nav" aria-label="Mobile primary navigation">
            <NavLink to="/" end><Home /><span>Home</span></NavLink>
            <NavLink to="/live"><Radio /><span>Live</span></NavLink>
            <NavLink to="/matches"><Trophy /><span>Matches</span></NavLink>
            <NavLink to="/players"><Users /><span>Players</span></NavLink>
            <button ref={moreButton} type="button" className={moreOpen || moreActive ? 'active' : ''} aria-expanded={moreOpen} aria-controls="mobile-more-menu" onClick={() => setMoreOpen(open => !open)}>
              <MoreHorizontal /><span>More</span>
            </button>
          </nav>
        </div>
      )}
    </div>
  )
}
