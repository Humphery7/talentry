import type { Metadata } from 'next'
import SubmittedApplications from '@/components/SubmittedApplications'

export const metadata: Metadata = { title: 'Submitted applications' }

export default function Page() {
  return <SubmittedApplications />
}
