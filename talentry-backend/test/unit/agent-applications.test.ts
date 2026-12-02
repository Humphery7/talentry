import { beforeEach, describe, expect, it, vi } from 'vitest';

const { query } = vi.hoisted(() => ({ query: vi.fn() }));

vi.mock('../../src/db/pool.js', () => ({
  pool: { query, connect: vi.fn() },
}));

import {
  answer,
  documentPdf,
  get,
  list,
  listSubmitted,
  start,
} from '../../src/services/agent-applications.service.js';
import {
  parseAnswers,
  parseApplicationId,
  parseDocument,
  parseDocumentVersion,
  parseFieldEdit,
  parseQueueTop,
  parseRetry,
  parseSubmittedPage,
} from '../../src/validators/agent-applications.validator.js';

function jsonResponse(body: unknown, status = 202) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  });
}

describe('agent applications service', () => {
  beforeEach(() => {
    query.mockReset();
    vi.unstubAllGlobals();
  });

  it('forwards the trusted user and job ids to the career service', async () => {
    const batch = {
      batchId: '9f1c7d5e-0000-4000-8000-000000000000',
      count: 2,
      jobs: [
        { jobId: 7, status: 'queued' },
        { jobId: 9, status: 'queued' },
      ],
    };
    const fetchMock = vi.fn().mockResolvedValue(jsonResponse(batch));
    vi.stubGlobal('fetch', fetchMock);

    const result = await start('user-1', [7, 9]);

    expect(fetchMock).toHaveBeenCalledWith(
      'http://localhost:8100/agent-applications',
      expect.objectContaining({
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ user_id: 'user-1', job_ids: [7, 9] }),
      }),
    );
    expect(result).toEqual(batch);
  });

  it('turns a career service outage into a 502', async () => {
    vi.stubGlobal('fetch', vi.fn().mockRejectedValue(new Error('down')));
    const errorSpy = vi.spyOn(console, 'error').mockImplementation(() => {});

    await expect(start('user-1', [7])).rejects.toMatchObject({ status: 502 });

    errorSpy.mockRestore();
  });

  it('lists active applications plus a capped submitted preview', async () => {
    query.mockResolvedValueOnce({
      rows: [
        {
          id: 'app-1',
          jobId: '7',
          status: 'queued',
          jobTitle: 'Engineer',
          company: 'Acme',
          attentionCount: 0,
          submittedTotal: 3,
          rn: 1,
        },
      ],
    });

    const result = await list('user-1');

    expect(query).toHaveBeenCalledWith(
      expect.stringContaining('FROM agent_applications'),
      ['user-1', 20],
    );
    expect(result).toEqual({
      items: [
        {
          id: 'app-1',
          jobId: 7,
          status: 'queued',
          jobTitle: 'Engineer',
          company: 'Acme',
          attentionCount: 0,
        },
      ],
      submittedTotal: 3,
    });
  });

  it('pages the submitted archive with a cursor', async () => {
    query.mockResolvedValueOnce({
      rows: [
        {
          id: '11111111-1111-4111-8111-111111111111',
          jobId: '7',
          status: 'submitted',
          jobTitle: 'Engineer',
          company: 'Acme',
          attentionCount: 0,
          createdAt: '2026-01-02T00:00:00.000Z',
        },
      ],
    });

    const result = await listSubmitted('user-1', { limit: 1 });

    expect(query).toHaveBeenCalledWith(
      expect.stringContaining("a.status = 'submitted'"),
      ['user-1', null, null, 1],
    );
    expect(result.items).toEqual([
      {
        id: '11111111-1111-4111-8111-111111111111',
        jobId: 7,
        status: 'submitted',
        jobTitle: 'Engineer',
        company: 'Acme',
        attentionCount: 0,
        createdAt: '2026-01-02T00:00:00.000Z',
      },
    ]);
    expect(result.nextCursor).toEqual(expect.any(String));
  });

  it('returns an empty list when the agent tables have not been created', async () => {
    query.mockRejectedValueOnce(
      Object.assign(new Error('missing'), { code: '42P01' }),
    );

    await expect(list('user-1')).resolves.toEqual({
      items: [],
      submittedTotal: 0,
    });
  });

  it('adds ordered fields, grouped documents and activity to a detail', async () => {
    const detail = {
      id: 'app-1',
      jobId: 7,
      status: 'pending_approval',
      screenshot: 'base64',
      plan: {
        fields: {
          second: {
            label: 'Second',
            pos: 2,
            kind: 'text',
            required: true,
            value: 'b',
            source: 'profile',
            status: 'filled',
          },
          first: {
            label: 'First',
            pos: 1,
            kind: 'text',
            required: true,
            value: 'a',
            source: 'profile',
            status: 'filled',
          },
        },
      },
      attention: [],
      warnings: [],
      options: {},
      documents: [
        {
          kind: 'cv',
          version: 2,
          origin: 'generated',
          notes: [],
          content: 'new',
        },
        {
          kind: 'cv',
          version: 1,
          origin: 'original',
          notes: [],
          content: 'old',
        },
      ],
      result: null,
    };
    vi.stubGlobal(
      'fetch',
      vi.fn().mockResolvedValue(jsonResponse(detail, 200)),
    );
    query.mockResolvedValueOnce({
      rows: [
        {
          kind: 'ready',
          message: 'Ready for review.',
          createdAt: '2026-01-01T00:00:00.000Z',
        },
      ],
    });
    query.mockResolvedValueOnce({
      rows: [
        {
          name: 'Ada Lovelace',
          email: 'ada@example.com',
          phone: '+1 555 0100',
          location: 'Lagos, Nigeria',
          linkedinUrl: null,
          githubUrl: null,
          websiteUrl: null,
        },
      ],
    });

    const result = await get('user-1', 'app-1');

    expect(result.fields.map((field) => field.key)).toEqual([
      'first',
      'second',
    ]);
    expect(result.documents.cv.version).toBe(2);
    expect(result.documents.cv.versions).toEqual([
      { version: 2, origin: 'generated' },
      { version: 1, origin: 'original' },
    ]);
    expect(result.events).toHaveLength(1);
    expect(result.screenshot).toBe('base64');
    expect(result.candidate?.phone).toBe('+1 555 0100');
  });

  it('converts answer lists to the career dictionary shape', async () => {
    const fetchMock = vi.fn().mockResolvedValue(
      jsonResponse(
        {
          id: 'app-1',
          status: 'queued',
          answered: 1,
        },
        200,
      ),
    );
    vi.stubGlobal('fetch', fetchMock);

    await answer('user-1', 'app-1', [{ id: 'q1', answer: 'Yes' }]);

    const [url, init] = fetchMock.mock.calls[0] as [string, RequestInit];
    expect(url).toBe(
      'http://localhost:8100/agent-applications/app-1/answers?user_id=user-1',
    );
    expect(JSON.parse(init.body as string)).toEqual({
      answers: { q1: 'Yes' },
    });
  });

  it('fetches the stored PDF for the requested document version', async () => {
    const pdf = Buffer.from('%PDF-1.7 formatted cv');
    const fetchMock = vi.fn().mockResolvedValue(
      new Response(pdf, {
        status: 200,
        headers: { 'Content-Type': 'application/pdf' },
      }),
    );
    vi.stubGlobal('fetch', fetchMock);

    const file = await documentPdf('user-1', 'app-1', 'cv', 2);

    expect(fetchMock).toHaveBeenCalledWith(
      'http://localhost:8100/agent-applications/app-1/documents/cv/pdf'
        + '?version=2&user_id=user-1',
      expect.objectContaining({ signal: expect.anything() }),
    );
    expect(file.contentType).toBe('application/pdf');
    expect(file.body.toString()).toBe('%PDF-1.7 formatted cv');
  });

  it('keeps the career error when a document has no stored PDF', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn().mockResolvedValue(jsonResponse({ detail: 'No PDF.' }, 404)),
    );

    await expect(
      documentPdf('user-1', 'app-1', 'cover_letter'),
    ).rejects.toMatchObject({ status: 404 });
  });
});

