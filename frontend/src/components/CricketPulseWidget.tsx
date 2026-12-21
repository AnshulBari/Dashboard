import { useEffect, useRef, useState } from 'react'
import { ExternalLink, RefreshCw } from 'lucide-react'
import { CRICKET_PULSE_ORIGIN, LIVE_REFRESH_MS } from '@/lib/liveScores'
import { feedLoadedLabel, shouldRefreshFeed } from '@/lib/liveFeedStatus'

interface CricketPulseWidgetProps {
  compact?: boolean
}

export default function CricketPulseWidget({ compact = false }: CricketPulseWidgetProps) {
  const frameRef = useRef<HTMLIFrameElement>(null)
  const containerRef = useRef<HTMLDivElement>(null)
  const [height, setHeight] = useState(360)
  const [status, setStatus] = useState<'loading' | 'ready' | 'slow'>('loading')
  const [loadedAt, setLoadedAt] = useState<number | null>(null)
  const [now, setNow] = useState(Date.now)
  const refreshRef = useRef<() => void>(() => {})
  // Use the provider's maximum supported list size on every surface; the old
  // compact limit could omit ongoing matches. The provider controls selection.
  const source = `${CRICKET_PULSE_ORIGIN}/embed/live?theme=dark&limit=10`

  useEffect(() => {
    const frame = frameRef.current
    const container = containerRef.current
    if (!frame || !container) return

    let inView = false
    let hasLoaded = false
    let suspended = false
    let lastRequest = Date.now()
    let loadTimeout: ReturnType<typeof setTimeout> | undefined
    setStatus('loading')

    const watchLoad = () => {
      clearTimeout(loadTimeout)
      loadTimeout = setTimeout(() => setStatus('slow'), 20_000)
    }
    const loaded = () => {
      if (!hasLoaded) {
        const completedAt = Date.now()
        setLoadedAt(completedAt)
        setNow(completedAt)
      }
      hasLoaded = true
      clearTimeout(loadTimeout)
      setStatus('ready')
    }
    const frameLoaded = () => {
      // Even an iframe error document can emit load. Wait for the provider's
      // height message before treating the actual score widget as ready.
      if (!hasLoaded && inView && !suspended) watchLoad()
    }
    const reload = () => {
      lastRequest = Date.now()
      hasLoaded = false
      setStatus('loading')
      watchLoad()
      // Reuse the frame and its measured height so refreshes do not move the page.
      frame.src = source
    }
    const refreshIfDue = () => {
      if (shouldRefreshFeed(inView, document.visibilityState === 'visible', lastRequest, Date.now(), LIVE_REFRESH_MS)) reload()
    }
    const visibilityChanged = () => {
      if (document.visibilityState !== 'visible') {
        // The third-party frame has its own polling timers. Stopping only our
        // interval would leave those running in a hidden tab. Unload the frame,
        // keep its measured space, and resume through the official URL.
        suspended = true
        clearTimeout(loadTimeout)
        frame.src = 'about:blank'
      } else if (suspended) {
        suspended = false
        reload()
      } else {
        setNow(Date.now())
        refreshIfDue()
      }
    }
    const resize = (event: MessageEvent) => {
      if (event.origin !== CRICKET_PULSE_ORIGIN || event.source !== frame.contentWindow) return
      const data = event.data
      if (!data || data.type !== 'cpl-embed-height' || typeof data.height !== 'number') return
      if (Number.isFinite(data.height) && data.height >= 100 && data.height <= 4_000) {
        setHeight(Math.ceil(data.height))
        loaded()
      }
    }

    frame.addEventListener('load', frameLoaded)
    window.addEventListener('message', resize)
    document.addEventListener('visibilitychange', visibilityChanged)
    if (document.visibilityState !== 'visible') visibilityChanged()
    let observer: IntersectionObserver | undefined
    if ('IntersectionObserver' in window) {
      observer = new IntersectionObserver(([entry]) => {
        inView = entry.isIntersecting
        if (inView) {
          if (!hasLoaded && document.visibilityState === 'visible') watchLoad()
          refreshIfDue()
        } else {
          clearTimeout(loadTimeout)
        }
      })
      observer.observe(container)
    } else {
      inView = true
      watchLoad()
    }
    const interval = setInterval(refreshIfDue, LIVE_REFRESH_MS)
    const ageInterval = setInterval(() => {
      if (inView && document.visibilityState === 'visible') setNow(Date.now())
    }, 5_000)
    refreshRef.current = reload

    return () => {
      clearInterval(interval)
      clearInterval(ageInterval)
      clearTimeout(loadTimeout)
      observer?.disconnect()
      frame.removeEventListener('load', frameLoaded)
      window.removeEventListener('message', resize)
      document.removeEventListener('visibilitychange', visibilityChanged)
      refreshRef.current = () => {}
    }
  }, [source])

  return (
    <div ref={containerRef} className="cricket-pulse-widget">
      <div className="cricket-pulse-toolbar">
        <p className="cricket-pulse-caption">{feedLoadedLabel(loadedAt, now)}</p>
        <button type="button" className="cricket-pulse-refresh" onClick={() => refreshRef.current()} aria-label="Refresh live scores" title="Refresh live scores">
          <RefreshCw className="h-3.5 w-3.5" />
        </button>
        <a href={source} target="_blank" rel="noopener noreferrer" aria-label="Open live score feed in a new tab" title="Open score feed"><ExternalLink className="h-3.5 w-3.5" /></a>
      </div>
      <p className="cricket-pulse-caption cricket-pulse-status" role="status">
        {status === 'loading' ? 'All-match feed · Loading scores and fixtures…'
          : status === 'slow' ? 'The feed is taking longer to load. Try refresh or open it above.'
          : 'All-match feed · Checks every 65s while visible. Scores may be delayed.'}
      </p>
      <div className="cricket-pulse-frame-shell" role="region" tabIndex={0} aria-label="Live score feed. Scroll to view all matches and provider credits.">
        <iframe
          ref={frameRef}
          src={source}
          title="Cricket Pulse Live scores and fixtures"
          className={`cricket-pulse-frame${compact ? ' cricket-pulse-frame-compact' : ''}`}
          style={{ height }}
          loading="lazy"
          referrerPolicy="strict-origin-when-cross-origin"
        />
      </div>
      <p className="cricket-pulse-caption">Live cricket scores by <a href={CRICKET_PULSE_ORIGIN} target="_blank" rel="noopener noreferrer" className="underline underline-offset-2">Cricket Pulse Live</a>.</p>
    </div>
  )
}
