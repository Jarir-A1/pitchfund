import { HttpClient, HttpErrorResponse, HttpInterceptorFn, HttpParams } from '@angular/common/http';
import { Injectable, inject } from '@angular/core';
import { QueryClient } from '@tanstack/angular-query';
import { catchError, firstValueFrom, throwError } from 'rxjs';
import { ME_KEY } from './session';
import { ToastService } from './toast';

/**
 * Typed client for the PitchFund API.
 *
 * - Same-origin requests to /api/* (the dev server proxy and the production web server
 *   pass them on to the Flask API), so the httpOnly session cookie travels automatically.
 * - Every state-changing request carries `X-PF-Request: 1` (see `apiInterceptor`), which
 *   the backend requires as CSRF protection.
 * - Errors arrive as {"error": {code, message, field, details}} and are thrown as ApiError,
 *   whose `message` is already written for people.
 */

export type ErrorBody = {
  error: { code: string; message: string; field: string | null; details: Record<string, unknown> };
};

export class ApiError extends Error {
  readonly status: number;
  readonly code: string;
  readonly field: string | null;
  readonly details: Record<string, unknown>;

  constructor(status: number, body: Partial<ErrorBody['error']> | undefined) {
    super(body?.message || `Request failed (${status})`);
    this.name = 'ApiError';
    this.status = status;
    this.code = body?.code || 'HTTP_ERROR';
    this.field = body?.field ?? null;
    this.details = body?.details ?? {};
  }
}

export type Query = Record<string, string | number | boolean | null | undefined>;

function apiPath(path: string): string {
  return path.startsWith('/api/') ? path : `/api${path.startsWith('/') ? '' : '/'}${path}`;
}

function toParams(query?: Query): HttpParams | undefined {
  if (!query) return undefined;
  let params = new HttpParams();
  for (const [key, value] of Object.entries(query)) {
    if (value === undefined || value === null || value === '') continue;
    params = params.set(key, String(value));
  }
  return params;
}

/**
 * Adds the CSRF header to every state-changing call to the API, and notices an expired session:
 * a 401 on any call other than /auth/* (a wrong password is a 401 too, and /auth/me has its own
 * handling) means the cookie is no longer valid. "Nobody is signed in" is then written to the
 * cached `me`, and the app shell sends the visitor to /login?next=<this page>.
 */
export const apiInterceptor: HttpInterceptorFn = (req, next) => {
  if (!req.url.startsWith('/api/')) return next(req);
  const qc = inject(QueryClient);
  const toast = inject(ToastService);
  let headers = req.headers.set('Accept', 'application/json');
  if (req.method !== 'GET' && req.method !== 'HEAD') headers = headers.set('X-PF-Request', '1');
  const isAuthCall = req.url.startsWith('/api/auth/');
  return next(req.clone({ headers })).pipe(
    catchError((err: unknown) => {
      // Only react when the app believed someone was signed in, so several parallel 401s act once.
      if (err instanceof HttpErrorResponse && err.status === 401 && !isAuthCall && qc.getQueryData(ME_KEY)) {
        qc.setQueryData(ME_KEY, null);
        toast.info('Your session has ended', { description: 'Sign in again to continue.' });
      }
      return throwError(() => err);
    }),
  );
};

function toApiError(err: unknown): unknown {
  if (!(err instanceof HttpErrorResponse)) return err;
  if (err.status === 0) {
    return new ApiError(0, {
      code: 'NETWORK_ERROR',
      message: 'Cannot reach the PitchFund server. Check your connection and try again.',
    });
  }
  let body: unknown = err.error;
  if (typeof body === 'string') {
    const text: string = body;
    try {
      body = JSON.parse(text);
    } catch {
      return new ApiError(err.status, { message: text || undefined });
    }
  }
  const errorBody = (body as ErrorBody | null | undefined)?.error;
  return new ApiError(err.status, errorBody ?? undefined);
}

@Injectable({ providedIn: 'root' })
export class Api {
  private readonly http = inject(HttpClient);

  async request<T>(method: string, path: string, opts: { query?: Query; body?: unknown } = {}): Promise<T> {
    try {
      const result = await firstValueFrom(
        this.http.request<T>(method, apiPath(path), {
          body: opts.body,
          params: toParams(opts.query),
          observe: 'body',
          responseType: 'json',
          cache: 'no-store',
        }),
      );
      return (result ?? undefined) as T;
    } catch (err) {
      throw toApiError(err);
    }
  }

  get<T>(path: string, query?: Query): Promise<T> {
    return this.request<T>('GET', path, { query });
  }
  post<T>(path: string, body?: unknown): Promise<T> {
    return this.request<T>('POST', path, { body: body ?? {} });
  }
  put<T>(path: string, body?: unknown): Promise<T> {
    return this.request<T>('PUT', path, { body: body ?? {} });
  }
  patch<T>(path: string, body?: unknown): Promise<T> {
    return this.request<T>('PATCH', path, { body: body ?? {} });
  }
  delete<T>(path: string, body?: unknown): Promise<T> {
    return this.request<T>('DELETE', path, body === undefined ? {} : { body });
  }
  /** Multipart upload: the browser sets the multipart boundary itself. */
  upload<T>(path: string, form: FormData): Promise<T> {
    return this.request<T>('POST', path, { body: form });
  }
}

/** Turn any thrown value into a sentence for a toast or an inline error. */
export function errorMessage(err: unknown): string {
  if (err instanceof ApiError) return err.message;
  if (err instanceof Error) return err.message;
  return 'Something went wrong.';
}

export function isApiError(err: unknown, code?: string): err is ApiError {
  return err instanceof ApiError && (code === undefined || err.code === code);
}
