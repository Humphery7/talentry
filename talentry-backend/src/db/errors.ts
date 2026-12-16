// Recognising the difference between "this request was bad" and "the database
// is gone" matters: the first is the caller's problem (4xx), the second is ours
// and will fix itself, so it should be a 503 the client can retry.

// SQLSTATE classes and codes Postgres uses when the *server* cannot serve us.
// 53xxx is "insufficient_resources" (disk, memory, connection slots, quota),
// 57Pxx is "operator intervention" (shutdown, crash, cannot_connect_now) and
// 08xxx is a broken or refused connection.
const SERVER_UNAVAILABLE_SQLSTATES = new Set([
  '53000', // insufficient_resources — Neon reports its quota limit this way
  '53100', // disk_full
  '53200', // out_of_memory
  '53300', // too_many_connections
  '53400', // configuration_limit_exceeded
  '57P01', // admin_shutdown
  '57P02', // crash_shutdown
  '57P03', // cannot_connect_now
  '08000', // connection_exception
  '08001', // sqlclient_unable_to_establish_sqlconnection
  '08003', // connection_does_not_exist
  '08004', // sqlserver_rejected_establishment_of_sqlconnection
  '08006', // connection_failure
  '08007', // transaction_resolution_unknown
]);

// The same failures as they surface from Node's network layer, before
// Postgres has sent an SQLSTATE.
const NETWORK_CODES = new Set([
  'ECONNREFUSED',
  'ECONNRESET',
  'EHOSTUNREACH',
  'ENETUNREACH',
  'ENOTFOUND',
  'EAI_AGAIN',
  'ETIMEDOUT',
  'EPIPE',
]);

// Every message Neon puts in front of a quota block. The code is 53000, but
// the pooler sometimes forwards only the text.
const MESSAGE_HINTS = [
  'exceeded the quota',
  'too many clients',
  'too many connections',
  'remaining connection slots',
  'the database system is starting up',
  'the database system is shutting down',
  'connection terminated unexpectedly',
  'server closed the connection unexpectedly',
  'connection is bad',
  'network is unreachable',
  'getaddrinfo',
];

/**
 * True when the error means "the database cannot serve this right now", as
 * opposed to "the query or the input was wrong".
 */
export function isDatabaseUnavailable(err: unknown): boolean {
  const candidate = err as { code?: unknown; message?: unknown } | null;
  if (!candidate) return false;

  const code = typeof candidate.code === 'string' ? candidate.code : '';
  if (SERVER_UNAVAILABLE_SQLSTATES.has(code) || NETWORK_CODES.has(code)) {
    return true;
  }

  const message =
    typeof candidate.message === 'string' ? candidate.message.toLowerCase() : '';
  return MESSAGE_HINTS.some((hint) => message.includes(hint));
}

/**
 * One line for the logs. Postgres and psycopg both produce multi-line,
 * multi-host messages; the stack trace is only useful the first time.
 */
export function describeDatabaseError(err: unknown): string {
  const candidate = err as { code?: unknown; message?: unknown } | null;
  const code = typeof candidate?.code === 'string' ? `[${candidate.code}] ` : '';
  const message =
    typeof candidate?.message === 'string' ? candidate.message : String(err);
  const firstLine = message.split('\n')[0].trim();
  return `${code}${firstLine}`.slice(0, 300);
}
