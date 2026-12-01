import { pool } from '../db/pool.js';

const MISSING_TABLE = '42P01';

export interface NotificationItem {
  id: string;
  applicationId: string | null;
  kind: string;
  title: string;
  body: string;
  readAt: string | null;
  createdAt: string;
}

function isMissingTable(err: unknown): boolean {
  return (err as { code?: string }).code === MISSING_TABLE;
}

// A notification is only shown while it still describes the application. Once
// the user answers a question, approves, submits or cancels, the older message
// no longer applies and disappears even before the cleanup job deletes it.
const STILL_RELEVANT = `(n.agent_application_id IS NULL
  OR (a.status NOT IN ('submitted', 'cancelled') AND a.status = n.kind))`;

export async function list(userId: string) {
  try {
    const { rows } = await pool.query<NotificationItem>(
      `SELECT n.id,
              n.agent_application_id AS "applicationId",
              n.kind,
              n.title,
              n.body,
              n.read_at AS "readAt",
              n.created_at AS "createdAt"
       FROM notifications n
       LEFT JOIN agent_applications a ON a.id = n.agent_application_id
       WHERE n.user_id = $1
         AND ${STILL_RELEVANT}
       ORDER BY n.created_at DESC
       LIMIT 30`,
      [userId],
    );
    const unread = await pool.query<{ n: number }>(
      `SELECT count(*)::int AS n
       FROM notifications n
       LEFT JOIN agent_applications a ON a.id = n.agent_application_id
       WHERE n.user_id = $1
         AND n.read_at IS NULL
         AND ${STILL_RELEVANT}`,
      [userId],
    );
    // The badge is the work waiting on the user, not "unread": opening the
    // menu must not make an unanswered question look done. An application with
    // three unanswered questions counts as three, while an approval or code
    // request with no question list still counts as one.
    const pending = await pool.query<{ n: number }>(
      `SELECT COALESCE(
                SUM(GREATEST(jsonb_array_length(a.attention), 1)),
                0
              )::int AS n
       FROM agent_applications a
       WHERE a.user_id = $1
         AND a.status IN
           ('needs_input', 'pending_approval', 'awaiting_code', 'unconfirmed')`,
      [userId],
    );
    return {
      unread: unread.rows[0]?.n ?? 0,
      pending: pending.rows[0]?.n ?? 0,
      items: rows,
    };
  } catch (err) {
    // The career service owns this table; it may not exist before its first run.
    if (isMissingTable(err)) return { unread: 0, pending: 0, items: [] };
    throw err;
  }
}

export async function markRead(userId: string, ids: string[] | 'all') {
  try {
    if (ids === 'all') {
      await pool.query(
        `UPDATE notifications
         SET read_at = now()
         WHERE user_id = $1 AND read_at IS NULL`,
        [userId],
      );
    } else {
      await pool.query(
        `UPDATE notifications
         SET read_at = now()
         WHERE user_id = $1 AND id = ANY($2::uuid[]) AND read_at IS NULL`,
        [userId, ids],
      );
    }
    return { ok: true };
  } catch (err) {
    if (isMissingTable(err)) return { ok: true };
    throw err;
  }
}
