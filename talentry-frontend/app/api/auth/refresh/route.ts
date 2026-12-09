import { NextResponse } from 'next/server'
import { AUTH_COOKIE, authCookie } from '@/lib/auth-cookie'

const API = process.env.API_URL ?? 'http://localhost:3001'

// Exchanges a still-valid token for a fresh one. Keeping the token rolling
// stops active sessions from expiring in the middle of a task.
export async function POST(req: Request) {
  const r = await fetch(`${API}/auth/refresh`, {
    method: 'POST',
    headers: { Authorization: req.headers.get('authorization') ?? '' },
    cache: 'no-store',
  })
  const data = await r.json().catch(() => null)
  const res = NextResponse.json(data, { status: r.status })
  const token =
    data && typeof data.accessToken === 'string' ? data.accessToken : null
  if (r.ok && token) res.cookies.set(AUTH_COOKIE, token, authCookie)
  return res
}
