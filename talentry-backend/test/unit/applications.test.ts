import { beforeEach, describe, expect, it, vi } from 'vitest';

const { query } = vi.hoisted(() => ({ query: vi.fn() }));

vi.mock('../../src/db/pool.js', () => ({ pool: { query } }));

import { statusForUser } from '../../src/services/applications.service.js';

describe('applications service', () => {
  beforeEach(() => {
    query.mockReset();
  });

  it('returns one row per applied job and prefers the agent status', async () => {
    query.mockResolvedValueOnce({
      rows: [
        { jobId: '7', source: 'agent', status: 'needs_input' },
        { jobId: '9', source: 'manual', status: 'submitted' },
      ],
    });

    const result = await statusForUser('user-1');

    expect(query).toHaveBeenCalledWith(
      expect.stringContaining('DISTINCT ON (job_id)'),
      ['user-1'],
    );
    expect(result).toEqual([
      { jobId: 7, source: 'agent', status: 'needs_input' },
      { jobId: 9, source: 'manual', status: 'submitted' },
    ]);
  });

  it('falls back to the manual list before the agent tables exist', async () => {
    query
      .mockRejectedValueOnce(Object.assign(new Error('missing'), { code: '42P01' }))
      .mockResolvedValueOnce({
        rows: [{ jobId: '7', source: 'manual', status: 'submitted' }],
      });

    const result = await statusForUser('user-1');

    expect(result).toEqual([
      { jobId: 7, source: 'manual', status: 'submitted' },
    ]);
  });
});
