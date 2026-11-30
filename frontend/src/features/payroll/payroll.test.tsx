import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { MyPayPage } from './MyPayPage';
import { runTone } from './RunsPage';
import { BreakupTable } from './SetupPage';

const json = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } });

afterEach(() => vi.unstubAllGlobals());

describe('BreakupTable', () => {
  it('shows pay heads, gross, employer contributions, CTC and warnings', () => {
    render(
      <BreakupTable
        breakup={{
          monthly_ctc: '50000.00',
          monthly_gross: '48200.00',
          lines: [
            {
              code: 'BASIC',
              name: 'Basic',
              kind: 'earning',
              monthly: '20000.00',
              annual: '240000.00',
            },
            {
              code: 'LTA',
              name: 'Leave travel',
              kind: 'reimbursement',
              monthly: '1000.00',
              annual: '12000.00',
            },
          ],
          employer: [
            { code: 'PF_ER', name: 'Employer PF', monthly: '1800.00', annual: '21600.00' },
          ],
          warnings: ['Balancing head is negative'],
        }}
      />,
    );
    expect(screen.getByText('Basic')).toBeInTheDocument();
    expect(screen.getByText('(via claims)')).toBeInTheDocument();
    expect(screen.getByText('Employer PF (employer)')).toBeInTheDocument();
    expect(screen.getByText('₹48,200.00')).toBeInTheDocument();
    expect(screen.getByText('₹50,000.00')).toBeInTheDocument();
    expect(screen.getByText('Balancing head is negative')).toBeInTheDocument();
  });
});

describe('run status tones', () => {
  it('maps lifecycle states to badge tones', () => {
    expect(runTone('draft')).toBe('gray');
    expect(runTone('processing')).toBe('amber');
    expect(runTone('paid')).toBe('green');
    expect(runTone('failed')).toBe('red');
  });
});

describe('MyPayPage', () => {
  it('lists payslips with lakh-grouped amounts', async () => {
    const fetchFn = vi.fn<(url: string) => Promise<Response>>(() =>
      Promise.resolve(
        json([
          {
            public_id: 'a',
            month: '2026-10',
            gross_earnings: '125000.00',
            total_deductions: '25000.00',
            net_pay: '100000.00',
            available: true,
          },
          {
            public_id: 'b',
            month: '2026-09',
            gross_earnings: '1000.00',
            total_deductions: '0.00',
            net_pay: '1000.00',
            available: false,
          },
        ]),
      ),
    );
    vi.stubGlobal('fetch', fetchFn);
    render(
      <QueryClientProvider
        client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}
      >
        <MemoryRouter>
          <MyPayPage />
        </MemoryRouter>
      </QueryClientProvider>,
    );
    expect(await screen.findByText('October 2026')).toBeInTheDocument();
    expect(screen.getByText('₹1,00,000.00')).toBeInTheDocument();
    expect(
      screen.getByRole('button', { name: 'Download payslip for October 2026' }),
    ).toBeInTheDocument();
    expect(screen.getByText('Being generated')).toBeInTheDocument();
    expect(String(fetchFn.mock.calls[0]?.[0])).toContain('/me/payslips/');
  });
});
