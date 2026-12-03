'use client'
import Link from 'next/link'
import { useRouter } from 'next/navigation'
import { useState } from 'react'
import { loadSession } from '@/lib/auth'
import { ApiError, call, type Batch } from '@/lib/applications'
import { invalidateAppliedJobs } from '@/lib/useAppliedJobs'
import KeyNotice from './KeyNotice'

export default function AutoApplyButton({ jobId }: { jobId: number }) {
  const router = useRouter()
  const [busy, setBusy] = useState(false)
  const [problems, setProblems] = useState<string[]>([])
  const [note, setNote] = useState('')
  const [keyNeeded, setKeyNeeded] = useState(false)

  async function go() {
    if (!loadSession()) { router.push('/?auth=login'); return }
    setBusy(true)
    setProblems([])
    setNote('')
    setKeyNeeded(false)
    try {
      const result = await call<Batch>('', 'POST', { jobIds: [jobId] })
      // The job may have been applied to since the page loaded. Refresh the
      // shared status cache either way so every card agrees with the server.
      invalidateAppliedJobs()
      if (result.count === 0) {
        setNote(
          result.skipped?.length
            ? 'You already have an application for this job.'
            : 'Talentry could not start this application. Check your profile and try again.',
        )
        setBusy(false)
        return
      }
      router.push('/applications')
    } catch (error) {
      setKeyNeeded(error instanceof ApiError && error.needsAiKey)
      setProblems(error instanceof ApiError ? error.messages : ['Could not start. Try again.'])
      setBusy(false)
    }
  }

  return (
    <>
      <button className="btn" disabled={busy} onClick={() => void go()}>
        {busy ? 'Starting…' : 'Apply with Talentry'}
      </button>
      {note && (
        <div role="status" className="m" style={{ gridColumn: '1/-1' }}>
          {note}
        </div>
      )}
      {problems.length > 0 && keyNeeded && (
        <div style={{ gridColumn: '1/-1' }}>
          <KeyNotice message={problems.join(' ')} />
        </div>
      )}
      {problems.length > 0 && !keyNeeded && (
        <div role="alert" className="m" style={{ gridColumn: '1/-1' }}>
          {problems.map(problem => <div key={problem}>{problem}</div>)}
          <Link href="/profile" style={{ textDecoration: 'underline' }}>Open your profile</Link>
        </div>
      )}
    </>
  )
}
