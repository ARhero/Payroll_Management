import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { AppRoutes } from './App';

function renderApp() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter>
        <AppRoutes />
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

describe('home page', () => {
  afterEach(() => vi.unstubAllGlobals());

  it('shows API health from /api/v1/health/', async () => {
    const fetchMock = vi
      .fn()
      .mockResolvedValue(
        new Response(JSON.stringify({ status: 'ok', database: 'ok' }), { status: 200 }),
      );
    vi.stubGlobal('fetch', fetchMock);

    renderApp();

    expect(screen.getByRole('heading', { name: 'Payrolls' })).toBeInTheDocument();
    expect(await screen.findByText('API ok, database ok')).toBeInTheDocument();
    expect(fetchMock).toHaveBeenCalledWith('/api/v1/health/', expect.anything());
  });

  it('reports an unreachable API', async () => {
    vi.stubGlobal('fetch', vi.fn().mockRejectedValue(new TypeError('network')));
    renderApp();
    expect(await screen.findByText('API unreachable')).toBeInTheDocument();
  });
});
