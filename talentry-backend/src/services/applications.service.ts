import { pool } from '../db/pool.js';
import { HttpError } from '../utils/http-error.js';

/** Postgres error code for "unique constraint violated". */
const UNIQUE_VIOLATION = '23505';

export async function apply(userId: string, jobId: number) {
  const job = await pool.query('SELECT id FROM jobs WHERE id = $1', [jobId]);
  if (!job.rowCount) throw new HttpError(409, 'Job does not exist.');

  try {
    const { rows } = await pool.query(
      'INSERT INTO applications (user_id, job_id) VALUES ($1, $2) RETURNING id, job_id AS "jobId", created_at AS "createdAt"',
      [userId, jobId],
    );
    return { ok: true, ...rows[0] };
  } catch (err) {
    // Applying twice to the same job is not an error: answer "ok" and flag it.
    if ((err as { code?: string }).code === UNIQUE_VIOLATION) {
      return { ok: true, jobId, duplicate: true };
    }
    throw err;
  }
}

export async function listForUser(userId: string) {
  const { rows } = await pool.query(
    `SELECT a.job_id AS "jobId", j.title, c.name AS company, a.created_at AS "createdAt"
     FROM applications a JOIN jobs j ON j.id = a.job_id
     LEFT JOIN companies c ON c.slug = j.company_slug
     WHERE a.user_id = $1 ORDER BY a.created_at DESC`,
    [userId],
  );
  return rows;
}

export interface AppliedJob {
  jobId: number;
  status: string;
  source: 'manual' | 'agent';
}

/**
 * Every job this user has applied to, from both the manual "I applied" list and
 * the agent. A cancelled agent run did not submit anything, so it is excluded.
 *
 * The UI uses this to put an "Applied" badge on job cards and to stop a second
 * application before it is queued. The agent's status wins over the manual flag
 * because it carries the useful progress state ("queued", "needs_input", ...).
 */
export async function statusForUser(userId: string): Promise<AppliedJob[]> {
  try {
    const { rows } = await pool.query<AppliedJob>(
      `SELECT DISTINCT ON (job_id)
              job_id AS "jobId", source, status, created_at
       FROM (
         SELECT job_id, 'manual'::text AS source, 'submitted'::text AS status,
                created_at
         FROM applications
         WHERE user_id = $1
         UNION ALL
         SELECT job_id, 'agent'::text AS source, status, created_at
         FROM agent_applications
         WHERE user_id = $1 AND status <> 'cancelled'
       ) applied
       ORDER BY job_id, (source = 'agent') DESC, created_at DESC`,
      [userId],
    );
    return rows.map((row) => ({
      jobId: Number(row.jobId),
      status: row.status,
      source: row.source,
    }));
  } catch (err) {
    // The agent tables are created by the career service. Before its first run
    // the manual list still has to work.
    if ((err as { code?: string }).code === '42P01') {
      const { rows } = await pool.query<AppliedJob>(
        `SELECT job_id AS "jobId", 'manual'::text AS source,
                'submitted'::text AS status
         FROM applications
         WHERE user_id = $1`,
        [userId],
      );
      return rows.map((row) => ({ ...row, jobId: Number(row.jobId) }));
    }
    throw err;
  }
}
