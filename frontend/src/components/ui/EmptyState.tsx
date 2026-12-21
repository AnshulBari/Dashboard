import { Inbox } from 'lucide-react'

interface EmptyStateProps {
  icon?: React.ReactNode
  title?: string
  message?: string
  action?: React.ReactNode
  className?: string
}

export default function EmptyState({ 
  icon,
  title = 'No data available',
  message = 'There is no data to display for this selection.',
  action,
  className = '' 
}: EmptyStateProps) {
  return (
    <div className={`card-solid empty-state ${className}`} role="status">
      {icon || <Inbox className="h-10 w-10 text-gray-600 mb-3" />}
      <h3 className="text-sm font-semibold text-gray-300 mb-1">{title}</h3>
      <p className="text-sm text-gray-400 max-w-md">{message}</p>
      {action && <div className="mt-4">{action}</div>}
    </div>
  )
}
