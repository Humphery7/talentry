import { describe, expect, it, vi } from 'vitest';

vi.mock('../../src/db/pool.js', () => ({ pool: { query: vi.fn() } }));

import {
  LEGACY_REGION_ALIASES,
  REGION_BY_SLUG,
} from '../../src/services/job-locations.js';
import { buildWhere } from '../../src/services/jobs.service.js';

/** The regex list a location filter produced, as one searchable string. */
function regionPatterns(slug: string): string {
  const { params } = buildWhere({ loc: slug });
  return JSON.stringify(params);
}

describe('location regions', () => {
  it('lists the Middle East and Africa separately', () => {
    expect(REGION_BY_SLUG['middle-east']?.label).toBe('Middle East');
    expect(REGION_BY_SLUG.africa?.label).toBe('Africa');
    expect(REGION_BY_SLUG.mena).toBeUndefined();
  });

  it('expands the legacy mena slug to both regions', () => {
    expect(LEGACY_REGION_ALIASES.mena).toEqual(['middle-east', 'africa']);

    const patterns = regionPatterns('mena');
    expect(patterns).toContain('dubai');
    expect(patterns).toContain('lagos');
  });

  it('keeps the new regions distinct', () => {
    expect(regionPatterns('middle-east')).toContain('dubai');
    expect(regionPatterns('middle-east')).not.toContain('lagos');
    expect(regionPatterns('africa')).toContain('lagos');
    expect(regionPatterns('africa')).not.toContain('dubai');
  });
});
