'use client'

import Link from 'next/link'
import { useCallback, useEffect, useState } from 'react'
import { ApiError, applyWithAgent } from '@/lib/applications'
import {
  listRecommendations,
  refreshRecommendations,
  type Recommendation,
  type RecommendationFilters,
  type Recommendations,
} from '@/lib/recommendations'
import type { JobFacets } from '@/lib/data'
import { invalidateAppliedJobs, useAppliedJobs } from '@/lib/useAppliedJobs'
import { CoachFilters } from './CoachFilters'
import { type CandidateProfile, useCandidateProfile } from './CandidateProfile'
import CvNotice from './CvNotice'
import KeyNotice from './KeyNotice'
import { PageHead } from './ui'

function needsKey(err: unknown): boolean {
  return err instanceof ApiError && err.needsAiKey
}

function message(err: unknown): string {
  return err instanceof Error ? err.message : 'Something went wrong. Try again.'
}

function hasProfileDetails(profile: CandidateProfile): boolean {
  return Boolean(
    profile.headline?.trim() ||
      profile.currentTitle?.trim() ||
      profile.location?.trim() ||
      profile.summary?.trim() ||
      profile.cvFilename ||
      profile.yearsExperience !== null,
  )
}

function staleReasons(meta: Recommendations['meta']): string {
  const reasons: string[] = []
  if (meta.profileChanged) reasons.push('your profile changed')
  if (meta.newJobs > 0) {
    reasons.push(
      `${meta.newJobs} new or updated ${
        meta.newJobs === 1 ? 'job is' : 'jobs are'
      } available`,
    )
  }
  return reasons.join(' and ')
}

function recommendationTags(item: Recommendation): string[] {
  const tags = [
    item.seniority,
    item.occupation?.replace(/-/g, ' '),
    item.employmentType,
    item.workplaceType,
  ].filter((value): value is string => Boolean(value))
  return [...new Set(tags)]
}

function RecommendationCard({
  item,
  selected,
  onToggle,
}: {
  item: Recommendation
  selected: boolean
  onToggle: (jobId: number) => void
}) {
  const tags = recommendationTags(item)
  return (
    <article className={`panel rec${selected ? ' is-selected' : ''}`}>
      <div className="rec-top">
        <span className="rec-rank">#{item.rank}</span>
        <span className="rec-score">{Math.round(item.score)}% match</span>
      </div>
      <h3><Link href={`/jobs/${item.jobId}`}>{item.title}</Link></h3>
      <p className="m">
        {item.company || 'Company'} ·{' '}
        {item.locations.join(', ') || 'Location not listed'}
      </p>
      {item.reason ? <p className="rec-reason">{item.reason}</p> : null}
      {tags.length ? (
        <div className="tags">
          {tags.map(tag => <span key={tag}>{tag}</span>)}
        </div>
      ) : null}
      <label className="rec-select">
        <input
          type="checkbox"
          checked={selected}
          onChange={() => onToggle(item.jobId)}
        />
        Apply with Talentry agent
      </label>
      <div className="rec-actions">
        <a
          href={item.url}
          target="_blank"
          rel="noreferrer"
          className="btn rec-btn"
        >
          Apply manually
        </a>
        <Link href={`/jobs/${item.jobId}`} className="btn rec-btn rec-btn-ghost">
          View job
        </Link>
        <Link
          href={`/interview?jobId=${item.jobId}`}
          className="btn rec-btn rec-btn-ghost"
        >
          Interview prep
        </Link>
      </div>
    </article>
  )
}

