import { afterEach, describe, expect, it, vi } from 'vitest';

import { api, ApiError, onSessionExpired, setAccessToken } from './api';

const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status });

afterEach(() => {
  vi.unstubAllGlobals();
  setAccessToken(null);
});

describe('api client', () => {
  it('refreshes once on 401 and retries with the new token', async () => {
    setAccessToken('old');
    const fetchFn = vi
      .fn()
      .mockResolvedValueOnce(
        json({ error: { code: 'token_not_valid', message: '', fields: {} } }, 401),
      )
      .mockResolvedValueOnce(json({ access: 'new' }))
      .mockResolvedValueOnce(json({ ok: true }));
    vi.stubGlobal('fetch', fetchFn);

    await expect(api('/employees/')).resolves.toEqual({ ok: true });
    expect(fetchFn).toHaveBeenCalledTimes(3);
    expect(fetchFn.mock.calls[1]![0]).toBe('/api/v1/auth/refresh/');
    expect((fetchFn.mock.calls[1]![1] as RequestInit).headers).toEqual({ 'X-Refresh': '1' });
    const retryHeaders = (fetchFn.mock.calls[2]![1] as RequestInit).headers as Record<
      string,
      string
    >;
    expect(retryHeaders.Authorization).toBe('Bearer new');
  });

  it('signals session expiry when the refresh fails', async () => {
    const expired = vi.fn();
    const off = onSessionExpired(expired);
    vi.stubGlobal(
      'fetch',
      vi
        .fn()
        .mockResolvedValueOnce(
          json({ error: { code: 'x', message: 'Please sign in.', fields: {} } }, 401),
        )
        .mockResolvedValueOnce(json({ error: { code: 'x', message: '', fields: {} } }, 401)),
    );
    await expect(api('/employees/')).rejects.toBeInstanceOf(ApiError);
    expect(expired).toHaveBeenCalledOnce();
    off();
  });

  it('parses the error envelope including field errors', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn().mockResolvedValue(
        json(
          {
            error: {
              code: 'invalid',
              message: 'Please correct the errors.',
              fields: { pan: ['Enter a valid PAN.'] },
            },
          },
          400,
        ),
      ),
    );
    const err = (await api('/employees/', { method: 'POST', body: {} }).catch(
      (e) => e,
    )) as ApiError;
    expect(err.status).toBe(400);
    expect(err.code).toBe('invalid');
    expect(err.field('pan')).toBe('Enter a valid PAN.');
  });

  it('serialises query parameters and skips empty ones', async () => {
    const fetchFn = vi.fn().mockResolvedValue(json({}));
    vi.stubGlobal('fetch', fetchFn);
    await api('/employees/', { query: { q: 'ana', page: 2, branch: '', status: undefined } });
    expect(fetchFn.mock.calls[0]![0]).toBe('/api/v1/employees/?q=ana&page=2');
  });
});
