import { QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { setAccessToken } from '@/lib/api';
import type { Me } from '@/lib/types';

import { AppRoutes, makeQueryClient } from './App';
import { AuthProvider } from './auth';

const json = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } });

const ME: Me = {
  user: {
    public_id: 'u1',
    email: 'dev@alpha.test',
    full_name: 'Devi Das',
    is_platform_admin: false,
    mfa_enabled: false,
  },
  tenant: { public_id: 't1', name: 'Alpha' },
  employee: {
    public_id: 'e1',
    employee_code: 'ALP0003',
    full_name: 'Devi Das',
    designation: 'Engineer',
    company_id: 'c1',
  },
  companies: [{ public_id: 'c1', name: 'Alpha Pvt Ltd' }],
  company: { public_id: 'c1', name: 'Alpha Pvt Ltd' },
  permissions: { 'employee.view': ['own'], 'org_chart.view': ['own'] },
};

type Handler = (url: string, init: RequestInit) => Response | undefined;

function mockFetch(handler: Handler) {
  const fn = vi.fn(async (input: RequestInfo | URL, init: RequestInit = {}) => {
    const url = String(input);
    return handler(url, init) ?? json({ count: 0, next: null, previous: null, results: [] });
  });
  vi.stubGlobal('fetch', fn);
  return fn;
}

function renderAt(path: string) {
  return render(
    <QueryClientProvider client={makeQueryClient()}>
      <MemoryRouter initialEntries={[path]}>
        <AuthProvider>
          <AppRoutes />
        </AuthProvider>
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

afterEach(() => {
  vi.unstubAllGlobals();
  setAccessToken(null);
});

describe('authentication flow', () => {
  it('sends anonymous visitors to the sign-in page', async () => {
    mockFetch((url) =>
      url.includes('/auth/refresh/')
        ? json({ error: { code: 'x', message: 'x', fields: {} } }, 401)
        : undefined,
    );
    renderAt('/admin/employees');
    expect(await screen.findByRole('heading', { name: 'Sign in' })).toBeInTheDocument();
  });

  it('asks for the authenticator code when the server requires it, then signs in', async () => {
    let otpSent: string | undefined;
    mockFetch((url, init) => {
      if (url.includes('/auth/refresh/'))
        return json({ error: { code: 'x', message: '', fields: {} } }, 401);
      if (url.includes('/auth/login/')) {
        const body = JSON.parse(String(init.body)) as { otp?: string };
        if (!body.otp)
          return json(
            { error: { code: 'otp_required', message: 'Enter the code', fields: {} } },
            401,
          );
        otpSent = body.otp;
        return json({ access: 'token-1' });
      }
      if (url.includes('/auth/me/')) return json(ME);
      return undefined;
    });
    renderAt('/login');
    fireEvent.change(await screen.findByLabelText('Email'), {
      target: { value: 'dev@alpha.test' },
    });
    fireEvent.change(screen.getByLabelText('Password'), { target: { value: 'secret-password' } });
    fireEvent.click(screen.getByRole('button', { name: 'Sign in' }));
    const otp = await screen.findByLabelText('Authenticator code');
    fireEvent.change(otp, { target: { value: '123456' } });
    fireEvent.click(screen.getByRole('button', { name: 'Sign in' }));
    expect(await screen.findByRole('heading', { name: 'Hello, Devi' })).toBeInTheDocument();
    expect(otpSent).toBe('123456');
  });

  it('shows the server error for wrong credentials', async () => {
    mockFetch((url) => {
      if (url.includes('/auth/refresh/'))
        return json({ error: { code: 'x', message: '', fields: {} } }, 401);
      if (url.includes('/auth/login/'))
        return json(
          {
            error: {
              code: 'invalid_credentials',
              message: 'Email or password is incorrect.',
              fields: {},
            },
          },
          401,
        );
      return undefined;
    });
    renderAt('/login');
    fireEvent.change(await screen.findByLabelText('Email'), {
      target: { value: 'dev@alpha.test' },
    });
    fireEvent.change(screen.getByLabelText('Password'), { target: { value: 'nope' } });
    fireEvent.click(screen.getByRole('button', { name: 'Sign in' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('Email or password is incorrect.');
  });
});

describe('signed-in shell', () => {
  function signedIn(extra: Handler = () => undefined) {
    return mockFetch((url, init) => {
      if (url.includes('/auth/refresh/')) return json({ access: 'token-1' });
      if (url.includes('/auth/me/')) return json(ME);
      if (url.includes('/notifications/unread-count/')) return json({ count: 3 });
      return extra(url, init);
    });
  }

  it('shows only the menu items the user is allowed to use', async () => {
    signedIn();
    renderAt('/');
    const nav = await screen.findByRole('navigation', { name: 'Main' });
    expect(within(nav).getByRole('link', { name: 'My profile' })).toBeInTheDocument();
    expect(within(nav).getByRole('link', { name: 'Org chart' })).toBeInTheDocument();
    expect(within(nav).queryByRole('link', { name: 'Employees' })).not.toBeInTheDocument();
    expect(within(nav).queryByRole('link', { name: 'Audit log' })).not.toBeInTheDocument();
    expect(
      await screen.findByRole('link', { name: 'Notifications, 3 unread' }),
    ).toBeInTheDocument();
  });

  it('blocks pages the user lacks permission for', async () => {
    signedIn();
    renderAt('/admin/audit');
    expect(await screen.findByText('You don’t have access to this page.')).toBeInTheDocument();
  });

  it('sends the bearer token and active company on API calls', async () => {
    const fetchFn = signedIn();
    renderAt('/');
    await screen.findByRole('heading', { name: 'Hello, Devi' });
    await waitFor(() => {
      const call = fetchFn.mock.calls.find(([u]) => String(u).includes('/approvals/'));
      expect(call).toBeDefined();
      const headers = (call![1] as RequestInit).headers as Record<string, string>;
      expect(headers.Authorization).toBe('Bearer token-1');
      expect(headers['X-Company-Id']).toBe('c1');
    });
  });
});
