import { NextResponse } from 'next/server'

// Forwards the client's Bearer token so the browser can learn which jobs it has
// already applied to. The response is intentionally small: one row per job.
const API = process.env.API_URL ?? 'http://localhost:3001'

export async function GET(req: Request) {
  const r = await fetch(`${API}/applications/status`, {
    headers: { Authorization: req.headers.get('authorization') ?? '' },
    cache: 'no-store',
  })
  const data = await r.json().catch(() => ({ items: [] }))
  return NextResponse.json(data, {
    status: r.status,
    headers: { 'Cache-Control': 'no-store' },
  })
}
