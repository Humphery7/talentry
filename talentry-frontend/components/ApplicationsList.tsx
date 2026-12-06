'use client'
import Link from 'next/link'
import { useCallback, useEffect, useState } from 'react'
import { loadSession } from '@/lib/auth'
import { ApiError, call, normalizeApplicationList, STATUS_TEXT, type ApplicationList, type Row, type Status } from '@/lib/applications'
import { invalidateAppliedJobs } from '@/lib/useAppliedJobs'

const GROUPS: [string, Status[]][] = [
  ['Needs your attention', ['needs_input', 'pending_approval', 'awaiting_code', 'unconfirmed']],
  ['In progress', ['queued', 'in_progress', 'approved', 'submitting']],
  ['Done', ['submitted']],
  ['Withdrawn', ['cancelled']],
  ['Problems', ['failed']],
]

// A busy account can collect hundreds of finished applications. Each group
// shows its newest few first; "Show all" expands the rest in place so the
// active work stays at the top of the page.
const PREVIEW_LIMIT = 6

const linkButton = {
  background: 'none',
  border: 'none',
  padding: 0,
  font: 'inherit',
  color: 'inherit',
  textDecoration: 'underline',
  cursor: 'pointer',
} as const

export default function ApplicationsList() {
  const [data, setData] = useState<ApplicationList | null>(null)
  const [msg, setMsg] = useState('')
  const [authed, setAuthed] = useState(true)
  const [busy, setBusy] = useState(false)
  const [expanded, setExpanded] = useState<Record<string, boolean>>({})

  const load = useCallback(async () => {
    if (!loadSession()) { setAuthed(false); return }
    try { setData(normalizeApplicationList(await call<ApplicationList | Row[]>(''))) } catch { /* keep the last list */ }
  }, [])

  useEffect(() => {
    void load()
    const timer = setInterval(load, 8000)
    return () => clearInterval(timer)
  }, [load])

  async function queueTop() {
    setBusy(true)
    setMsg('Looking at your best matches…')
    try {
      const result = await call<{ queued: number }>('/queue-top', 'POST', { limit: 5 })
      // Newly queued jobs should be marked as applied on every other page.
      if (result.queued) invalidateAppliedJobs()
      setMsg(result.queued
        ? `Queued ${result.queued} recommended job(s). Nothing is submitted until you approve it.`
        : 'No new recommended jobs to queue. You may have applied to your top matches already, or need to generate recommendations in Career Coach first.')
      await load()
    } catch (error) {
      setMsg(error instanceof ApiError ? error.messages.join(' ') : 'Could not queue jobs.')
    } finally {
      setBusy(false)
    }
  }

  if (!authed) {
    return <div className="panel"><Link href="/?auth=login" style={{ textDecoration: 'underline' }}>Log in</Link> to see your applications.</div>
  }
  if (!data) return <div className="panel">Loading applications…</div>

  const rows = data.items
  const submittedShown = rows.filter(row => row.status === 'submitted').length
  const moreSubmitted = data.submittedTotal > submittedShown

  return (
    <div>
      <div style={{ display: 'flex', flexWrap: 'wrap', gap: 12, alignItems: 'center', justifyContent: 'space-between', margin: '8px 0 24px' }}>
        <h2 style={{ fontSize: 30 }}>Applications</h2>
        <button className="btn" style={{ width: 'auto', padding: '0 24px' }} disabled={busy} onClick={() => void queueTop()}>
          {busy ? 'Queueing…' : 'Queue my top matches'}
        </button>
      </div>
      {msg && <p className="m" role="status" style={{ marginBottom: 16 }}>{msg}</p>}
      {rows.length === 0 && <div className="panel empty"><b>No applications yet</b>Open a job and choose “Apply with Talentry”.</div>}
      {GROUPS.map(([title, statuses]) => {
        const all = rows.filter(row => statuses.includes(row.status))
        if (!all.length) return null
        const collapsible = title !== 'Done'
        const list = collapsible && !expanded[title] ? all.slice(0, PREVIEW_LIMIT) : all
        const hidden = all.length - list.length
        return (
          <section key={title} style={{ marginBottom: 28 }}>
            <h3 style={{ fontSize: 16, margin: '0 0 12px' }}>{title}</h3>
            <div style={{ display: 'grid', gap: 12 }}>
              {list.map(row => (
                <Link key={row.id} href={`/applications/${row.id}`} className="panel" style={{ display: 'flex', justifyContent: 'space-between', gap: 16, alignItems: 'center', textDecoration: 'none', padding: '18px 24px' }}>
                  <span>
                    <b>{row.jobTitle ?? 'Application'}</b><br />
                    <span className="m">{row.company ?? ''}</span>
                  </span>
                  <span style={{ textAlign: 'right' }}>
                    <span className="chip">
                      {STATUS_TEXT[row.status]?.[0] ?? row.status}
                      {row.status === 'needs_input' && row.attentionCount ? ` · ${row.attentionCount}` : ''}
                    </span>
                    {row.error && <div className="m" style={{ marginTop: 6, maxWidth: 320 }}>{row.error}</div>}
                  </span>
                </Link>
              ))}
            </div>
            {hidden > 0 && (
              <p className="m" style={{ margin: '12px 0 0' }}>
                Showing the {list.length} most recent of {all.length}.{' '}
                <button
                  type="button"
                  style={linkButton}
                  aria-expanded={false}
                  onClick={() => setExpanded(previous => ({ ...previous, [title]: true }))}
                >
                  Show all
                </button>
              </p>
            )}
            {collapsible && expanded[title] && all.length > PREVIEW_LIMIT && (
              <p className="m" style={{ margin: '12px 0 0' }}>
                <button
                  type="button"
                  style={linkButton}
                  aria-expanded
                  onClick={() => setExpanded(previous => ({ ...previous, [title]: false }))}
                >
                  Show less
                </button>
              </p>
            )}
            {title === 'Done' && moreSubmitted && (
              <p className="m" style={{ margin: '12px 0 0' }}>
                Showing the {submittedShown} most recent of {data.submittedTotal}.{' '}
                <Link href="/applications/submitted" style={{ textDecoration: 'underline' }}>
                  View all submitted
                </Link>
              </p>
            )}
          </section>
        )
      })}
    </div>
  )
}
