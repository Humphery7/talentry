// Keeps the database from growing without bound.
//
// Everything here is deliberately conservative: it only touches content that
// is already old and no longer useful, and it never removes a job someone can
// still apply to. Jobs that users applied to are kept forever (only their heavy
// description/embedding payloads are cleared).
//
// It never runs VACUUM FULL: that rewrites the whole jobs table and needs a
// second copy of it on disk, which can fill a fixed-size disk and put the
// service into read-only mode. Ordinary VACUUM reuses the freed space in place.
import { describeDatabaseError, isDatabaseUnavailable } from './errors.js';
import { pool } from './pool.js';

// One day, not zero: closing is inferred from a job missing on one crawl, and
// the next day's crawl reopens it. Immediate deletion would drop job ids and
// force a re-insert (and re-embed) whenever a board has a bad day.
const CLOSED_DELETE_DAYS = 1; // closed jobs are removed after a short grace
const CLOSED_HEAVY_DAYS = 1; // ...and keep only a slim row if referenced
const STALE_OPEN_DAYS = 30; // open jobs the crawler has not seen in 30 days
const CRAWLER_ALIVE_DAYS = 7; // only prune stale open jobs while crawling works
const CANCELLED_DELETE_HOURS = 24; // cancelled applications
const SUBMITTED_RETAIN_DAYS = 30; // keep submitted docs/details this long, then only the reference
const NOTIFICATION_DAYS = 30; // delete read notifications
const EVENT_DAYS = 30; // delete events for other finished applications
const SCREENSHOT_DAYS = 30; // drop screenshots/browser state for other finished apps

// Mirrors `classify()` in talentry-career/src/services/agent_applications/
// facts.py. Kept here so old rows can be removed even though the career
// service no longer writes them.
const SENSITIVE_QUESTION = [
  'authori[sz]ed to work|work authori[sz]ation|right to work|work permit',
  'work visa|\\mvisa\\M|sponsor|immigration|citizen|nationality',
  'salary|compensation|expected pay|desired rate|remuneration',
  'notice period|start date|available to start|relocat',
  'convict|criminal|felony|background check|drug test|conflict of interest',
  'non-?compete|restrictive covenant|gdpr|privacy policy|under oath',
  'gender|racial|ethnic|veteran|disabilit|sexual orientation|religion',
  'marital|date of birth|self-identif|equal opportunity|\\meeo\\M',
].join('|');

const RUN_EVERY_MS = 24 * 60 * 60 * 1000;
const FIRST_RUN_MS = 2 * 60 * 1000;

interface Counts {
  jobsSlimmed: number;
  jobsDeleted: number;
  applicationsDeleted: number;
  documentsDeleted: number;
  applicationsCleared: number;
  notificationsDeleted: number;
  eventsDeleted: number;
  applicationsShrunk: number;
  answersDeleted: number;
}

/**
 * Delete or shrink old rows. Safe to run repeatedly.
 * A failure in one step is logged and does not stop the others.
 */
