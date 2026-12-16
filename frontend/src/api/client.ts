import createClient from 'openapi-fetch';
import { accessToken, onUnauthorized } from '../app/auth';
import type { paths, Problem } from './types';

/**
 * Typed client for /api/v1. Contract paths already include `/api/v1`, so the base URL is
 * the page origin: in dev Vite proxies `/api` to the backend on :8000; in production the
 * gateway serves both the SPA and the API. `fetch` is resolved per call so MSW (tests,
 * mock mode) can patch it after this module was imported.
 */
export const api = createClient<paths>({
  baseUrl: typeof window !== 'undefined' ? window.location.origin : 'http://localhost',
  fetch: async (request: Request) => {
    const token = accessToken();
    if (token) request.headers.set('Authorization', `Bearer ${token}`);
    const res = await globalThis.fetch(request);
    if (res.status === 401) onUnauthorized();
    return res;
  },
});

export interface FieldError {
  field: string;
  message: string;
}

/** Error thrown by hooks; carries the RFC 7807 problem body from the server. */
export class ApiError extends Error {
  readonly status: number;
  readonly problem: Problem;
  readonly fieldErrors: FieldError[];

  constructor(status: number, problem: Problem) {
    super(problem.detail ? `${problem.title}: ${problem.detail}` : problem.title);
    this.name = 'ApiError';
    this.status = status;
    this.problem = problem;
    this.fieldErrors = extractFieldErrors(problem);
  }
}

type LooseError = { loc?: unknown; msg?: unknown; message?: unknown; field?: unknown };

/**
 * 422 problems converted from FastAPI validation errors may carry an extension list
 * (`errors`) of `{loc, msg}`. It is not a guaranteed field, so parse defensively and fall
 * back to `detail` for display.
 */
function extractFieldErrors(problem: Problem): FieldError[] {
  const bag = problem as Problem & Record<string, unknown>;
  const list = Array.isArray(bag.errors) ? bag.errors : [];
  return (list as LooseError[]).flatMap((e) => {
    const loc = Array.isArray(e.loc) ? e.loc.filter((p) => p !== 'body') : [];
    const field = typeof e.field === 'string' ? e.field : loc.join('.');
    const message =
      typeof e.msg === 'string' ? e.msg : typeof e.message === 'string' ? e.message : '';
    return field && message ? [{ field, message }] : [];
  });
}

function toProblem(status: number, body: unknown): Problem {
  if (body && typeof body === 'object') {
    const rec = body as Record<string, unknown>;
    if (typeof rec.title === 'string') {
      return { ...(rec as Partial<Problem>), status, title: rec.title };
    }
    // Plain FastAPI error shape `{detail: ...}` (should not happen per contract).
    if ('detail' in rec) {
      return {
        status,
        title: `HTTP ${status}`,
        detail: typeof rec.detail === 'string' ? rec.detail : null,
        ...(Array.isArray(rec.detail) ? { errors: rec.detail } : {}),
      } as Problem;
    }
  }
  return { status, title: `HTTP ${status}`, detail: typeof body === 'string' ? body : null };
}

interface FetchResult<T> {
  data?: T;
  error?: unknown;
  response: Response;
}

/** Return `data` or throw an ApiError built from the problem body. */
export function unwrap<T>(result: FetchResult<T>): T {
  if (result.error !== undefined || !result.response.ok) {
    throw new ApiError(result.response.status, toProblem(result.response.status, result.error));
  }
  return result.data as T;
}

export function errorMessage(err: unknown): string {
  if (err instanceof Error) return err.message;
  return 'Unexpected error';
}
