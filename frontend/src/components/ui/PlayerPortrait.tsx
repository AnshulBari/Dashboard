import { useState } from 'react'
import { DEFAULT_PLAYER_PORTRAIT, playerInitials, portraitImageProps } from '@/lib/playerPortraits'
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

export default function PlayerPortrait({ name, fullName, imageUrl, size = 'md', className = '', showStatus = false }: PlayerPortraitProps) {
  const label = fullName || name || 'Unknown player'
  const [failedSource, setFailedSource] = useState<string | null>(null)
  // A missing or failed photo is a designed initials avatar, with no extra
  // network request for a generic silhouette on every card.
  const src = imageUrl && imageUrl !== DEFAULT_PLAYER_PORTRAIT && imageUrl !== failedSource ? imageUrl : null
  const featured = size === 'hero' || size === 'spotlight'
  const classes = `player-portrait ${PORTRAIT_SIZE_CLASS[size]} ${!src ? 'player-portrait-fallback' : ''} ${className}`.trim()

  return (
    <span className={classes} style={{ aspectRatio: '1 / 1' }} title={!src ? `Profile photo unavailable for ${label}` : label} aria-label={label} role="img">
      {src ? (
        <img
          {...portraitImageProps(src, size)}
          alt=""
          loading={featured ? 'eager' : 'lazy'}
          decoding="async"
          {...{ fetchpriority: featured ? 'high' : 'auto' }}
          style={{ objectFit: featured ? 'contain' : 'cover', objectPosition: '50% 20%' }}
          draggable={false}
          onError={() => setFailedSource(src)}
        />
      ) : <span aria-hidden="true">{playerInitials(label)}</span>}
      {showStatus && <i aria-hidden="true" />}
    </span>
  )
}
