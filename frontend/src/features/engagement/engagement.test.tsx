import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen } from '@testing-library/react';
import type { ReactNode } from 'react';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { AppraisalPage } from '../performance/PerformancePages';
import { slaBadge, type Ticket } from './Helpdesk';
import { MyTrainingPage } from './TrainingTravel';

afterEach(() => vi.unstubAllGlobals());

function json(body: unknown) {
  return Promise.resolve(
    new Response(JSON.stringify(body), {
      status: 200,
      headers: { 'Content-Type': 'application/json' },
    }),
  );
}

function wrap(path: string, route: string, element: ReactNode) {
  return render(
    <QueryClientProvider
      client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}
    >
      <MemoryRouter initialEntries={[path]}>
        <Routes>
          <Route path={route} element={element} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

const ticket = (over: Partial<Ticket>): Ticket =>
  ({
    status: 'open',
    response_breached: false,
    resolution_breached: false,
    first_responded_at: null,
    ...over,
  }) as Ticket;

describe('helpdesk SLA badge', () => {
  it('flags an overdue first response only until someone replies', () => {
    render(<>{slaBadge(ticket({ response_breached: true }))}</>);
    expect(screen.getByText('response overdue')).toBeInTheDocument();
    expect(
      slaBadge(ticket({ response_breached: true, first_responded_at: '2026-11-01T10:00:00Z' })),
    ).toBeNull();
  });

  it('marks a late resolution on resolved tickets', () => {
    render(<>{slaBadge(ticket({ status: 'resolved', resolution_breached: true }))}</>);
    expect(screen.getByText('resolved late')).toBeInTheDocument();
    expect(slaBadge(ticket({ status: 'closed' }))).toBeNull();
  });
});

describe('appraisal goals', () => {
  it('only lets the employee submit goals that add up to 100', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(() =>
        json({
          public_id: 'a1',
          cycle: { public_id: 'c1', name: 'FY 2026-27', status: 'goal_setting' },
          employee: { public_id: 'e1', name: 'Sneha', employee_code: 'E1' },
          manager: { public_id: 'e2', name: 'Pranav', employee_code: 'E2' },
          reviewer: null,
          stage: 'goals',
          self_score: null,
          manager_score: null,
          final_rating: null,
          normalized_rating: null,
          increment_percent: null,
          role: 'employee',
          self_comments: '',
          manager_comments: '',
          reviewer_comments: '',
          rating_scale: { '1': 'Poor', '5': 'Outstanding' },
          goals: [{ id: 1, title: 'Ship', description: '', weightage: '60.00', target: '' }],
        }),
      ),
    );
    wrap('/performance/appraisals/a1', '/performance/appraisals/:id', <AppraisalPage />);
    expect(await screen.findByText('Total 60%')).toBeInTheDocument();
    const submit = screen.getByRole('button', { name: 'Submit to manager' });
    expect(submit).toBeDisabled();
    fireEvent.click(screen.getByRole('button', { name: /Add goal/ }));
    fireEvent.change(screen.getByLabelText('Goal 2 weightage'), { target: { value: '40' } });
    expect(screen.getByText('Total 100%')).toBeInTheDocument();
    expect(submit).toBeEnabled();
  });
});

describe('my training', () => {
  it('shows my sessions and open sessions with seats left', async () => {
    const session = {
      public_id: 's1',
      program: { public_id: 'p1', title: 'Excel for finance', self_enrol: true },
      starts_at: '2026-12-10T04:30:00Z',
      ends_at: '2026-12-10T08:30:00Z',
      location: 'Room 2',
      trainer: '',
      capacity: 15,
      status: 'scheduled',
      seats_taken: 6,
    };
    vi.stubGlobal(
      'fetch',
      vi.fn(() =>
        json({
          mine: [
            {
              id: 1,
              status: 'attended',
              rating: null,
              session: {
                ...session,
                public_id: 's0',
                program: { ...session.program, title: 'POSH awareness' },
              },
            },
          ],
          open: [session],
        }),
      ),
    );
    wrap('/me/training', '/me/training', <MyTrainingPage />);
    expect(await screen.findByText('POSH awareness')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Give feedback' })).toBeInTheDocument();
    expect(screen.getByText(/9 seats left/)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Sign up' })).toBeInTheDocument();
  });
});