describe('agent applications validators', () => {
  it('validates ids and document kinds', () => {
    expect(parseApplicationId('123e4567-e89b-42d3-a456-426614174000')).toBe(
      '123e4567-e89b-42d3-a456-426614174000',
    );
    expect(() => parseApplicationId('not-a-uuid')).toThrow();
  });

  it('validates answers, field edits and document content', () => {
    expect(parseAnswers({ answers: [{ id: 'q1', answer: ' Yes ' }] })).toEqual({
      answers: [{ id: 'q1', answer: 'Yes' }],
    });
    // Older clients posted a map; accepting it keeps a cached code screen
    // working after the payload shape changes.
    expect(parseAnswers({ answers: { q1: ' Yes ' } })).toEqual({
      answers: [{ id: 'q1', answer: 'Yes' }],
    });
    expect(() => parseAnswers({ answers: [] })).toThrow();
    expect(() => parseAnswers({ answers: { q1: '  ' } })).toThrow();
    expect(parseFieldEdit({ key: 'phone', value: '' })).toEqual({
      key: 'phone',
      value: '',
    });
    expect(() => parseDocument({ content: '   ' })).toThrow();
  });

  it('validates queue and retry bodies', () => {
    expect(parseQueueTop({})).toEqual({ limit: 5 });
    expect(parseQueueTop({ limit: 10 })).toEqual({ limit: 10 });
    expect(() => parseQueueTop({ limit: 11 })).toThrow();
    expect(parseRetry({})).toEqual({ confirmNotSubmitted: false });
    expect(parseRetry({ confirmNotSubmitted: true })).toEqual({
      confirmNotSubmitted: true,
    });
  });

  it('validates submitted archive paging', () => {
    expect(parseSubmittedPage({})).toEqual({ limit: 20, before: null });
    expect(parseSubmittedPage({ limit: '10' })).toEqual({
      limit: 10,
      before: null,
    });
    expect(() => parseSubmittedPage({ limit: '0' })).toThrow();
    expect(() => parseSubmittedPage({ limit: '51' })).toThrow();

    const cursor = Buffer.from(
      '2026-01-02T00:00:00.000Z|11111111-1111-4111-8111-111111111111',
    ).toString('base64url');
    expect(parseSubmittedPage({ cursor })).toEqual({
      limit: 20,
      before: {
        createdAt: '2026-01-02T00:00:00.000Z',
        id: '11111111-1111-4111-8111-111111111111',
      },
    });
    expect(() => parseSubmittedPage({ cursor: 'not-a-cursor' })).toThrow();
  });

  it('validates an optional document version', () => {
    expect(parseDocumentVersion(undefined)).toBeUndefined();
    expect(parseDocumentVersion('3')).toBe(3);
    expect(() => parseDocumentVersion('0')).toThrow();
    expect(() => parseDocumentVersion('latest')).toThrow();
  });
});
