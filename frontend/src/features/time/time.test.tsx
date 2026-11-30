import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, within } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { formatDays, formatMinutes, formatMonth, formatTime } from '@/lib/format';

import { MonthCalendar, type AttendanceDay } from './MyAttendancePage';
import { MyLeavePage } from './MyLeavePage';
import { shiftMonth, weekdayIndex } from './shared';

const json = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } });

afterEach(() => vi.unstubAllGlobals());

describe('time helpers', () => {
  it('moves across year boundaries', () => {
    expect(shiftMonth('2026-12', 1)).toBe('2027-01');
    expect(shiftMonth('2026-01', -1)).toBe('2025-12');
  });

  it('gives Monday-first weekday indexes', () => {
    expect(weekdayIndex('2026-11-02')).toBe(0); // Monday
    expect(weekdayIndex('2026-11-01')).toBe(6); // Sunday
  });

  it('formats times, minutes, days and months', () => {
    expect(formatTime('2026-11-03T04:00:00Z')).toBe('09:30');
    expect(formatMinutes(425)).toBe('7h 05m');
    expect(formatMinutes(0)).toBe('—');
    expect(formatDays('1.50')).toBe('1.5');
    expect(formatDays('2.00')).toBe('2');
    expect(formatMonth('2026-11')).toBe('November 2026');
  });
});

const day = (
  work_date: string,
  status: string,
  extra: Partial<AttendanceDay> = {},
): AttendanceDay => ({
  work_date,
  status,
  shift: 'GEN',
  first_in: null,
  last_out: null,
  worked_minutes: 0,
  late_minutes: 0,
  early_out_minutes: 0,
  is_late: false,
  ot_minutes: 0,
  paid_days: '1',
  lop_days: '0',
  leave_days: '0',
  leave_type: null,
  holiday_name: '',
  source: 'computed',
  remarks: '',
  is_locked: false,
  ...extra,
});

describe('MonthCalendar', () => {
  it('offsets the first day to its weekday and labels statuses', () => {
    const dates = Array.from({ length: 30 }, (_, i) => `2026-11-${String(i + 1).padStart(2, '0')}`);
    const onSelect = vi.fn();
    render(
      <MonthCalendar
        dates={dates}
        days={[
          day('2026-11-02', 'P'),
          day('2026-11-03', 'A', { paid_days: '0', lop_days: '1' }),
          day('2026-11-04', 'P', { is_late: true }),
        ]}
        holidays={{ '2026-11-09': 'Diwali' }}
        onSelect={onSelect}
      />,
    );
    // November 2026 starts on a Sunday: six blank cells before it in a Monday-first grid
    const first = screen.getByRole('button', { name: /01-11-2026/ });
    expect(first.parentElement?.children[6]).toBe(first);
    expect(screen.getByRole('button', { name: '02-11-2026: Present' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: '03-11-2026: Absent' })).toBeInTheDocument();
    expect(
      within(screen.getByRole('button', { name: '04-11-2026: Present' })).getByText('late'),
    ).toBeInTheDocument();
    expect(screen.getByText('Diwali')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: '03-11-2026: Absent' }));
    expect(onSelect).toHaveBeenCalledWith('2026-11-03');
  });
});

describe('MyLeavePage', () => {
  it('shows balances and the server preview with rule errors', async () => {
    const fetchFn = vi.fn(async (input: RequestInfo | URL, init: RequestInit = {}) => {
      const url = String(input);
      if (url.includes('/me/leave/balances/'))
        return json({
          leave_year: 2026,
          year_start: '2026-01-01',
          year_end: '2026-12-31',
          balances: [
            {
              leave_type: {
                public_id: 'el',
                code: 'EL',
                name: 'Earned leave',
                color: '#22c55e',
                is_paid: true,
                allow_half_day: true,
              },
              balance_tracked: true,
              opening: '2',
              accrued: '12.5',
              adjusted: '0',
              availed: '3',
              encashed: '0',
              lapsed: '0',
              closing: '11.5',
              pending: '1',
              available: '10.5',
              used: '3',
            },
          ],
        });
      if (url.includes('/me/leave/preview/')) {
        expect(JSON.parse(String(init.body))).toMatchObject({
          leave_type: 'el',
          from_date: '2026-12-01',
        });
        return json({
          days: '3',
          available: '10.5',
          balance_tracked: true,
          errors: ['Apply at least 7 day(s) in advance.'],
        });
      }
      return json({ count: 0, next: null, previous: null, results: [] });
    });
    vi.stubGlobal('fetch', fetchFn);
    render(
      <QueryClientProvider
        client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}
      >
        <MemoryRouter>
          <MyLeavePage />
        </MemoryRouter>
      </QueryClientProvider>,
    );
    expect(await screen.findByText('10.5')).toBeInTheDocument();
    expect(screen.getByText(/3 used · 1 pending/)).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText('Leave type'), { target: { value: 'el' } });
    fireEvent.change(screen.getByLabelText('From'), { target: { value: '2026-12-01' } });
    fireEvent.change(screen.getByLabelText('To'), { target: { value: '2026-12-03' } });
    expect(
      await screen.findByText('Apply at least 7 day(s) in advance.', {}, { timeout: 3000 }),
    ).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Submit request' })).toBeDisabled();
  });
});
