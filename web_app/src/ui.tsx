import type { ButtonHTMLAttributes, ReactNode } from 'react'

export function Button({ primary = false, className = '', ...props }: ButtonHTMLAttributes<HTMLButtonElement> & { primary?: boolean }) {
  const look = primary ? 'bg-ink text-page hover:bg-ink/85' : 'border border-line bg-raised text-ink hover:bg-ink/12'
  return <button type="button" {...props}
    className={`h-9 shrink-0 rounded-lg px-4 text-sm font-medium transition-colors duration-150 disabled:opacity-40 ${look} ${className}`} />
}

export function Panel({ id, title, note, actions, children }: {
  id: string; title: string; note?: string; actions?: ReactNode; children: ReactNode
}) {
  return (
    <section aria-labelledby={id} className="min-w-0 rounded-xl border border-line bg-panel p-4 sm:p-5">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="min-w-0">
          <h2 id={id} className="font-medium">{title}</h2>
          {note && <p className="mt-1 text-sm text-muted">{note}</p>}
        </div>
        {actions && <div className="flex items-center gap-4">{actions}</div>}
      </div>
      {children}
    </section>
  )
}

/** Points right when its <details className="group"> is closed, and down when it is open. */
export function Chevron() {
  return (
    <svg aria-hidden="true" viewBox="0 0 16 16" className="size-4 shrink-0 fill-none stroke-muted stroke-[1.5] transition-transform duration-150 group-open:rotate-90">
      <path d="m6 4 4 4-4 4" strokeLinecap="round" strokeLinejoin="round" />
    </svg>
  )
}
