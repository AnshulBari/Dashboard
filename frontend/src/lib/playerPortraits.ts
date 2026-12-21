export type PortraitSize = 'xs' | 'sm' | 'md' | 'hero' | 'spotlight'

export const DEFAULT_PLAYER_PORTRAIT = '/assets/players/default-player.svg'

const DISPLAY: Record<PortraitSize, { widths: number[]; sizes: string; width: number }> = {
  xs: { widths: [24, 48], sizes: '24px', width: 24 },
  sm: { widths: [40, 80], sizes: '40px', width: 40 },
  md: { widths: [48, 96], sizes: '48px', width: 48 },
  hero: { widths: [80, 112, 160, 224], sizes: '(min-width: 640px) 112px, 80px', width: 112 },
  spotlight: {
    widths: [112, 208, 416],
    sizes: '(max-width: 767px) 104px, (max-width: 1023px) and (orientation: landscape) and (max-height: 500px) 104px, 208px',
    width: 208,
  },
}

export function playerInitials(value?: string | null): string {
  const name = value?.trim() || ''
  if (!name || name === 'Unknown player') return '?'
  const words = name.split(/\s+/)
  if (words.length > 1) return words.slice(0, 2).map(word => Array.from(word)[0]).join('').toUpperCase()
  return Array.from(name).slice(0, 2).join('').toUpperCase()
}

export function portraitImageProps(source: string, size: PortraitSize) {
  const display = DISPLAY[size]
  const optimized = /^\/assets\/players\/optimized\/v1\/[a-z0-9-]+-\d+\.webp$/.test(source)
  const variant = (width: number) => source.replace(/-\d+\.webp$/, `-${width}.webp`)
  return {
    src: optimized ? variant(display.widths[0]) : source,
    srcSet: optimized ? display.widths.map(width => `${variant(width)} ${width}w`).join(', ') : undefined,
    sizes: optimized ? display.sizes : undefined,
    width: display.width,
    height: display.width,
  }
}
