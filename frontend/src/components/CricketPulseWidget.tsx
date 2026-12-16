import { useEffect, useRef, useState } from 'react'
import { ExternalLink, RefreshCw } from 'lucide-react'
import { CRICKET_PULSE_ORIGIN, LIVE_REFRESH_MS } from '@/lib/liveScores'

interface CricketPulseWidgetProps {
  compact?: boolean
}

export default function CricketPulseWidget({ compact = false }: CricketPulseWidgetProps) {
  const frameRef = useRef<HTMLIFrameElement>(null)
  const containerRef = useRef<HTMLDivElement>(null)
  const [height, setHeight] = useState(360)
  const [status, setStatus] = useState<'loading' | 'ready' | 'slow'>('loading')
  const refreshRef = useRef<() => void>(() => {})
  // Use the provider's maximum supported list size on every surface; the old
  // compact limit could omit ongoing matches. The provider controls selection.
  const source = `${CRICKET_PULSE_ORIGIN}/embed/live?theme=light&limit=10`

  useEffect(() => {
    const frame = frameRef.current
    const container = containerRef.current
    if (!frame || !container) return

    let inView = false
    let hasLoaded = false
    let lastRequest = Date.now()
    let loadTimeout: ReturnType<typeof setTimeout> | undefined
    setStatus('loading')

    const watchLoad = () => {
      clearTimeout(loadTimeout)
      loadTimeout = setTimeout(() => setStatus('slow'), 20_000)
    }
    const loaded = () => {
      hasLoaded = true
      clearTimeout(loadTimeout)
      setStatus('ready')
    }
    const frameLoaded = () => {
      // Even an iframe error document can emit load. Wait for the provider's
      // height message before treating the actual score widget as ready.
      if (!hasLoaded && inView) watchLoad()
    }
    const reload = () => {
      lastRequest = Date.now()
      hasLoaded = false
      watchLoad()
      // Reuse the frame and its measured height so refreshes do not move the page.
      frame.src = source
    }
    const refreshIfDue = () => {
      if (inView && document.visibilityState === 'visible' && Date.now() - lastRequest >= LIVE_REFRESH_MS) reload()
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
    document.addEventListener('visibilitychange', refreshIfDue)
    let observer: IntersectionObserver | undefined
    if ('IntersectionObserver' in window) {
      observer = new IntersectionObserver(([entry]) => {
        inView = entry.isIntersecting
        if (inView) {
          if (!hasLoaded) watchLoad()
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
    refreshRef.current = reload

    return () => {
      clearInterval(interval)
      clearTimeout(loadTimeout)
      observer?.disconnect()
      frame.removeEventListener('load', frameLoaded)
      window.removeEventListener('message', resize)
      document.removeEventListener('visibilitychange', refreshIfDue)
      refreshRef.current = () => {}
    }
  }, [source])

  return (
    <div ref={containerRef} className="cricket-pulse-widget">
      <div className="cricket-pulse-toolbar">
        <p className="cricket-pulse-caption">All-match feed · Refreshes every 65 seconds</p>
        <button type="button" className="cricket-pulse-refresh" onClick={() => refreshRef.current()} aria-label="Refresh live scores" title="Refresh live scores">
          <RefreshCw className="h-3.5 w-3.5" />
        </button>
        <a href={source} target="_blank" rel="noopener noreferrer" aria-label="Open live score feed in a new tab" title="Open score feed"><ExternalLink className="h-3.5 w-3.5" /></a>
      </div>
      {status === 'loading' && <p className="cricket-pulse-caption" role="status">Loading scores and fixtures…</p>}
      {status === 'slow' && (
        <p className="cricket-pulse-caption" role="status">
          The score feed is taking longer to load. Try refresh or open the score feed above.
        </p>
      )}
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
  )
}
