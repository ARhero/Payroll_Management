import { useQuery } from '@tanstack/react-query';
import { CheckCircle2, Circle } from 'lucide-react';
import { Link } from 'react-router-dom';

import { useAuth } from '@/app/auth';
import { Card, CardHeader } from '@/components/ui';
import { api } from '@/lib/api';

type ListOrPage = unknown[] | { count: number };
const size = (data: ListOrPage | undefined) =>
  Array.isArray(data) ? data.length : (data?.count ?? 0);

type Step = { label: string; detail: string; to: string; done: boolean };

/**
 * Getting started, for a company administrator: shown until every step is done (D-057).
 * Each step is checked from live data, so the list updates as the company is set up.
 */
export function SetupChecklist({ welcome = false }: { welcome?: boolean }) {
  const { me, can } = useAuth();
  const isAdmin = can('org.edit', 'company');
  const companyId = me?.company?.public_id;
  const status = useQuery({
    queryKey: ['setup-checklist', companyId],
    enabled: isAdmin && Boolean(companyId),
    queryFn: async () => {
      const get = (path: string, query?: Record<string, string | number | boolean>) =>
        api<ListOrPage>(path, { query }).catch(() => undefined);
      const [company, branches, departments, designations, leaveTypes, holidays, payroll, people] =
        await Promise.all([
          api<{ state: string | null; tan: string; pan_masked: string | null }>(
            `/companies/${companyId}/`,
          ),
          get('/branches/', { all: true }),
          get('/departments/', { all: true }),
          get('/designations/', { all: true }),
          get('/leave/types/'),
          get('/attendance/holiday-calendars/'),
          api<{ debit_account_masked: string | null }>('/payroll/settings/').catch(() => null),
          get('/employees/', { page_size: 1 }),
        ]);
      return {
        company: Boolean(company.state && company.pan_masked && company.tan),
        branches: size(branches) > 0,
        structure: size(departments) > 0 && size(designations) > 0,
        leave: size(leaveTypes) > 1, // "Leave without pay" exists from the start
        holidays: size(holidays) > 0,
        payroll: Boolean(payroll?.debit_account_masked),
        people: size(people) > 0,
      };
    },
  });

  if (!isAdmin || !status.data) return null;
  const s = status.data;
  const steps: Step[] = [
    {
      label: 'Add company details',
      detail: 'PAN, TAN, registered address and state, PF and ESI codes.',
      to: '/admin/org?tab=company',
      done: s.company,
    },
    {
      label: 'Add your branches',
      detail: 'Each branch’s state decides professional tax and labour welfare fund.',
      to: '/admin/org?tab=branches',
      done: s.branches,
    },
    {
      label: 'Add departments and designations',
      detail: 'Used on employee records, approvals and reports.',
      to: '/admin/org?tab=departments',
      done: s.structure,
    },
    {
      label: 'Set up leave types and holidays',
      detail: 'Casual, sick, earned leave and this year’s holiday list.',
      to: '/admin/leave',
      done: s.leave && s.holidays,
    },
    {
      label: 'Review payroll settings',
      detail:
        'Pay heads, the Standard salary structure and the bank account salaries are paid from.',
      to: '/admin/payroll',
      done: s.payroll,
    },
    {
      label: 'Add employees',
      detail: 'One at a time, or import a spreadsheet.',
      to: s.people ? '/admin/employees' : '/admin/imports',
      done: s.people,
    },
  ];
  const remaining = steps.filter((step) => !step.done).length;
  if (remaining === 0) return null;

  return (
    <Card className="mb-4">
      <CardHeader
        title={
          welcome
            ? `Welcome! Let’s set up ${me?.company?.name ?? 'your company'}`
            : 'Getting started'
        }
        description={`${steps.length - remaining} of ${steps.length} done. Then run your first payroll from Payroll → Runs.`}
      />
      <ol className="divide-y divide-slate-100">
        {steps.map((step) => (
          <li key={step.label}>
            <Link
              to={step.to}
              className="flex items-start gap-3 px-4 py-3 hover:bg-slate-50 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-indigo-500"
            >
              {step.done ? (
                <CheckCircle2 className="mt-0.5 size-5 shrink-0 text-green-600" aria-label="Done" />
              ) : (
                <Circle className="mt-0.5 size-5 shrink-0 text-slate-400" aria-label="To do" />
              )}
              <span>
                <span
                  className={
                    step.done
                      ? 'block text-sm text-slate-500 line-through'
                      : 'block text-sm font-medium text-slate-900'
                  }
                >
                  {step.label}
                </span>
                <span className="block text-xs text-slate-500">{step.detail}</span>
              </span>
            </Link>
          </li>
        ))}
      </ol>
    </Card>
  );
}
