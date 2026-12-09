// Client-side session: JWT + user cached in localStorage after login/signup.
'use client'
export interface Session { token: string; name: string; email: string }
const KEY = 'tl-session'
export function loadSession(): Session | null {
  try {
    const raw = localStorage.getItem(KEY)
    return raw ? JSON.parse(raw) as Session : null
  } catch { return null }
}
export function saveSession(s: Session) {
  localStorage.setItem(KEY, JSON.stringify(s))
  window.dispatchEvent(new Event('tl-auth'))
}
export function clearSession() {
  localStorage.removeItem(KEY)
  window.dispatchEvent(new Event('tl-auth'))
}
export function authHeaders(): Record<string, string> {
  const s = loadSession()
  return s?.token ? { Authorization: `Bearer ${s.token}` } : {}
}

/** Reads the `exp` claim without verifying it. Used only to refresh early. */
export function tokenExpiresAt(token: string): number | null {
  try {
    const part = token.split('.')[1]
    if (!part) return null
    const padded =
      part.replace(/-/g, '+').replace(/_/g, '/') +
      '='.repeat((4 - (part.length % 4)) % 4)
    const payload = JSON.parse(atob(padded)) as { exp?: unknown }
    return typeof payload.exp === 'number' ? payload.exp * 1000 : null
  } catch {
    return null
  }
}

// Refresh two days out so an active tab never hits the 7-day expiry.
const REFRESH_WINDOW_MS = 2 * 24 * 60 * 60 * 1000

export function needsTokenRefresh(session: Session, now = Date.now()): boolean {
  const expiresAt = tokenExpiresAt(session.token)
  return expiresAt === null || expiresAt - now <= REFRESH_WINDOW_MS
}
