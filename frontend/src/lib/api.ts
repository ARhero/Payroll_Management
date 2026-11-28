/**
 * Minimal API client. Phase 1 adds the in-memory access token, refresh-cookie rotation,
 * the X-Company-Id header and the error envelope type. Types come from `npm run api:types`.
 */

export const API_BASE = '/api/v1';

export class ApiError extends Error {
  constructor(
    public status: number,
    message: string,
    public body?: unknown,
  ) {
    super(message);
  }
}

export async function apiGet<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(`${API_BASE}${path}`, {
    credentials: 'same-origin',
    headers: { Accept: 'application/json' },
    ...init,
  });
  const body = await response.json().catch(() => undefined);
  if (!response.ok) throw new ApiError(response.status, response.statusText, body);
  return body as T;
}
