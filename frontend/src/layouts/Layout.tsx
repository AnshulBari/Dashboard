import { useEffect, useRef, useState } from 'react'
import { NavLink, Outlet, useLocation, useSearchParams } from 'react-router-dom'
import {
  BarChart3, LayoutDashboard, MapPin,
  Database, Home, MoreHorizontal, Radio, Shield, Swords, Trophy, Users, X,
} from 'lucide-react'
import GlobalSearch from '@/components/GlobalSearch'
import { useCatalogUpdates } from '@/hooks/useQueries'
import { MATCH_FORMATS as FORMATS } from '@/lib/matchFormats'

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

export default function Layout() {
  useCatalogUpdates()
  const [moreOpen, setMoreOpen] = useState(false)
  const moreButton = useRef<HTMLButtonElement>(null)
  const closeMoreButton = useRef<HTMLButtonElement>(null)
  const [searchParams, setSearchParams] = useSearchParams()
  const location = useLocation()
  const sectionPath = location.pathname.replace(/\/$/, '') || '/'
  const isLanding = location.pathname === '/'
  const isPlayerProfile = /^\/players\/[^/]+\/?$/.test(location.pathname)
  const isLivePage = sectionPath === '/live'
  const singleRowHeaderPage = ['/players', '/matches', '/live'].includes(sectionPath)
  const mobileFullHeaderPage = singleRowHeaderPage
  // Profiles use their format tag; Players and Matches filter below the title.
  // Other statistics pages retain the compact mobile format bar.
  const mobileFormatPage = !isPlayerProfile && !mobileFullHeaderPage && (
    /^\/(players|teams|venues)(\/[^/]+)?\/?$/.test(location.pathname)
    || sectionPath === '/matchups'
  )
  const moreActive = ['/teams', '/matchups', '/venues', '/rankings', '/coverage', '/competitions']
    .some(path => location.pathname.startsWith(path))
  const currentFormat = FORMATS.find(format => format.value.toLowerCase() === searchParams.get('format')?.toLowerCase())?.value || 'International'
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


  return (
    <div className={`app-shell crease-theme${isLanding ? '' : ' mobile-detail-page'}${mobileFormatPage ? ' mobile-format-page' : ''}${mobileFullHeaderPage ? ' mobile-full-header-page single-row-header-page' : ''}${isLivePage ? ' live-page' : ''}${isPlayerProfile ? ' player-profile-page' : ''}`}>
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

          <GlobalSearch format={currentFormat} />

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
          {mobileFormatPage && <NavLink to="/" className="mobile-format-home" aria-label="Crease home">
            <img src="/crease-ball.webp" alt="" width="32" height="32" decoding="async" />
          </NavLink>}
          <div className="context-route">
            <span className="signal-dot" />
            <span>{routeLabel}</span>
          </div>
          <div className="format-switch" role="group" aria-label="Match format filter">
            {FORMATS.map((format) => (
              <button
                key={format.value}
                type="button"
                onClick={() => setFormat(format.value)}
                aria-pressed={currentFormat === format.value}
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
          <Outlet context={{ format: currentFormat, setFormat }} />
          <footer className="hidden pt-6 text-right text-[10px] text-gray-500 lg:block">
            <a href="/photo-credits.html" className="underline underline-offset-2 hover:text-brand-300">Photo credits</a>
          </footer>
        </div>
      </main>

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
                  <a href="/photo-credits.html" onClick={() => setMoreOpen(false)}><Users size={18} />Photo credits</a>
                </nav>
                {!isPlayerProfile && !isLivePage && (
                  <>
                    <p className="mobile-more-label">Match format</p>
                    <div className="mobile-more-formats">
                      {FORMATS.map(format => (
                        <button key={format.value} onClick={() => { setFormat(format.value); setMoreOpen(false) }} aria-pressed={currentFormat === format.value}>
                          {format.label}
                        </button>
                      ))}
                    </div>
                  </>
                )}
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
    </div>
  )
}
