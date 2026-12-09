'use client'
import { useEffect } from 'react'
import { usePathname } from 'next/navigation'
import {
  clearSession,
  loadSession,
  needsTokenRefresh,
  saveSession,
  type Session,
} from '@/lib/auth'

function safeNext(value: string | null) {
  return value && value.startsWith('/') && !value.startsWith('//') ? value : '/jobs'
}

// Checks a token with the backend and promotes it to the httpOnly route cookie.
async function promote(token: string, next: string, fallback?: Session) {
  const r = await fetch('/api/auth/session', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ token }),
  })
  const d = await r.json().catch(() => null) as { user?: { name?: string; email?: string } } | null
  if (!r.ok || !d?.user) throw new Error('session')
  saveSession({
    token,
    name: d.user.name ?? fallback?.name ?? '',
    email: d.user.email ?? fallback?.email ?? '',
  })
  window.history.replaceState(null, '', window.location.pathname + window.location.search)
  window.location.replace(next)
}

// Keeps a session alive while the app is open. A 401 means the token is gone,
// so drop it; a network hiccup is ignored and retried on the next check.
async function refresh(stored: Session) {
  const r = await fetch('/api/auth/refresh', {
    method: 'POST',
    headers: { Authorization: `Bearer ${stored.token}` },
  })
  if (r.status === 401) throw new Error('expired')
  if (!r.ok) return
  const d = (await r.json().catch(() => null)) as
    | { accessToken?: string; user?: { name?: string; email?: string } }
    | null
  if (!d?.accessToken) return
  saveSession({
    token: d.accessToken,
    name: d.user?.name ?? stored.name,
    email: d.user?.email ?? stored.email,
  })
}

const REFRESH_CHECK_MS = 6 * 60 * 60 * 1000

// After a Google login the backend redirects to /auth/callback with the JWT in
// the URL hash. This reads it once, exchanges it for an httpOnly session cookie,
// stores the browser session, then clears the hash and enters the app.
export default function AuthToken() {
  const pathname = usePathname()
  useEffect(() => {
    const hash = new URLSearchParams(window.location.hash.slice(1))
    const token = hash.get('token')
    const query = new URLSearchParams(window.location.search)
    const stored = loadSession()

    if (!token) {
      if (pathname === '/auth/callback') {
        window.location.replace('/?auth=login')
        return
      }
      // Existing localStorage sessions predate the cookie gate. If they were
      // bounced from a protected page, exchange the token and continue.
      if (pathname === '/' && query.has('next') && stored) {
        void promote(stored.token, safeNext(query.get('next')), stored).catch(() => clearSession())
      }
      return
    }

    const next = safeNext(query.get('next'))
    void promote(token, next).catch(() => {
      clearSession()
      window.history.replaceState(null, '', window.location.pathname)
      window.location.replace('/?auth=login')
    })
  }, [pathname])

  // Renew a token that is close to expiring. Without this an open tab keeps
  // using a 7-day token until every request suddenly returns 401.
  useEffect(() => {
    if (window.location.hash.length > 1) return
    let stopped = false
    const tick = async () => {
      const stored = loadSession()
      if (!stored || stopped || !needsTokenRefresh(stored)) return
      try {
        await refresh(stored)
      } catch {
        if (!stopped) clearSession()
      }
    }
    void tick()
    const timer = setInterval(tick, REFRESH_CHECK_MS)
    const onVisible = () => {
      if (document.visibilityState === 'visible') void tick()
    }
    document.addEventListener('visibilitychange', onVisible)
    return () => {
      stopped = true
      clearInterval(timer)
      document.removeEventListener('visibilitychange', onVisible)
    }
  }, [])
  return null
}
