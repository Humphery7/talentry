import { beforeEach, describe, expect, it, vi } from 'vitest';

const { query } = vi.hoisted(() => ({
  query: vi.fn(),
}));

vi.mock('../../src/db/pool.js', () => ({
  pool: { query, connect: vi.fn() },
}));

import { runCleanup } from '../../src/db/cleanup.js';

describe('runCleanup', () => {
  beforeEach(() => {
    query.mockReset();
    query.mockResolvedValue({ rows: [{ latest: null }], rowCount: 0 });
  });

  it('never runs VACUUM FULL or drops the embedding index', async () => {
    // Make a step report changes so the final ordinary VACUUM also runs.
    query.mockResolvedValue({ rows: [{ latest: null }], rowCount: 1 });

    await runCleanup();

    const sql = query.mock.calls.map((call) => String(call[0]));
    expect(sql.some((text) => text.includes('VACUUM (FULL'))).toBe(false);
    expect(sql.some((text) => text.includes('DROP INDEX'))).toBe(false);
    expect(sql.some((text) => text.includes('maintenance_state'))).toBe(false);
    expect(sql.some((text) => text.includes('VACUUM (ANALYZE)'))).toBe(true);
  });
});
