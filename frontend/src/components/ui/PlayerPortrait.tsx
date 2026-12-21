import { useEffect, useMemo, useState } from 'react'
import { DEFAULT_PLAYER_PORTRAIT, portraitImageProps } from '@/lib/playerPortraits'
import type { PortraitSize } from '@/lib/playerPortraits'

const PORTRAIT_SIZE_CLASS: Record<PortraitSize, string> = {
  xs: 'player-portrait-xs',
  sm: 'player-portrait-sm',
  md: 'player-portrait-md',
  hero: 'player-portrait-hero',
  spotlight: 'player-portrait-spotlight',
}

interface PlayerPortraitProps {
  name: string | null | undefined
  fullName?: string | null
  imageUrl?: string | null
  size?: PortraitSize
  className?: string
  showStatus?: boolean
}

function initials(name: string) {
  const words = name.trim().split(/\s+/).filter(Boolean)
  if (words.length > 1) return words.slice(0, 2).map((word) => word[0]).join('').toUpperCase()
  return name.slice(0, 2).toUpperCase() || '?'
}

export default function PlayerPortrait({ name, fullName, imageUrl, size = 'md', className = '', showStatus = false }: PlayerPortraitProps) {
  const label = fullName || name || 'Unknown player'
  const sources = useMemo(
    () => Array.from(new Set([imageUrl, DEFAULT_PLAYER_PORTRAIT].filter((value): value is string => Boolean(value)))),
    [imageUrl],
  )
  const sourceKey = sources.join('|')
  const [failedSources, setFailedSources] = useState<string[]>([])

  useEffect(() => setFailedSources([]), [sourceKey])

  const src = sources.find((source) => !failedSources.includes(source))
  const classes = `player-portrait ${PORTRAIT_SIZE_CLASS[size]} ${!src || src === DEFAULT_PLAYER_PORTRAIT ? 'player-portrait-fallback' : ''} ${className}`.trim()

  return (
    <span className={classes} title={!src || src === DEFAULT_PLAYER_PORTRAIT ? `Profile photo unavailable for ${label}` : label} aria-label={label}>
      {src ? (
        <img
          {...portraitImageProps(src, size)}
          alt={label}
          loading={size === 'hero' || size === 'spotlight' ? 'eager' : 'lazy'}
          decoding="async"
          {...{ fetchpriority: size === 'hero' || size === 'spotlight' ? 'high' : 'auto' }}
          draggable={false}
          onError={() => setFailedSources((failed) => failed.includes(src) ? failed : [...failed, src])}
        />
      ) : <span>{initials(label)}</span>}
      {showStatus && <i aria-hidden="true" />}
    </span>
  )
}
