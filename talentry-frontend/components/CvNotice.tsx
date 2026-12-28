'use client'

import Link from 'next/link'

/**
 * Shown when Talentry cannot start an application because the profile has no
 * CV yet. It explains what is missing and links straight to the upload.
 */
export default function CvNotice({ message }: { message?: string }) {
  return (
    <div className="panel" role="alert" style={{ margin: '12px 0' }}>
      <b>Upload your CV to apply with Talentry</b>
      <p style={{ margin: '6px 0 0' }}>
        {message ??
          'Talentry needs your CV to fill in applications for you. Upload a PDF or DOCX in your profile, then try again.'}
      </p>
      <p style={{ margin: '10px 0 0' }}>
        <Link href="/profile">Upload your CV in your profile</Link>
      </p>
    </div>
  )
}
