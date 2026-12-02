import { HttpError } from '../utils/http-error.js';
import {
  requiredIntegerArray,
  requiredString,
  throwIfInvalid,
  type Input,
} from './rules.js';

export const DOCUMENT_KINDS = ['cv', 'cover_letter'] as const;
export type DocumentKind = (typeof DOCUMENT_KINDS)[number];

const UUID =
  /^[0-9a-f]{8}-[0-9a-f]{4}-[1-5][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/i;

export function parseAgentApply(body: Input = {}): { jobIds: number[] } {
  const errors: string[] = [];
  const jobIds = requiredIntegerArray(body, 'jobIds', errors, {
    minItems: 1,
    maxItems: 50,
    min: 1,
  });
  throwIfInvalid(errors);
  return { jobIds };
}

export function parseApplicationId(raw: string): string {
  if (!UUID.test(raw)) throw new HttpError(400, 'Invalid application id.');
  return raw;
}

export function parseDocumentKind(raw: string): DocumentKind {
  if (!(DOCUMENT_KINDS as readonly string[]).includes(raw)) {
    throw new HttpError(400, 'Document must be cv or cover_letter.');
  }
  return raw as DocumentKind;
}

export function parseDocumentVersion(raw: unknown): number | undefined {
  if (raw === undefined || raw === '') return undefined;
  const version = Number(raw);
  if (!Number.isInteger(version) || version < 1) {
    throw new HttpError(400, 'version must be a positive integer.');
  }
  return version;
}

export function parseAnswers(body: Input = {}): {
  answers: { id: string; answer: string }[];
} {
  const raw = body.answers;
  // The UI sends [{ id, answer }]. A plain { id: answer } map is accepted too:
  // an older build of the code screen sent that shape, and rejecting it made
  // every emailed security code look invalid.
  const list = Array.isArray(raw)
    ? raw
    : raw && typeof raw === 'object'
      ? Object.entries(raw as Record<string, unknown>).map(([id, answer]) => ({
          id,
          answer,
        }))
      : null;
  if (!list || list.length === 0 || list.length > 50) {
    throw new HttpError(400, 'answers must be a non-empty list.');
  }
  const answers = list.map((raw) => {
    const item = raw as Input;
    const errors: string[] = [];
    const id = requiredString(item, 'id', errors, {
      notEmpty: true,
      max: 40,
    });
    const answer = requiredString(item, 'answer', errors, { max: 4000 });
    if (!answer.trim()) errors.push('answer should not be empty');
    throwIfInvalid(errors);
    return { id, answer: answer.trim() };
  });
  return { answers };
}

export function parseFieldEdit(body: Input = {}): {
  key: string;
  value: string;
} {
  const errors: string[] = [];
  const key = requiredString(body, 'key', errors, {
    notEmpty: true,
    max: 200,
  });
  const value = requiredString(body, 'value', errors, { max: 6000 });
  throwIfInvalid(errors);
  return { key, value };
}

export function parseDocument(body: Input = {}): { content: string } {
  const errors: string[] = [];
  const content = requiredString(body, 'content', errors, {
    notEmpty: true,
    max: 20000,
  });
  if (!content.trim()) errors.push('content should not be empty');
  throwIfInvalid(errors);
  return { content };
}

export function parseQueueTop(body: Input = {}): { limit: number } {
  const errors: string[] = [];
  const limit = body.limit === undefined ? 5 : Number(body.limit);
  if (!Number.isInteger(limit) || limit < 1 || limit > 10) {
    errors.push('limit must be an integer between 1 and 10');
  }
  throwIfInvalid(errors);
  return { limit };
}

export function parseSubmittedPage(query: Input = {}): {
  limit: number;
  before: { createdAt: string; id: string } | null;
} {
  const errors: string[] = [];
  const limit = query.limit === undefined ? 20 : Number(query.limit);
  if (!Number.isInteger(limit) || limit < 1 || limit > 50) {
    errors.push('limit must be an integer between 1 and 50');
  }

  let before: { createdAt: string; id: string } | null = null;
  if (query.cursor !== undefined && query.cursor !== '') {
    if (typeof query.cursor !== 'string') {
      errors.push('cursor must be a string');
    } else {
      try {
        const raw = Buffer.from(query.cursor, 'base64url').toString('utf8');
        const [createdAt, id] = raw.split('|');
        if (!createdAt || Number.isNaN(Date.parse(createdAt)) || !UUID.test(id ?? '')) {
          throw new Error('invalid cursor');
        }
        before = { createdAt, id };
      } catch {
        errors.push('cursor is not valid');
      }
    }
  }

  throwIfInvalid(errors);
  return { limit, before };
}

export function parseRetry(body: Input = {}): {
  confirmNotSubmitted: boolean;
} {
  if (
    body.confirmNotSubmitted !== undefined &&
    typeof body.confirmNotSubmitted !== 'boolean'
  ) {
    throw new HttpError(400, 'confirmNotSubmitted must be a boolean');
  }
  return { confirmNotSubmitted: body.confirmNotSubmitted === true };
}