export async function runCleanup(): Promise<Counts> {
  const counts: Counts = {
    jobsSlimmed: 0,
    jobsDeleted: 0,
    applicationsDeleted: 0,
    documentsDeleted: 0,
    applicationsCleared: 0,
    notificationsDeleted: 0,
    eventsDeleted: 0,
    applicationsShrunk: 0,
    answersDeleted: 0,
  };

  // A cancelled application is only useful as a short-lived receipt. Removing
  // it also stops it from pinning a job that would otherwise be cleaned up.
  await step('agent applications: delete cancelled', counts, async () => {
    const { rowCount } = await pool.query(
      `DELETE FROM agent_applications
       WHERE status = 'cancelled'
         AND updated_at < now() - make_interval(hours => $1)`,
      [CANCELLED_DELETE_HOURS],
    );
    counts.applicationsDeleted = rowCount ?? 0;
  });

  // Sensitive answers (work authorization, salary, legal declarations and so
  // on) are stored on the application only, never in the answer bank: the
  // right answer changes with the job and the country. This removes anything
  // saved by earlier versions. The pattern mirrors `classify()` in the career
  // service's facts.py.
  await step('applicant answers: delete sensitive', counts, async () => {
    const { rowCount } = await pool.query(
      `DELETE FROM applicant_answers
       WHERE question ~* $1`,
      [SENSITIVE_QUESTION],
    );
    counts.answersDeleted = rowCount ?? 0;
  });

  // A submitted application is kept as a permanent "already applied" record,
  // but the generated CV/cover letter and the filled-in form details are only
  // useful for a short review window. After that the row keeps the reference
  // (user, job, status, submitted date) and nothing else.
  await step('agent documents: delete old submitted files', counts, async () => {
    const { rowCount } = await pool.query(
      `DELETE FROM agent_application_documents d
       USING agent_applications a
       WHERE d.agent_application_id = a.id
         AND a.status = 'submitted'
         AND COALESCE(a.completed_at, a.submitted_at, a.updated_at)
             < now() - make_interval(days => $1)`,
      [SUBMITTED_RETAIN_DAYS],
    );
    counts.documentsDeleted = rowCount ?? 0;
  });

  await step('agent applications: keep only the submitted reference', counts, async () => {
    const { rowCount } = await pool.query(
      `UPDATE agent_applications
       SET plan = '{}'::jsonb,
           attention = '[]'::jsonb,
           warnings = '[]'::jsonb,
           options = '{}'::jsonb,
           approved_snapshot = NULL,
           browser_state = NULL,
           screenshot = NULL,
           result = NULL,
           error = NULL
       WHERE status = 'submitted'
         AND COALESCE(completed_at, submitted_at, updated_at)
             < now() - make_interval(days => $1)
         AND (
           plan <> '{}'::jsonb
           OR attention <> '[]'::jsonb
           OR warnings <> '[]'::jsonb
           OR options <> '{}'::jsonb
           OR approved_snapshot IS NOT NULL
           OR browser_state IS NOT NULL
           OR screenshot IS NOT NULL
           OR result IS NOT NULL
           OR error IS NOT NULL
         )`,
      [SUBMITTED_RETAIN_DAYS],
    );
    counts.applicationsCleared = rowCount ?? 0;
  });

  await step('agent events: delete old submitted history', counts, async () => {
    const { rowCount } = await pool.query(
      `DELETE FROM agent_application_events e
       USING agent_applications a
       WHERE e.agent_application_id = a.id
         AND a.status = 'submitted'
         AND e.created_at < now() - make_interval(days => $1)`,
      [SUBMITTED_RETAIN_DAYS],
    );
    counts.eventsDeleted += rowCount ?? 0;
  });

  await step('notifications: delete old submitted items', counts, async () => {
    const { rowCount } = await pool.query(
      `DELETE FROM notifications n
       USING agent_applications a
       WHERE n.agent_application_id = a.id
         AND a.status = 'submitted'
         AND COALESCE(a.completed_at, a.submitted_at, a.updated_at)
             < now() - make_interval(days => $1)`,
      [SUBMITTED_RETAIN_DAYS],
    );
    counts.notificationsDeleted += rowCount ?? 0;
  });

  // Only prune "open" jobs when the crawler is still working. Otherwise a long
  // crawler outage would make every job look stale and wipe the board.
  const crawlerActive = await isCrawlerActive();

  // Closed jobs nobody applied to, saved or interviewed for are just dead
  // weight. A short grace period lets a job that briefly disappeared return.
  await step('jobs: delete old unreferenced jobs', counts, async () => {
    const { rowCount } = await pool.query(
      `DELETE FROM jobs j
       WHERE (
           (j.status = 'closed'
            AND CASE WHEN j.closed_at ~ '^[0-9]{4}-'
                     THEN j.closed_at::timestamptz END
                < now() - make_interval(days => $1))
           OR
           ($2::boolean
            AND j.status = 'open'
            AND j.last_seen_at::timestamptz
                < now() - make_interval(days => $3))
         )
         AND NOT EXISTS (SELECT 1 FROM applications a WHERE a.job_id = j.id)
         AND NOT EXISTS (SELECT 1 FROM agent_applications a WHERE a.job_id = j.id)
         AND NOT EXISTS (SELECT 1 FROM interview_attempts i WHERE i.job_id = j.id)`,
      [CLOSED_DELETE_DAYS, crawlerActive, STALE_OPEN_DAYS],
    );
    counts.jobsDeleted = rowCount ?? 0;
  });

  // Jobs that do have user history stay, because deleting them would cascade
  // into that history. They only lose their heavy payload.
  await step('jobs: clear old payloads', counts, async () => {
    const { rowCount } = await pool.query(
      `UPDATE jobs
       SET description = NULL,
           embedding = NULL,
           embedding_text_hash = NULL,
           embedding_updated_at = NULL
       WHERE (
           (status = 'closed'
            AND CASE WHEN closed_at ~ '^[0-9]{4}-'
                     THEN closed_at::timestamptz END
                < now() - make_interval(days => $1))
           OR
           ($2::boolean
            AND status = 'open'
            AND last_seen_at::timestamptz
                < now() - make_interval(days => $3))
         )
         AND (description IS NOT NULL OR embedding IS NOT NULL
              OR embedding_text_hash IS NOT NULL)`,
      [CLOSED_HEAVY_DAYS, crawlerActive, STALE_OPEN_DAYS],
    );
    counts.jobsSlimmed = rowCount ?? 0;
  });

  await step('notifications: delete old read items', counts, async () => {
    const { rowCount } = await pool.query(
      `DELETE FROM notifications
       WHERE read_at IS NOT NULL
         AND created_at < now() - make_interval(days => $1)`,
      [NOTIFICATION_DAYS],
    );
    counts.notificationsDeleted = rowCount ?? 0;
  });

  // Active applications keep their event history; finished ones do not need it.
  await step('agent events: delete old finished history', counts, async () => {
    const { rowCount } = await pool.query(
      `DELETE FROM agent_application_events e
       USING agent_applications a
       WHERE e.agent_application_id = a.id
         AND e.created_at < now() - make_interval(days => $1)
         AND a.status IN
           ('submitted', 'unconfirmed', 'failed', 'cancelled')`,
      [EVENT_DAYS],
    );
    counts.eventsDeleted = rowCount ?? 0;
  });

  // Screenshots and browser session state are the largest columns on an
  // application. Once it is finished and old, neither is needed.
  await step('agent applications: drop old screenshots/state', counts, async () => {
    const { rowCount } = await pool.query(
      `UPDATE agent_applications
       SET screenshot = NULL,
           browser_state = NULL
       WHERE status IN ('submitted', 'unconfirmed', 'failed', 'cancelled')
         AND completed_at < now() - make_interval(days => $1)
         AND (screenshot IS NOT NULL OR browser_state IS NOT NULL)`,
      [SCREENSHOT_DAYS],
    );
    counts.applicationsShrunk = rowCount ?? 0;
  });

  const changed =
    counts.jobsSlimmed +
    counts.jobsDeleted +
    counts.applicationsDeleted +
    counts.documentsDeleted +
    counts.applicationsCleared +
    counts.notificationsDeleted +
    counts.eventsDeleted +
    counts.applicationsShrunk +
    counts.answersDeleted >
    0;

  if (changed) {
    console.log('DB cleanup:', counts);
  }

  // VACUUM cannot run inside a transaction. It lets Postgres reuse the space
  // freed above instead of only marking rows dead.
  if (changed) {
    try {
      await pool.query(
        'VACUUM (ANALYZE) jobs, notifications, agent_applications, agent_application_documents, agent_application_events, applicant_answers',
      );
    } catch (err) {
      console.error('DB cleanup: vacuum failed:', err);
    }
  }

  return counts;
}

