import { STATUS_CODES } from 'node:http';
import type { NextFunction, Request, Response } from 'express';
import { describeDatabaseError, isDatabaseUnavailable } from '../db/errors.js';
import { HttpError } from '../utils/http-error.js';

// A database outage produces one error per request. Without throttling, a
// frontend that polls every second buries every other line in the journal, so
// the real cause becomes hard to find. Log the full detail once a minute and
// count the rest.
const OUTAGE_LOG_INTERVAL_MS = 60_000;
let lastOutageLogAt = 0;
let suppressedOutages = 0;

const DATABASE_UNAVAILABLE_MESSAGE =
  'The database is temporarily unavailable. Please try again in a few minutes.';

/**
 * The single place where errors become responses. Every error body looks like
 * `{ message, error, statusCode }`, which is what the frontend already expects.
 */
export function errorHandler(
  err: unknown,
  req: Request,
  res: Response,
  _next: NextFunction,
) {
  // The database being unreachable is not a bug in the request, and it will
  // clear by itself: answer 503 so clients know to retry instead of giving up.
  if (isDatabaseUnavailable(err)) {
    logDatabaseOutage(err);
    return sendError(res, 503, DATABASE_UNAVAILABLE_MESSAGE);
  }

  // Errors we threw on purpose (validation, 401, 404, ...).
  if (err instanceof HttpError) {
    // Keep client errors visible in the journal too. Otherwise a rejected
    // action (for example, applying without a CV) looks like a silent failure.
    if (err.status >= 400 && err.status < 500) {
      const details = Array.isArray(err.details)
        ? err.details.join('; ')
        : err.details;
      console.warn(
        `${req.method ?? 'REQUEST'} ${req.originalUrl ?? req.url ?? '-'} -> ${err.status}: ${details}`,
      );
    }
    return sendError(res, err.status, err.details);
  }

  // Errors raised by Express itself, e.g. malformed JSON or a body that is too large.
  const status = (err as { status?: number })?.status;
  if (typeof status === 'number' && status >= 400 && status < 500) {
    return sendError(res, status, (err as Error).message);
  }

  // Anything else is a bug or an outage: log it, but don't leak details.
  console.error(err);
  sendError(res, 500, 'Internal server error');
}

function logDatabaseOutage(err: unknown) {
  const now = Date.now();
  if (now - lastOutageLogAt < OUTAGE_LOG_INTERVAL_MS) {
    suppressedOutages += 1;
    return;
  }

  const suppressed = suppressedOutages;
  suppressedOutages = 0;
  lastOutageLogAt = now;

  console.error(
    `Database unavailable: ${describeDatabaseError(err)}` +
      (suppressed > 0
        ? ` (${suppressed} more requests failed the same way in the last minute)`
        : ''),
  );
  // Stack trace on the first report of each minute: it is the only clue about
  // which query triggered the failure.
  if (err instanceof Error && err.stack) {
    console.error(err.stack);
  }
}

function sendError(res: Response, status: number, message: string | string[]) {
  res
    .status(status)
    .json({ message, error: STATUS_CODES[status], statusCode: status });
}
