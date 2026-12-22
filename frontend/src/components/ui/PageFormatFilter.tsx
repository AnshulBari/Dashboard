import { MATCH_FORMATS } from '@/lib/matchFormats'

export default function PageFormatFilter({ format, onChange }: { format: string; onChange: (format: string) => void }) {
  return (
    <div className="page-format-filter">
      <div className="format-switch" role="group" aria-label="Match format filter">
        {MATCH_FORMATS.map(option => (
          <button
            key={option.value}
            type="button"
            onClick={() => onChange(option.value)}
            aria-pressed={format === option.value}
            className={format === option.value ? 'active' : ''}
            title={option.value === 'International' ? 'International: T20I + ODI + Test' : option.value}
          >
            {option.label}
          </button>
        ))}
      </div>
    </div>
  )
}
