'use client'
import { useRouter } from 'next/navigation'
import { useState } from 'react'
import { loadSession } from '@/lib/auth'
import { request } from '@/lib/http'
import { invalidateAppliedJobs } from '@/lib/useAppliedJobs'

type State = 'idle' | 'busy' | 'done' | 'duplicate' | 'err'

export default function ApplyButton({ jobId }: { jobId: number }) {
  const router = useRouter()
  const [s, setS] = useState<State>('idle')

  async function apply() {
    if (!loadSession()) return router.push('/?auth=login')
    setS('busy')
    try {
      const data = await request<{ duplicate?: boolean }>(
        '/api/applications',
        'POST',
        { jobId },
      )
      // A duplicate is not a failure: the job is already in the user's list.
      // Either way, every card should learn the new state immediately.
      invalidateAppliedJobs()
      setS(data.duplicate ? 'duplicate' : 'done')
    } catch {
      setS('err')
    }
  }

  return (
    <button
      className="btn"
      disabled={s === 'busy' || s === 'done' || s === 'duplicate'}
      onClick={apply}
    >
      {
        {
          idle: 'Mark as applied',
          busy: 'Saving…',
          done: 'Application saved',
          duplicate: 'Already applied',
          err: 'Failed, try again',
        }[s]
      }
    </button>
  )
}
