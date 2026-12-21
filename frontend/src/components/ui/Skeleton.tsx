export function Skeleton({ className = '' }: { className?: string }) {
  return <div className={`skeleton ${className}`} />
}

export function SkeletonCard() {
  return (
    <div className="card p-4 space-y-3">
      <Skeleton className="h-4 w-1/3" />
      <Skeleton className="h-8 w-1/2" />
      <Skeleton className="h-3 w-2/3" />
    </div>
  )
}

export function SkeletonStat() {
  return (
    <div className="card p-4 text-center space-y-2">
      <Skeleton className="h-8 w-16 mx-auto" />
      <Skeleton className="h-3 w-20 mx-auto" />
    </div>
  )
}

export function SkeletonMatch() {
  return (
    <div className="match-card space-y-3">
      <div className="flex justify-between">
        <Skeleton className="h-4 w-24" />
        <Skeleton className="h-4 w-16" />
      </div>
      <Skeleton className="h-6 w-3/4" />
      <Skeleton className="h-3 w-1/2" />
    </div>
  )
}

export function SkeletonTable({ rows = 5, columns = 5, nameColumns = 1, framed = true }: {
  rows?: number
  columns?: number
  nameColumns?: number
  framed?: boolean
}) {
  const template = Array.from({ length: columns }, (_, column) =>
    column < nameColumns ? 'minmax(0, 2fr)' : 'minmax(0, 1fr)',
  ).join(' ')
  return (
    <div className={`skeleton-table w-full overflow-hidden ${framed ? 'card' : ''}`} role="status" aria-label="Loading table">
      {Array.from({ length: rows + 1 }).map((_, row) => (
        <div key={row} aria-hidden="true" className="skeleton-table-row grid w-full items-center gap-4 border-b border-white/[.06] px-4"
          style={{ gridTemplateColumns: template, minHeight: row === 0 ? 48 : 64 }}>
          {Array.from({ length: columns }).map((_, column) => (
            <Skeleton key={column} className={row === 0 ? 'h-3 w-full' : 'h-4 w-full'} />
          ))}
        </div>
      ))}
    </div>
  )
}
