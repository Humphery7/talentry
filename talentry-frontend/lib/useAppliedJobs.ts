'use client'

import { useCallback, useEffect, useState } from 'react'
import { listAppliedJobs, type AppliedJob } from './applications'
import { loadSession } from './auth'

const EVENT = 'tl-applications'
const TTL_MS = 30_000

type Cache = {
  token: string
  at: number
  items: Map<number, AppliedJob>
}

let cache: Cache | null = null
let inflight: Promise<Map<number, AppliedJob>> | null = null
let version = 0

function toMap(items: AppliedJob[]): Map<number, AppliedJob> {
  return new Map(items.map(item => [Number(item.jobId), item]))
}

async function load(): Promise<Map<number, AppliedJob>> {
  const session = loadSession()
  if (!session) return new Map()
  if (cache && cache.token === session.token && Date.now() - cache.at < TTL_MS) {
    return cache.items
  }
  if (inflight) return inflight

  const current = version
  inflight = listAppliedJobs()
    .then(result => {
      const items = toMap(result.items ?? [])
      // A later apply may have invalidated this request while it was in flight.
      if (current === version) {
        cache = { token: session.token, at: Date.now(), items }
      }
      return items
    })
    .catch(() => cache?.items ?? new Map())
    .finally(() => {
      inflight = null
    })

  return inflight
}

/** Drop the cache after an apply so every card updates immediately. */
export function invalidateAppliedJobs() {
  version += 1
  cache = null
  inflight = null
  if (typeof window !== 'undefined') window.dispatchEvent(new Event(EVENT))
}

/**
 * The user's applied jobs, shared across every card on the page.
 *
 * One fetch fills the cache; later mounts reuse it. The event keeps a badge
 * current when another component applies, cancels, or retries.
 */
export function useAppliedJobs() {
  const [items, setItems] = useState<Map<number, AppliedJob>>(
    cache?.items ?? new Map(),
  )
  const [ready, setReady] = useState(false)

  const refresh = useCallback(async () => {
    const next = await load()
    setItems(new Map(next))
    setReady(true)
    return next
  }, [])

  useEffect(() => {
    let alive = true
    const sync = () => {
      void load().then(next => {
        if (!alive) return
        setItems(new Map(next))
        setReady(true)
      })
    }
    sync()

    const onAuth = () => {
      cache = null
      sync()
    }
    window.addEventListener(EVENT, sync)
    window.addEventListener('tl-auth', onAuth)
    return () => {
      alive = false
      window.removeEventListener(EVENT, sync)
      window.removeEventListener('tl-auth', onAuth)
    }
  }, [])

  return { applied: items, ready, refresh }
}
