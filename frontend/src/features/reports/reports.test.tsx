import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { cellText, initialFilters, ReportPage } from './ReportsPages';

afterEach(() => vi.unstubAllGlobals());

const catalogue = {
  can_export: true,
  reports: [
    {
      code: 'salary_register',
      title: 'Salary register',
      category: 'Payroll',
      description: 'One row per employee.',
      columns: [
        { key: 'employee_code', label: 'Code', type: 'text', sensitive: false, default: true },
        { key: 'net', label: 'Net pay', type: 'money', sensitive: false, default: true },
      ],
      filters: [
        { key: 'month', label: 'Month', type: 'month', required: true, choices: [], default: null },
        {
          key: 'runs',
          label: 'Payroll runs',
          type: 'choice',
          required: false,
          choices: [
            { value: 'final', label: 'Locked and paid only' },
            { value: 'all', label: 'Include processed' },
          ],
          default: 'final',
        },
      ],
    },
  ],
};

function json(body: unknown) {
  return Promise.resolve(
    new Response(JSON.stringify(body), {
      status: 200,
      headers: { 'Content-Type': 'application/json' },
    }),
  );
}

describe('report cells', () => {
  it('formats by column type', () => {
    expect(cellText('1234567.5', 'money')).toBe('₹12,34,567.50');
    expect(cellText('2026-08-01', 'date')).toBe('01-08-2026');
    expect(cellText('3.50', 'days')).toBe('3.5');
    expect(cellText('12.50', 'percent')).toBe('12.50%');
    expect(cellText(null, 'money')).toBe('');
  });

  it('fills required month with last month and keeps choice defaults', () => {
    const f = initialFilters(catalogue.reports[0] as never);
    expect(f.month).toMatch(/^\d{4}-\d{2}$/);
    expect(f.runs).toBe('final');
  });
});

describe('ReportPage', () => {
  it('runs the report with filters and shows rows and totals', async () => {
    const calls: { url: string; body?: string }[] = [];
    vi.stubGlobal(
      'fetch',
      vi.fn((url: string, init?: RequestInit) => {
        calls.push({ url: String(url), body: init?.body as string | undefined });
        if (String(url).includes('/run/'))
          return json({
            columns: catalogue.reports[0]!.columns,
            all_columns: [
              ...catalogue.reports[0]!.columns,
              { key: 'c_BASIC', label: 'Basic', type: 'money', sensitive: false },
            ],
            rows: [{ employee_code: 'E1', net: '50000.00' }],
            total_rows: 1,
            truncated: false,
            totals: { net: '50000.00' },
            notes: [],
          });
        if (String(url).includes('/reports/')) return json(catalogue);
        return json([]);
      }),
    );
    render(
      <QueryClientProvider
        client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}
      >
        <MemoryRouter initialEntries={['/reports/salary_register']}>
          <Routes>
            <Route path="/reports/:code" element={<ReportPage />} />
          </Routes>
        </MemoryRouter>
      </QueryClientProvider>,
    );
    expect(await screen.findByRole('heading', { name: 'Salary register' })).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText('Month'), { target: { value: '2026-08' } });
    fireEvent.click(screen.getByRole('button', { name: /Run/ }));
    expect(await screen.findByText('E1')).toBeInTheDocument();
    expect(screen.getAllByText('₹50,000.00')).toHaveLength(2); // row and totals
    const run = calls.find((c) => c.url.includes('/run/'));
    expect(JSON.parse(run!.body!)).toEqual({
      filters: { month: '2026-08', runs: 'final' },
      columns: [],
    });
    // the pay-head column from the run is offered in the column picker
    await waitFor(() => expect(screen.getByLabelText('Basic')).toBeInTheDocument());
  });
});

describe('sign-in redirect', () => {
  it('only allows same-site paths', async () => {
    const { safeRedirect } = await import('../auth/LoginPage');
    expect(safeRedirect('/reports/ctc?x=1')).toBe('/reports/ctc?x=1');
    expect(safeRedirect('//evil.example')).toBe('/');
    expect(safeRedirect('/\\evil.example')).toBe('/');
    expect(safeRedirect('https://evil.example')).toBe('/');
    expect(safeRedirect(undefined)).toBe('/');
  });
});
