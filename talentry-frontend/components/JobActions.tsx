'use client'

import Link from 'next/link'
import { STATUS_TEXT } from '@/lib/applications'
import { useAppliedJobs } from '@/lib/useAppliedJobs'
import ApplyButton from './ApplyButton'
import AutoApplyButton from './AutoApplyButton'

/**
 * The apply actions for one job.
 *
 * Before showing "Apply with Talentry", check whether this user already has an
 * application for the job. If they do, explain that instead of queueing a
 * duplicate. The external company link stays available: a candidate may
 * deliberately want to apply again outside Talentry.
 */
export default function JobActions({ jobId, url }: { jobId: number; url: string }) {
  const { applied, ready } = useAppliedJobs()
  const existing = applied.get(jobId)

  if (!ready) {
    return <p className="m">Checking your application history…</p>
  }

  return (
    <div style={{ display: 'grid', gap: 12 }}>
      {existing ? (
        <div className="panel applied-notice" style={{ padding: '16px 18px' }}>
          <b>You already applied to this job.</b>
          <p className="m" style={{ margin: '6px 0 12px' }}>
            {existing.source === 'manual'
              ? 'You marked this as applied on the company site.'
              : `Talentry status: ${
                  STATUS_TEXT[existing.status]?.[0] ?? existing.status
                }.`}
          </p>
          <Link
            href="/applications"
            className="btn"
            style={{ width: 'auto', padding: '0 20px', textDecoration: 'none' }}
          >
            View your applications
          </Link>
        </div>
      ) : null}

      <div
        style={{
          display: 'grid',
          gridTemplateColumns: 'repeat(auto-fit, minmax(180px, 1fr))',
          gap: 12,
        }}
      >
        {!existing ? <AutoApplyButton jobId={jobId} /> : null}
        <a
          href={url}
          target="_blank"
          rel="noreferrer"
          className="btn"
          style={{ textDecoration: 'none' }}
        >
          Apply on company site
        </a>
        {!existing ? <ApplyButton jobId={jobId} /> : null}
        <Link
          href={`/interview?jobId=${jobId}`}
          className="btn"
          style={{ textDecoration: 'none' }}
        >
          Interview prep
        </Link>
      </div>
    </div>
  )
}
