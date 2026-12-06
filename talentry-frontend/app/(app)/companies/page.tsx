import Link from 'next/link'
import type { Metadata } from 'next'
import { getCompanies } from '@/lib/api'
import CompanyLogo from '@/components/CompanyLogo'
import CompanySearch from '@/components/CompanySearch'
import { PageHead } from '@/components/ui'
export const metadata: Metadata = { title: 'Companies' }
export default async function Companies({ searchParams }: {
  searchParams: Promise<Record<string, string | string[] | undefined>>
}) {
  const sp = await searchParams
  const q = Array.isArray(sp.q) ? sp.q[0] : sp.q
  const search = (q ?? '').trim()
  const { companies: cs, total } = await getCompanies(search)
  return (<div><PageHead title="Companies" sub="Browse hiring teams and jump straight to their open roles." />
    <CompanySearch initial={search} total={total} showing={cs.length} />
    {cs.length ? <div className="cgrid">{cs.map(c => <Link key={c.slug} href={`/jobs?co=${encodeURIComponent(c.slug)}&lo=0&hi=200`} className="cc" style={{ textDecoration: 'none' }}>
      <CompanyLogo job={{ bg: `hsl(0 0% 20%)`, ch: c.name.slice(0, 2).toUpperCase(), logo: c.iconUrl ?? c.logoUrl }} /><b>{c.name}</b><span className="m">{c.industry ?? ''}</span><span className="m">{c.openRoles ?? 0} open role(s)</span></Link>)}</div>
      : <div className="panel" style={{ textAlign: 'center' }}>
        <b>{search ? `No companies match “${search}”.` : 'No companies to show yet.'}</b>
        {search && <p className="m" style={{ marginTop: 8 }}>Try a shorter name or check the spelling.</p>}
      </div>}
  </div>)
}
