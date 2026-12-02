'use client'
import Link from 'next/link'
import { useCallback, useEffect, useState } from 'react'
import { loadSession } from '@/lib/auth'
import { ApiError, listSubmitted, STATUS_TEXT, type Row } from '@/lib/applications'

export default function SubmittedApplications() {
  const [items, setItems] = useState<Row[] | null>(null)
  const [cursor, setCursor] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [authed, setAuthed] = useState(true)

  const load = useCallback(async (next?: string | null) => {
    setBusy(true)
    setError('')
    try {
      const page = await listSubmitted(next)
      setItems(previous => (next && previous ? [...previous, ...page.items] : page.items))
      setCursor(page.nextCursor)
    } catch (err) {
      setError(err instanceof ApiError ? err.messages.join(' ') : 'Could not load submitted applications.')
    } finally {
      setBusy(false)
    }
  }, [])

  useEffect(() => {
    if (!loadSession()) { setAuthed(false); return }
    void load()
  }, [load])

  if (!authed) {
    return <div className="panel"><Link href="/?auth=login" style={{ textDecoration: 'underline' }}>Log in</Link> to see your applications.</div>
  }

  return (
    <div>
      <p className="m" style={{ margin: '8px 0 16px' }}>
        <Link href="/applications" style={{ textDecoration: 'underline' }}>← All applications</Link>
      </p>
      <h2 style={{ fontSize: 30, marginBottom: 24 }}>Submitted applications</h2>

      {!items && <div className="panel">Loading submitted applications…</div>}
      {items && items.length === 0 && (
        <div className="panel empty"><b>Nothing submitted yet</b>Applications you send through Talentry show up here.</div>
      )}
      {error && <p className="m" role="status" style={{ marginBottom: 16 }}>{error}</p>}

      {items && items.length > 0 && (
        <div style={{ display: 'grid', gap: 12 }}>
          {items.map(row => (
            <Link key={row.id} href={`/applications/${row.id}`} className="panel" style={{ display: 'flex', justifyContent: 'space-between', gap: 16, alignItems: 'center', textDecoration: 'none', padding: '18px 24px' }}>
              <span>
                <b>{row.jobTitle ?? 'Application'}</b><br />
                <span className="m">{row.company ?? ''}</span>
              </span>
              <span style={{ textAlign: 'right' }}>
                <span className="chip">{STATUS_TEXT[row.status]?.[0] ?? row.status}</span>
                <div className="m" style={{ marginTop: 6 }}>
                  {new Date(row.submittedAt ?? row.updatedAt).toLocaleDateString()}
                </div>
              </span>
            </Link>
          ))}
        </div>
      )}

      {cursor && (
        <div style={{ marginTop: 20 }}>
          <button className="btn" style={{ width: 'auto', padding: '0 24px' }} disabled={busy} onClick={() => void load(cursor)}>
            {busy ? 'Loading…' : 'Load more'}
          </button>
        </div>
      )}
    </div>
  )
}