async function isCrawlerActive(): Promise<boolean> {
  try {
    const { rows } = await pool.query<{ latest: Date | null }>(
      `SELECT max(last_seen_at::timestamptz) AS latest FROM jobs`,
    );
    const latest = rows[0]?.latest;
    if (latest == null) return false;
    return (
      Date.now() - new Date(latest).getTime() <
      CRAWLER_ALIVE_DAYS * 24 * 60 * 60 * 1000
    );
  } catch (err) {
    // Never delete open jobs just because this check failed.
    console.error('DB cleanup: could not check crawler activity:', err);
    return false;
  }
}

async function step(
  name: string,
  counts: Counts,
  fn: () => Promise<void>,
): Promise<void> {
  try {
    await fn();
  } catch (err) {
    console.error(`DB cleanup failed (${name}):`, err);
  }
}

/** Run once shortly after boot, then once a day. */
export function startCleanupSchedule(): void {
  const run = () => {
    void runCleanup().catch((err) => {
      if (isDatabaseUnavailable(err)) {
        console.error(`DB cleanup skipped: ${describeDatabaseError(err)}`);
        return;
      }
      console.error('DB cleanup failed:', err);
    });
  };
  setTimeout(run, FIRST_RUN_MS).unref();
  setInterval(run, RUN_EVERY_MS).unref();
}