export function CareerCoach({ facets }: { facets: JobFacets }) {
  const { user, profile } = useCandidateProfile()
  const { applied, refresh: refreshApplied } = useAppliedJobs()
  const [recs, setRecs] = useState<Recommendations | null>(null)
  const [loading, setLoading] = useState(false)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [keyNeeded, setKeyNeeded] = useState(false)
  const [selected, setSelected] = useState<Set<number>>(new Set())
  const [agentBusy, setAgentBusy] = useState(false)
  const [agentError, setAgentError] = useState('')
  const [agentKeyNeeded, setAgentKeyNeeded] = useState(false)
  const [agentCvNeeded, setAgentCvNeeded] = useState(false)
  const [agentNotice, setAgentNotice] = useState('')

  const email = user?.email
  const ready = Boolean(profile && hasProfileDetails(profile))

  const load = useCallback(async () => {
    if (!email || !ready) {
      setRecs(null)
      return
    }
    setLoading(true)
    setError('')
    setKeyNeeded(false)
    try {
      setRecs(await listRecommendations())
    } catch (err) {
      setKeyNeeded(needsKey(err))
      setError(message(err))
    } finally {
      setLoading(false)
    }
  }, [email, ready])

  useEffect(() => {
    void load()
  }, [load])

  useEffect(() => {
    if (!recs) return
    const ids = new Set(
      recs.data
        .filter(item => !applied.has(item.jobId))
        .map(item => item.jobId),
    )
    setSelected(current => {
      const next = new Set([...current].filter(id => ids.has(id)))
      return next.size === current.size ? current : next
    })
  }, [recs, applied])

  async function generate(filters?: RecommendationFilters) {
    setBusy(true)
    setError('')
    setKeyNeeded(false)
    try {
      setRecs(await refreshRecommendations(filters))
    } catch (err) {
      setKeyNeeded(needsKey(err))
      setError(message(err))
    } finally {
      setBusy(false)
    }
  }

  function toggleSelected(jobId: number) {
    setSelected(current => {
      const next = new Set(current)
      if (next.has(jobId)) next.delete(jobId)
      else next.add(jobId)
      return next
    })
    setAgentError('')
    setAgentCvNeeded(false)
    setAgentNotice('')
  }

  function selectAll() {
    if (!recs) return
    setSelected(
      new Set(
        recs.data
          .filter(item => !applied.has(item.jobId))
          .map(item => item.jobId),
      ),
    )
  }

  function clearSelection() {
    setSelected(new Set())
  }

  async function startAgent() {
    const jobIds = [...selected].filter(id => !applied.has(id))
    if (!jobIds.length) {
      setSelected(new Set())
      return
    }

    setAgentError('')
    setAgentKeyNeeded(false)
    setAgentNotice('')
    if (!profile?.cvFilename) {
      setAgentCvNeeded(true)
      return
    }

    setAgentCvNeeded(false)
    setAgentBusy(true)
    try {
      const result = await applyWithAgent(jobIds)
      const skipped = result.skipped ?? []
      setSelected(new Set())
      // Pull the fresh statuses immediately so the cards that were just queued
      // disappear from the recommendation list instead of looking unapplied.
      invalidateAppliedJobs()
      await refreshApplied()
      if (result.count === 0 && skipped.length) {
        setAgentNotice('Those jobs already have applications.')
      } else {
        setAgentNotice(
          `Queued ${result.count} ${
            result.count === 1 ? 'job' : 'jobs'
          } for Talentry's auto-apply agent.` +
            (skipped.length
              ? ` ${skipped.length} already had applications and were skipped.`
              : ''),
        )
      }
    } catch (err) {
      const cvError =
        err instanceof ApiError &&
        err.status === 400 &&
        err.messages.some(text => /\bcv\b/i.test(text))
      if (cvError) {
        setAgentCvNeeded(true)
      } else {
        setAgentKeyNeeded(needsKey(err))
        setAgentError(message(err))
      }
    } finally {
      setAgentBusy(false)
    }
  }

  if (!user) {
    return (
      <div>
        <PageHead
          title="Career coach"
          sub="Get job recommendations from your profile and CV."
        />
        <div className="panel">
          <h2>Sign in to get recommendations</h2>
          <p className="m" style={{ margin: '10px 0 20px' }}>
            We match open roles to your experience and save the list to your
            account.
          </p>
          <Link href="/?auth=login" className="btn" style={{ textDecoration: 'none' }}>
            Log in
          </Link>
        </div>
      </div>
    )
  }

  if (profile === undefined) {
    return (
      <div>
        <PageHead
          title="Career coach"
          sub="Get job recommendations from your profile and CV."
        />
        <p className="m">Loading your profile…</p>
      </div>
    )
  }

  if (!profile || !hasProfileDetails(profile)) {
    return (
      <div>
        <PageHead
          title="Career coach"
          sub="Get job recommendations from your profile and CV."
        />
        <div className="panel">
          <h2>Tell us about yourself first</h2>
          <p className="m" style={{ margin: '10px 0 20px' }}>
            Recommendations are built from your profile and CV. Add a title,
            location or a short summary and we can start matching you to roles.
          </p>
          <Link
            href="/profile"
            className="btn"
            style={{ textDecoration: 'none', maxWidth: 240 }}
          >
            Complete your profile
          </Link>
        </div>
      </div>
    )
  }

  const stale = recs ? staleReasons(recs.meta) : ''
  // The API already removes applied jobs, but this also covers a job applied to
  // while the page is open. Never show an "Apply" control for it again.
  const visibleRecs = recs
    ? recs.data.filter(item => !applied.has(item.jobId))
    : []
  const hiddenApplied = recs ? recs.data.length - visibleRecs.length : 0
  const selectableIds = visibleRecs.map(item => item.jobId)
  const allSelected =
    selectableIds.length > 0 && selectableIds.every(id => selected.has(id))

  return (
    <div>
      <PageHead
        title="Career coach"
        sub="Job recommendations picked for your profile and CV."
      />

      <section className="panel" style={{ marginBottom: 24 }}>
        <h2 style={{ fontSize: 24 }}>What we know about you</h2>
        <div className="dl">
          {profile.currentTitle ? (
            <div>Current title<b>{profile.currentTitle}</b></div>
          ) : null}
          {profile.yearsExperience !== null ? (
            <div>
              Experience
              <b>
                {profile.yearsExperience}{' '}
                {profile.yearsExperience === 1 ? 'year' : 'years'}
              </b>
            </div>
          ) : null}
          {profile.location ? (
            <div>Location<b>{profile.location}</b></div>
          ) : null}
          {profile.cvFilename ? (
            <div>CV<b>{profile.cvFilename}</b></div>
          ) : null}
        </div>
        {profile.headline ? (
          <p className="m" style={{ marginBottom: 8 }}>{profile.headline}</p>
        ) : null}
        {profile.summary ? (
          <p className="m" style={{ marginBottom: 8 }}>{profile.summary}</p>
        ) : null}
        <p className="m">
          We use these details and your CV to rank open roles. Update your{' '}
          <Link href="/profile">profile</Link> any time.
        </p>
      </section>

      {!profile.cvFilename && !agentCvNeeded ? <CvNotice /> : null}

      <section style={{ marginBottom: 24 }}>
        <h2 style={{ fontSize: 24 }}>Jobs to consider</h2>
        <p className="m" style={{ margin: '8px 0 16px' }}>
          The coach only searches jobs inside this scope — the similarity
          search and the final ranking both respect it.
        </p>
        <CoachFilters
          facets={facets}
          applied={recs?.filters ?? {}}
          busy={busy}
          onApply={filters => void generate(filters)}
        />
      </section>

      {error && keyNeeded ? <KeyNotice message={error} /> : null}

      {error && !keyNeeded ? (
        <section className="panel" style={{ marginBottom: 24 }}>
          <p className="perr" role="alert">{error}</p>
          <button
            className="btn coach-btn"
            style={{ marginTop: 16 }}
            onClick={() => void load()}
            disabled={loading || busy}
          >
            {loading ? 'Trying again…' : 'Try again'}
          </button>
        </section>
      ) : null}

      {loading && !recs ? <p className="m">Loading your recommendations…</p> : null}

      {agentNotice ? (
        <section className="panel rec-agent-notice" role="status">
          <p>{agentNotice}</p>
          <Link href="/applications" style={{ textDecoration: 'underline' }}>
            View your applications
          </Link>
        </section>
      ) : null}

      {agentCvNeeded ? <CvNotice /> : null}

      {agentError && agentKeyNeeded ? <KeyNotice message={agentError} /> : null}

      {agentError && !agentKeyNeeded ? (
        <section className="panel" style={{ marginBottom: 24 }}>
          <p className="perr" role="alert">{agentError}</p>
        </section>
      ) : null}

      {recs && stale && visibleRecs.length ? (
        <section className="panel rec-notice">
          <p>
            <b>These recommendations may be out of date.</b> Since we generated
            them, {stale}. Want a fresh set?
          </p>
          <button
            className="btn rec-refresh"
            onClick={() => void generate()}
            disabled={busy}
          >
            {busy ? 'Refreshing…' : 'Refresh recommendations'}
          </button>
        </section>
      ) : null}

      {hiddenApplied > 0 ? (
        <section className="panel rec-notice">
          <p>
            <b>
              {hiddenApplied} {hiddenApplied === 1 ? 'job' : 'jobs'} you already
              applied to {hiddenApplied === 1 ? 'is' : 'are'} hidden.
            </b>{' '}
            The coach only shows roles you have not applied to yet.
          </p>
          <Link
            href="/applications"
            className="btn rec-refresh"
            style={{ textDecoration: 'none' }}
          >
            View applications
          </Link>
        </section>
      ) : null}

      {recs && visibleRecs.length ? (
        <>
          <div className="rec-head">
            <div>
              <h2 style={{ fontSize: 28 }}>Recommended for you</h2>
              <p className="m">
                Apply manually, or pick roles and let the Talentry agent handle
                the applications. Jobs you have already applied to are hidden.
              </p>
            </div>
            <div className="rec-head-actions">
              <button
                className="linkbtn"
                onClick={allSelected ? clearSelection : selectAll}
                disabled={agentBusy || !selectableIds.length}
              >
                {allSelected ? 'Clear selection' : 'Select all'}
              </button>
              <button
                className="linkbtn"
                onClick={() => void generate()}
                disabled={busy}
              >
                {busy ? 'Refreshing…' : 'Refresh'}
              </button>
            </div>
          </div>
          <div className="recs">
            {visibleRecs.map(item => (
              <RecommendationCard
                key={item.jobId}
                item={item}
                selected={selected.has(item.jobId)}
                onToggle={toggleSelected}
              />
            ))}
          </div>

          {selected.size > 0 ? (
            <div className="agent-bar" role="region" aria-label="Talentry agent">
              <div className="agent-bar-info">
                <b>
                  {selected.size} {selected.size === 1 ? 'job' : 'jobs'} selected
                </b>
                <span>Talentry will apply to these roles for you.</span>
              </div>
              <div className="agent-bar-actions">
                <button
                  className="linkbtn"
                  onClick={clearSelection}
                  disabled={agentBusy}
                >
                  Clear
                </button>
                <button
                  className="btn agent-btn"
                  onClick={() => void startAgent()}
                  disabled={agentBusy}
                >
                  {agentBusy
                    ? 'Starting…'
                    : `Apply ${selected.size} ${
                        selected.size === 1 ? 'job' : 'jobs'
                      } with Talentry`}
                </button>
              </div>
            </div>
          ) : null}
        </>
      ) : null}

      {recs && !recs.data.length && !loading ? (
        <section className="panel">
          <h2>No recommendations yet</h2>
          <p className="m" style={{ margin: '10px 0 20px' }}>
            We could not find a match for your profile right now. Try again as
            new roles are added.
          </p>
          <button
            className="btn coach-btn"
            onClick={() => void generate()}
            disabled={busy}
          >
            {busy ? 'Generating…' : 'Generate my recommendations'}
          </button>
        </section>
      ) : null}

      {recs && recs.data.length > 0 && !visibleRecs.length && !loading ? (
        <section className="panel">
          <h2>You have applied to every recommendation</h2>
          <p className="m" style={{ margin: '10px 0 20px' }}>
            Refresh to search the current job pool for roles you have not
            applied to yet.
          </p>
          <button
            className="btn coach-btn"
            onClick={() => void generate()}
            disabled={busy}
          >
            {busy ? 'Refreshing…' : 'Refresh recommendations'}
          </button>
        </section>
      ) : null}

      {!recs && !loading && !error ? (
        <button
          className="btn coach-btn"
          onClick={() => void generate()}
          disabled={busy}
        >
          {busy ? 'Generating…' : 'Generate my recommendations'}
        </button>
      ) : null}
    </div>
  )
}
