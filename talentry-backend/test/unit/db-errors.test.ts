import type { NextFunction, Request, Response } from 'express';
import { describe, expect, it, vi } from 'vitest';
import {
  describeDatabaseError,
  isDatabaseUnavailable,
} from '../../src/db/errors.js';
import { errorHandler } from '../../src/middleware/error-handler.js';

function mockResponse() {
  const res = {
    statusCode: 0,
    body: undefined as unknown,
    status: vi.fn(),
    json: vi.fn(),
  };
  res.status.mockImplementation((code: number) => {
    res.statusCode = code;
    return res;
  });
  res.json.mockImplementation((body: unknown) => {
    res.body = body;
    return res;
  });
  return res;
}

function run(err: unknown) {
  const res = mockResponse();
  errorHandler(
    err,
    {} as Request,
    res as unknown as Response,
    (() => undefined) as NextFunction,
  );
  return res;
}

describe('isDatabaseUnavailable', () => {
  it('treats a Neon quota block as an outage, not a bad request', () => {
    expect(
      isDatabaseUnavailable({
        code: '53000',
        message: 'Your account or project has exceeded the quota.',
      }),
    ).toBe(true);
  });

  it('treats a refused TCP connection as an outage', () => {
    expect(
      isDatabaseUnavailable({ code: 'ECONNREFUSED', message: 'connect failed' }),
    ).toBe(true);
  });

  it('leaves ordinary query errors alone', () => {
    expect(
      isDatabaseUnavailable({
        code: '23505',
        message: 'duplicate key value violates unique constraint',
      }),
    ).toBe(false);
    expect(isDatabaseUnavailable(new Error('boom'))).toBe(false);
    expect(isDatabaseUnavailable(undefined)).toBe(false);
  });
});

describe('errorHandler', () => {
  it('answers 503 when the database is down', () => {
    const res = run({
      code: '53000',
      message: 'Your account or project has exceeded the quota.',
    });

    expect(res.statusCode).toBe(503);
    expect(res.body).toEqual({
      message:
        'The database is temporarily unavailable. Please try again in a few minutes.',
      error: 'Service Unavailable',
      statusCode: 503,
    });
  });

  it('still answers 500 for real bugs', () => {
    const res = run(new Error('undefined is not a function'));

    expect(res.statusCode).toBe(500);
    expect(res.body).toEqual({
      message: 'Internal server error',
      error: 'Internal Server Error',
      statusCode: 500,
    });
  });
});

describe('describeDatabaseError', () => {
  it('keeps the first line and the SQLSTATE only', () => {
    const text = describeDatabaseError({
      code: '53000',
      message: 'first line\nsecond line\nthird line',
    });

    expect(text).toBe('[53000] first line');
  });
});
