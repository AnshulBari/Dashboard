export function Skeleton({ className = '' }: { className?: string }) {
  return <div className={`skeleton ${className}`} aria-hidden="true" />
}

export function SkeletonCard() {
  return (
    <div className="card p-4 space-y-3" aria-hidden="true">
      <Skeleton className="h-4 w-1/3" />
      <Skeleton className="h-8 w-1/2" />
      <Skeleton className="h-3 w-2/3" />
    </div>
  )
}

export function SkeletonStat() {
  return (
    <div className="card p-4 text-center space-y-2" aria-hidden="true">
      <Skeleton className="h-8 w-16 mx-auto" />
      <Skeleton className="h-3 w-20 mx-auto" />
    </div>
  )
}

export function SkeletonMatch() {
  return (
    <div className="match-card space-y-3" aria-hidden="true">
      <div className="flex justify-between">
        <Skeleton className="h-4 w-24" />
        <Skeleton className="h-4 w-16" />
      </div>
      {[0, 1].map(row => <div key={row} className="flex items-center gap-2"><Skeleton className="h-6 w-6 shrink-0 rounded-full" /><Skeleton className="h-4 flex-1" /><Skeleton className="h-4 w-12 shrink-0" /></div>)}
      <div className="border-t border-white/[.06] pt-3"><Skeleton className="h-3 w-3/4" /></div>
    </div>
  )
}

export function SkeletonTable({ rows = 5, columns = 4 }: { rows?: number; columns?: number }) {
  return (
    <div className="card p-4 space-y-3" role="status">
      <span className="sr-only">Loading table…</span>
      {Array.from({ length: rows }).map((_, i) => (
        <div key={i} className="grid min-h-[44px] items-center gap-4" style={{ gridTemplateColumns: `repeat(${columns}, minmax(0, 1fr))` }}>
          {Array.from({ length: columns }).map((_, column) => <Skeleton key={column} className="h-4 w-full" />)}
        </div>
      ))}
    </div>
  )
}
