import Link from 'next/link'
import type { Metadata } from 'next'
import { COMPANIES_PER_PAGE, getCompanies } from '@/lib/api'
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
  const rawPage = Array.isArray(sp.page) ? sp.page[0] : sp.page
  const parsedPage = /^\d+$/.test(rawPage ?? '') ? Number(rawPage) : NaN
  const requestedPage = Number.isSafeInteger(parsedPage) && parsedPage > 0 ? parsedPage : 1
  const first = await getCompanies(search, requestedPage)
  // Keep out-of-range URLs (e.g. an old page number after search) on the last page.
  const result = first.page > first.pages ? await getCompanies(search, first.pages) : first
  const { companies: cs, total, page, pages } = result
  const from = total === 0 ? 0 : (page - 1) * COMPANIES_PER_PAGE + 1
  const to = cs.length ? from + cs.length - 1 : 0
  const pageHref = (p: number) => {
    const params = new URLSearchParams()
    if (search) params.set('q', search)
    if (p > 1) params.set('page', String(p))
    const query = params.toString()
    return query ? `/companies?${query}` : '/companies'
  }
  return (<div><PageHead title="Companies" sub="Browse hiring teams and jump straight to their open roles." />
    <CompanySearch initial={search} total={total} showing={cs.length} from={from} to={to} />
    {cs.length ? <div className="cgrid">{cs.map(c => <Link key={c.slug} href={`/jobs?co=${encodeURIComponent(c.slug)}&lo=0&hi=200`} className="cc" style={{ textDecoration: 'none' }}>
      <CompanyLogo job={{ bg: `hsl(0 0% 20%)`, ch: c.name.slice(0, 2).toUpperCase(), logo: c.iconUrl ?? c.logoUrl }} /><b>{c.name}</b><span className="m">{c.industry ?? ''}</span><span className="m">{c.openRoles ?? 0} open role(s)</span></Link>)}</div>
      : <div className="panel" style={{ textAlign: 'center' }}>
        <b>{search ? `No companies match “${search}”.` : 'No companies to show yet.'}</b>
        {search && <p className="m" style={{ marginTop: 8 }}>Try a shorter name or check the spelling.</p>}
      </div>}
    {pages > 1 && <nav className="pager" aria-label="Company pages">
      {page > 1 && <Link className="btn pager-btn" href={pageHref(page - 1)}>← Prev</Link>}
      <span className="m" style={{ alignSelf: 'center' }}>Page {page} of {pages.toLocaleString()}</span>
      {page < pages && <Link className="btn pager-btn" href={pageHref(page + 1)}>Next →</Link>}
    </nav>}
  </div>)
}
