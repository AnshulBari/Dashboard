import type { ReactNode } from 'react'
import FormatFilter from './FormatFilter'

export default function PageHeader({ title, subtitle, controls, filter = true, filterLabel }: {
  title: ReactNode
  subtitle?: ReactNode
  controls?: ReactNode
  filter?: boolean
  filterLabel?: string
}) {
  return <header className="page-header page-title-surface">
    <div className="page-heading-copy"><h1 className="page-title">{title}</h1>
      {subtitle && <div className="page-subtitle">{subtitle}</div>}
    </div>
    {(controls || filter) && <div className="page-controls">{controls}{filter && <FormatFilter label={filterLabel} />}</div>}
  </header>
}
