'use client'
import { useEffect, useRef, useState, useTransition } from 'react'
import { usePathname, useRouter } from 'next/navigation'
import { Icon } from './ui'

const DEBOUNCE_MS = 300

/**
 * Company search.
 *
 * The list lives on the server (thousands of companies, one page at a time),
 * so the box updates `?q=` and lets the server component fetch the matching
 * page. Typing is debounced; Enter applies immediately.
 */
export default function CompanySearch({
  initial,
  total,
  showing,
  from,
  to,
}: {
  initial: string
  total: number
  showing: number
  from: number
  to: number
}) {
  const router = useRouter()
  const pathname = usePathname()
  const [value, setValue] = useState(initial)
  const [pending, startTransition] = useTransition()
  // The last query the URL was asked for. Used to ignore the echo of our own
  // navigation while still picking up back/forward changes.
  const sent = useRef(initial)
  const timer = useRef<number | null>(null)

  useEffect(() => {
    if (initial !== sent.current) {
      sent.current = initial
      setValue(initial)
    }
  }, [initial])

  useEffect(
    () => () => {
      if (timer.current !== null) window.clearTimeout(timer.current)
    },
    [],
  )

  function go(next: string) {
    const q = next.trim()
    if (q === sent.current) return
    sent.current = q
    startTransition(() =>
      router.replace(q ? `${pathname}?q=${encodeURIComponent(q)}` : pathname, {
        scroll: false,
      }),
    )
  }

  function change(next: string, immediate = false) {
    setValue(next)
    if (timer.current !== null) window.clearTimeout(timer.current)
    if (immediate) go(next)
    else timer.current = window.setTimeout(() => go(next), DEBOUNCE_MS)
  }

  const query = value.trim()
  const busy = pending || query !== sent.current
  const range = from > 0 && to > 0 ? `${from.toLocaleString()}–${to.toLocaleString()}` : ''
  const message = query
    ? total === 0
      ? `No companies match “${query}”.`
      : total > showing
        ? `Showing ${range} of ${total.toLocaleString()} matches for “${query}”`
        : `${total.toLocaleString()} ${total === 1 ? 'company' : 'companies'} matching “${query}”`
    : total > showing
      ? `Showing ${range} of ${total.toLocaleString()} companies hiring now`
      : `${total.toLocaleString()} companies hiring now`

  return (
    <div className="companysearch">
      <div className="companysearch-box">
        <Icon n="find" />
        <input
          type="search"
          className="f"
          value={value}
          aria-label="Search companies"
          placeholder="Search companies by name"
          autoComplete="off"
          onChange={e => change(e.target.value)}
          onKeyDown={e => {
            if (e.key === 'Enter') {
              e.preventDefault()
              change(e.currentTarget.value, true)
            }
          }}
        />
        {query && (
          <button
            type="button"
            className="companysearch-clear"
            aria-label="Clear search"
            onClick={() => change('', true)}
          >
            ×
          </button>
        )}
      </div>
      <p className="m" aria-live="polite">
        {busy ? 'Searching…' : message}
      </p>
    </div>
  )
}
