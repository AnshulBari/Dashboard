import { useEffect, useRef, useState } from 'react'
import { NavLink, Outlet, useLocation, useSearchParams } from 'react-router-dom'
import {
  BarChart3, LayoutDashboard, MapPin,
  Database, Home, MoreHorizontal, Radio, Shield, Swords, Trophy, Users, X,
} from 'lucide-react'
import GlobalSearch from '@/components/GlobalSearch'
import { useCatalogUpdates } from '@/hooks/useQueries'
import { formatParams, hasFormatFilter, pageFormat, type CricketFormat } from '@/lib/formats'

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
  const isLanding = location.pathname === '/'
  const moreActive = ['/teams', '/matchups', '/venues', '/rankings', '/coverage', '/competitions']
    .some(path => location.pathname.startsWith(path))
  const currentFormat = pageFormat(location.pathname, searchParams.get('format'))
  const formatFilter = hasFormatFilter(location.pathname)

  useEffect(() => {
    const canonical = formatParams(searchParams, currentFormat)
    if (canonical.toString() !== searchParams.toString()) setSearchParams(canonical, { replace: true })
  }, [currentFormat, searchParams, setSearchParams])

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

  const setFormat = (format: CricketFormat) => setSearchParams(formatParams(searchParams, format))


  return (
    <div className={`app-shell crease-theme${isLanding ? ' landing-page' : ' mobile-detail-page'}`}>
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
                aria-label={item.label}
                className={({ isActive }) => `nav-pill ${isActive ? 'nav-pill-active' : ''}`}
              >
                <item.icon />
                <span>{item.label}</span>
                {item.live && <i className="signal-dot" />}
              </NavLink>
            ))}
          </nav>

        </div>

      </header>

      <main className="app-main">
        <div className="content-frame">
          <Outlet context={{ format: currentFormat, setFormat, formatFilter }} />
          <footer className="site-footer">
            <p><strong>Cricket, clearly.</strong> Form, matchups and conditions across Full Member internationals, plus IPL.</p>
            <nav aria-label="About Crease">
              <NavLink to="/coverage">Coverage & data freshness</NavLink>
              <NavLink to="/methodology">Impact & momentum explained</NavLink>
              <a href="/photo-credits.html">Photo credits</a>
            </nav>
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
                <NavLink to="/methodology" onClick={() => setMoreOpen(false)} className="btn-ghost">How the metrics work</NavLink>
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
