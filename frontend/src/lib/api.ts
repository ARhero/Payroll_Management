/**
 * API client.
 * - Access token lives only in memory (never localStorage); the refresh token is an HttpOnly
 *   cookie the browser sends to /api/v1/auth/ only (DECISIONS D-002).
 * - On 401 the client refreshes once (single-flight) and retries the request.
 * - The active company is sent as X-Company-Id.
 */

export const API_BASE = '/api/v1';
const COMPANY_KEY = 'payrolls.company';

export type ErrorEnvelope = {
  error: { code: string; message: string; fields: Record<string, unknown> };
};

export class ApiError extends Error {
  constructor(
    public status: number,
    public code: string,
    message: string,
    public fields: Record<string, unknown> = {},
  ) {
    super(message);
  }

  /** First message for a field, for form display. */
  field(name: string): string | undefined {
    const value = this.fields[name];
    if (Array.isArray(value)) return String(value[0]);
    if (typeof value === 'string') return value;
    return undefined;
  }
}

let accessToken: string | null = null;
let refreshing: Promise<boolean> | null = null;
const listeners = new Set<() => void>();

export function setAccessToken(token: string | null) {
  accessToken = token;
}

export function hasAccessToken() {
  return accessToken !== null;
}

/** Called when the session cannot be refreshed (signed out elsewhere, expired). */
export function onSessionExpired(listener: () => void) {
  listeners.add(listener);
  return () => {
    listeners.delete(listener);
  };
}

export function getCompanyId(): string | null {
  try {
    return localStorage.getItem(COMPANY_KEY);
  } catch {
    return null;
  }
}

export function setCompanyId(id: string | null) {
  try {
    if (id) localStorage.setItem(COMPANY_KEY, id);
    else localStorage.removeItem(COMPANY_KEY);
  } catch {
    /* storage unavailable: company falls back to the server default */
  }
}

export async function refreshAccessToken(): Promise<boolean> {
  if (!refreshing) {
    refreshing = fetch(`${API_BASE}/auth/refresh/`, {
      method: 'POST',
      credentials: 'same-origin',
      headers: { 'X-Refresh': '1' },
    })
      .then(async (res) => {
        if (!res.ok) {
          accessToken = null;
          return false;
        }
        const body = (await res.json()) as { access: string };
        accessToken = body.access;
        return true;
      })
      .catch(() => false)
      .finally(() => {
        refreshing = null;
      });
  }
  return refreshing;
}

type Query = Record<string, string | number | boolean | null | undefined>;

export type RequestOptions = {
  method?: 'GET' | 'POST' | 'PATCH' | 'PUT' | 'DELETE';
  body?: unknown;
  form?: FormData;
  query?: Query;
  /** internal: set on the retry after a refresh */
  retried?: boolean;
  raw?: boolean;
};

function buildUrl(path: string, query?: Query) {
  const url = `${API_BASE}${path}`;
  if (!query) return url;
  const params = new URLSearchParams();
  for (const [key, value] of Object.entries(query)) {
    if (value !== undefined && value !== null && value !== '') params.set(key, String(value));
  }
  const qs = params.toString();
  return qs ? `${url}?${qs}` : url;
}

async function toError(res: Response): Promise<ApiError> {
  const body = (await res.json().catch(() => null)) as ErrorEnvelope | null;
  if (body && 'error' in body) {
    return new ApiError(res.status, body.error.code, body.error.message, body.error.fields);
  }
  return new ApiError(res.status, 'error', res.statusText || 'Request failed');
}

export async function apiFetch(path: string, opts: RequestOptions = {}): Promise<Response> {
  const headers: Record<string, string> = { Accept: 'application/json' };
  if (accessToken) headers.Authorization = `Bearer ${accessToken}`;
  const company = getCompanyId();
  if (company) headers['X-Company-Id'] = company;
  let body: BodyInit | undefined;
  if (opts.form) body = opts.form;
  else if (opts.body !== undefined) {
    headers['Content-Type'] = 'application/json';
    body = JSON.stringify(opts.body);
  }
  const res = await fetch(buildUrl(path, opts.query), {
    method: opts.method ?? 'GET',
    headers,
    body,
    credentials: 'same-origin',
  });
  if (res.status === 401 && !opts.retried && !path.startsWith('/auth/login')) {
    if (await refreshAccessToken()) return apiFetch(path, { ...opts, retried: true });
    listeners.forEach((l) => l());
  }
  if (!res.ok) throw await toError(res);
  return res;
}

export async function api<T>(path: string, opts: RequestOptions = {}): Promise<T> {
  const res = await apiFetch(path, opts);
  if (res.status === 204 || res.status === 202) {
    const text = await res.text();
    return (text ? JSON.parse(text) : undefined) as T;
  }
  return (await res.json()) as T;
}

/** Download a binary endpoint (e.g. an Excel template) through the authenticated client. */
export async function downloadFile(path: string, filename: string) {
  const res = await apiFetch(path, { raw: true });
  const blob = await res.blob();
  const url = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = url;
  a.download = filename;
  a.click();
  URL.revokeObjectURL(url);
}

export type Paginated<T> = {
  count: number;
  next: string | null;
  previous: string | null;
  results: T[];
};
