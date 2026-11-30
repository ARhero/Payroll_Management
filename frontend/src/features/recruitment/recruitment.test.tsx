import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen } from '@testing-library/react';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { CareersPage, stageTone } from './RecruitmentPages';

afterEach(() => vi.unstubAllGlobals());

describe('recruitment', () => {
  it('colours pipeline stages', () => {
    expect(stageTone('hired')).toBe('green');
    expect(stageTone('rejected')).toBe('red');
    expect(stageTone('offer')).toBe('blue');
    expect(stageTone('applied')).toBe('gray');
  });

  it('lists open positions on the public careers page', async () => {
    const fetchFn = vi.fn<(url: string) => Promise<Response>>(() =>
      Promise.resolve(
        new Response(
          JSON.stringify({
            company: 'Alpha Pvt Ltd',
            openings: [
              {
                public_id: 'o1',
                title: 'Backend Engineer',
                department: 'Engineering',
                location: 'Bhubaneswar',
                employment_type: 'permanent',
                experience_min: 2,
                experience_max: 5,
                description: 'Build payroll',
                requirements: '',
                closes_on: '2026-12-31',
              },
            ],
          }),
          { status: 200, headers: { 'Content-Type': 'application/json' } },
        ),
      ),
    );
    vi.stubGlobal('fetch', fetchFn);
    render(
      <QueryClientProvider
        client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}
      >
        <MemoryRouter initialEntries={['/careers/abc']}>
          <Routes>
            <Route path="/careers/:companyId" element={<CareersPage />} />
          </Routes>
        </MemoryRouter>
      </QueryClientProvider>,
    );
    expect(await screen.findByText('Careers at Alpha Pvt Ltd')).toBeInTheDocument();
    expect(screen.getByText('Backend Engineer')).toBeInTheDocument();
    expect(screen.getByText(/2–5 years · apply by 31-12-2026/)).toBeInTheDocument();
    expect(String(fetchFn.mock.calls[0]?.[0])).toContain('/public/careers/abc/');
  });
});
