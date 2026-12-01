import { beforeEach, describe, expect, it, vi } from 'vitest';

const { query } = vi.hoisted(() => ({ query: vi.fn() }));

vi.mock('../../src/db/pool.js', () => ({
  pool: { query, connect: vi.fn() },
}));

import { list } from '../../src/services/notifications.service.js';

describe('notifications service', () => {
  beforeEach(() => {
    query.mockReset();
  });

  it('returns the messages plus the work still waiting on the user', async () => {
    query
      .mockResolvedValueOnce({
        rows: [
          {
            id: 'n1',
            applicationId: 'a1',
            kind: 'needs_input',
            title: 'Application needs your input',
            body: 'Answer the questions to continue.',
            readAt: null,
            createdAt: '2026-12-01T08:00:00Z',
          },
        ],
      })
      .mockResolvedValueOnce({ rows: [{ n: 1 }] })
      .mockResolvedValueOnce({ rows: [{ n: 3 }] });

    const result = await list('user-1');

    expect(result.items).toHaveLength(1);
    expect(result.unread).toBe(1);
    // Three unanswered questions, not one application.
    expect(result.pending).toBe(3);
  });

  it('degrades quietly before the career service has created the table', async () => {
    query.mockRejectedValueOnce({ code: '42P01' });

    await expect(list('user-1')).resolves.toEqual({
      unread: 0,
      pending: 0,
      items: [],
    });
  });
});
