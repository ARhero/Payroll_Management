import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Plus, Trash2 } from 'lucide-react';
import { useState } from 'react';

import { useAuth } from '@/app/auth';
import {
  Badge,
  Button,
  Card,
  CardHeader,
  Dialog,
  EmptyState,
  ErrorMessage,
  Field,
  Input,
  PageHeader,
  Pagination,
  Select,
  Spinner,
  statusTone,
  Table,
  Tabs,
  Td,
  Th,
} from '@/components/ui';
import { api, type Paginated } from '@/lib/api';
import { formatDate, formatINR, formatMonth } from '@/lib/format';
import type { Ref } from '@/lib/types';

import { EmployeePicker } from '../employees/EmployeePicker';
import { currentMonth, MonthPicker } from '../time/shared';
import { useComponents } from './SetupPage';
import type { Claim, EmpRef, Loan } from './types';

type Tab = 'adjustments' | 'overtime' | 'claims' | 'loans';

export function InputsPage() {
  const { can } = useAuth();
  const tabs: { value: Tab; label: string }[] = [];
  if (can('payroll.view', 'company'))
    tabs.push(
      { value: 'adjustments', label: 'One-time pay & deductions' },
      { value: 'overtime', label: 'Overtime' },
    );
  if (can('reimbursement.view', 'team'))
    tabs.push({ value: 'claims', label: 'Reimbursement claims' });
  if (can('loan.view', 'team')) tabs.push({ value: 'loans', label: 'Loans & advances' });
  const [tab, setTab] = useState<Tab>(tabs[0]?.value ?? 'claims');
  return (
    <>
      <PageHeader
        title="Payroll inputs"
        description="Everything that changes this month’s pay besides attendance and salary."
      />
      <Tabs<Tab> value={tab} onChange={setTab} tabs={tabs} />
      {tab === 'adjustments' && <AdjustmentsTab />}
      {tab === 'overtime' && <OvertimeTab />}
      {tab === 'claims' && <ClaimsTab />}
      {tab === 'loans' && <LoansTab />}
    </>
  );
}

function EmployeeCell({ e }: { e: EmpRef }) {
  return (
    <>
      <span className="font-medium">{e.name}</span>
      <span className="block text-xs text-slate-500">{e.employee_code}</span>
    </>
  );
}

// ---------------------------------------------------------------------------- adjustments
type Adjustment = {
  public_id: string;
  employee: EmpRef;
  period_start: string;
  component: string;
  component_name: string;
  kind: string;
  amount: string;
  remarks: string;
  consumed: boolean;
};

function AdjustmentsTab() {
  const { can } = useAuth();
  const queryClient = useQueryClient();
  const [month, setMonth] = useState(currentMonth());
  const [page, setPage] = useState(1);
  const [open, setOpen] = useState(false);
  const [employee, setEmployee] = useState<Ref | null>(null);
  const components = useComponents();
  const { data, isLoading } = useQuery({
    queryKey: ['payroll-adjustments', month, page],
    queryFn: () => api<Paginated<Adjustment>>('/payroll/adjustments/', { query: { month, page } }),
  });
  const invalidate = () =>
    void queryClient.invalidateQueries({ queryKey: ['payroll-adjustments'] });
  const add = useMutation({
    mutationFn: (body: Record<string, unknown>) =>
      api('/payroll/adjustments/', { method: 'POST', body }),
    onSuccess: () => {
      invalidate();
      setOpen(false);
      setEmployee(null);
    },
  });
  const remove = useMutation({
    mutationFn: (id: string) => api(`/payroll/adjustments/${id}/`, { method: 'DELETE' }),
    onSuccess: invalidate,
  });
  const heads = (components.data ?? []).filter(
    (c) => !c.is_system && c.is_active && (c.kind === 'earning' || c.kind === 'deduction'),
  );
  const editable = can('payroll.edit', 'company');
  return (
    <Card>
      <CardHeader
        title={
          <MonthPicker
            value={month}
            onChange={(m) => {
              setMonth(m);
              setPage(1);
            }}
          />
        }
        actions={
          editable && (
            <Button size="sm" onClick={() => setOpen(true)}>
              <Plus className="size-4" aria-hidden /> Add
            </Button>
          )
        }
      />
      <ErrorMessage error={remove.error} />
      {isLoading ? (
        <Spinner />
      ) : !data?.results.length ? (
        <EmptyState title={`Nothing for ${formatMonth(month)}`}>
          Incentives, bonuses, recoveries and other one-time items show here.
        </EmptyState>
      ) : (
        <>
          <Table>
            <thead className="bg-slate-50">
              <tr>
                <Th>Employee</Th>
                <Th>Pay head</Th>
                <Th className="text-right">Amount</Th>
                <Th className="hidden md:table-cell">Remarks</Th>
                <Th>Status</Th>
                <Th />
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {data.results.map((a) => (
                <tr key={a.public_id}>
                  <Td>
                    <EmployeeCell e={a.employee} />
                  </Td>
                  <Td>
                    {a.component_name}{' '}
                    <Badge tone={a.kind === 'deduction' ? 'red' : 'green'}>{a.kind}</Badge>
                  </Td>
                  <Td className="text-right tabular-nums">{formatINR(a.amount)}</Td>
                  <Td className="hidden whitespace-normal md:table-cell">{a.remarks}</Td>
                  <Td>
                    {a.consumed ? (
                      <Badge tone="green">paid</Badge>
                    ) : (
                      <Badge tone="amber">pending</Badge>
                    )}
                  </Td>
                  <Td className="text-right">
                    {editable && !a.consumed && (
                      <Button
                        size="sm"
                        variant="ghost"
                        aria-label={`Remove ${a.component_name} for ${a.employee.name}`}
                        onClick={() => remove.mutate(a.public_id)}
                      >
                        <Trash2 className="size-4" aria-hidden />
                      </Button>
                    )}
                  </Td>
                </tr>
              ))}
            </tbody>
          </Table>
          <Pagination page={page} pageSize={50} count={data.count} onPage={setPage} />
        </>
      )}
      <Dialog
        open={open}
        onClose={() => setOpen(false)}
        title={`One-time item · ${formatMonth(month)}`}
      >
        <form
          className="space-y-3"
          onSubmit={(e) => {
            e.preventDefault();
            const f = new FormData(e.currentTarget);
            add.mutate({
              employee: employee?.public_id,
              month,
              component: f.get('component'),
              amount: f.get('amount'),
              remarks: f.get('remarks'),
            });
          }}
        >
          <ErrorMessage error={add.error} />
          <Field label="Employee">
            {(p) => <EmployeePicker {...p} value={employee} onChange={setEmployee} />}
          </Field>
          <Field label="Pay head">
            {(p) => (
              <Select {...p} name="component" required>
                {heads.map((c) => (
                  <option key={c.code} value={c.code}>
                    {c.name} ({c.kind})
                  </option>
                ))}
              </Select>
            )}
          </Field>
          <Field label="Amount (₹)">
            {(p) => <Input {...p} name="amount" type="number" min="0.01" step="0.01" required />}
          </Field>
          <Field label="Remarks">{(p) => <Input {...p} name="remarks" required />}</Field>
          <div className="flex justify-end gap-2">
            <Button type="button" variant="secondary" onClick={() => setOpen(false)}>
              Cancel
            </Button>
            <Button type="submit" loading={add.isPending} disabled={!employee}>
              Add
            </Button>
          </div>
        </form>
      </Dialog>
    </Card>
  );
}

// ---------------------------------------------------------------------------- overtime
type Overtime = {
  public_id: string;
  employee: EmpRef;
  period_start: string;
  hours: string;
  remarks: string;
  status: string;
  paid: boolean;
};

function OvertimeTab() {
  const { can } = useAuth();
  const queryClient = useQueryClient();
  const [month, setMonth] = useState(currentMonth());
  const [page, setPage] = useState(1);
  const [open, setOpen] = useState(false);
  const [employee, setEmployee] = useState<Ref | null>(null);
  const { data, isLoading } = useQuery({
    queryKey: ['payroll-overtime', month, page],
    queryFn: () => api<Paginated<Overtime>>('/payroll/overtime/', { query: { month, page } }),
  });
  const invalidate = () => void queryClient.invalidateQueries({ queryKey: ['payroll-overtime'] });
  const add = useMutation({
    mutationFn: (body: Record<string, unknown>) =>
      api('/payroll/overtime/', { method: 'POST', body }),
    onSuccess: () => {
      invalidate();
      setOpen(false);
      setEmployee(null);
    },
  });
  const cancel = useMutation({
    mutationFn: (id: string) => api(`/payroll/overtime/${id}/cancel/`, { method: 'POST' }),
    onSuccess: invalidate,
  });
  const editable = can('payroll.edit', 'company');
  return (
    <Card>
      <CardHeader
        title={
          <MonthPicker
            value={month}
            onChange={(m) => {
              setMonth(m);
              setPage(1);
            }}
          />
        }
        actions={
          editable && (
            <Button size="sm" onClick={() => setOpen(true)}>
              <Plus className="size-4" aria-hidden /> Add hours
            </Button>
          )
        }
      />
      <p className="px-4 pt-3 text-xs text-slate-500">
        Manual entries add to overtime recorded in attendance (when enabled in payroll settings).
        Pay = overtime wage ÷ divisor days ÷ hours per day × multiplier × hours.
      </p>
      <ErrorMessage error={cancel.error} />
      {isLoading ? (
        <Spinner />
      ) : !data?.results.length ? (
        <EmptyState title={`No manual overtime for ${formatMonth(month)}`} />
      ) : (
        <>
          <Table>
            <thead className="bg-slate-50">
              <tr>
                <Th>Employee</Th>
                <Th className="text-right">Hours</Th>
                <Th className="hidden md:table-cell">Remarks</Th>
                <Th>Status</Th>
                <Th />
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {data.results.map((o) => (
                <tr key={o.public_id}>
                  <Td>
                    <EmployeeCell e={o.employee} />
                  </Td>
                  <Td className="text-right tabular-nums">{o.hours}</Td>
                  <Td className="hidden whitespace-normal md:table-cell">{o.remarks}</Td>
                  <Td>
                    {o.paid ? (
                      <Badge tone="green">paid</Badge>
                    ) : (
                      <Badge tone={statusTone(o.status)}>{o.status}</Badge>
                    )}
                  </Td>
                  <Td className="text-right">
                    {editable && !o.paid && o.status !== 'cancelled' && (
                      <Button size="sm" variant="ghost" onClick={() => cancel.mutate(o.public_id)}>
                        Cancel
                      </Button>
                    )}
                  </Td>
                </tr>
              ))}
            </tbody>
          </Table>
          <Pagination page={page} pageSize={50} count={data.count} onPage={setPage} />
        </>
      )}
      <Dialog open={open} onClose={() => setOpen(false)} title={`Overtime · ${formatMonth(month)}`}>
        <form
          className="space-y-3"
          onSubmit={(e) => {
            e.preventDefault();
            const f = new FormData(e.currentTarget);
            add.mutate({
              employee: employee?.public_id,
              month,
              hours: f.get('hours'),
              remarks: f.get('remarks'),
            });
          }}
        >
          <ErrorMessage error={add.error} />
          <Field label="Employee">
            {(p) => <EmployeePicker {...p} value={employee} onChange={setEmployee} />}
          </Field>
          <Field label="Hours">
            {(p) => <Input {...p} name="hours" type="number" min="0.25" step="0.25" required />}
          </Field>
          <Field label="Remarks">{(p) => <Input {...p} name="remarks" required />}</Field>
          <div className="flex justify-end gap-2">
            <Button type="button" variant="secondary" onClick={() => setOpen(false)}>
              Cancel
            </Button>
            <Button type="submit" loading={add.isPending} disabled={!employee}>
              Add
            </Button>
          </div>
        </form>
      </Dialog>
    </Card>
  );
}

// ---------------------------------------------------------------------------- claims
async function openFile(path: string) {
  const { url } = await api<{ url: string }>(path);
  window.open(url, '_blank', 'noopener');
}

function ClaimsTab() {
  const [status, setStatus] = useState('');
  const [page, setPage] = useState(1);
  const { data, isLoading, error } = useQuery({
    queryKey: ['payroll-claims', status, page],
    queryFn: () => api<Paginated<Claim>>('/payroll/reimbursements/', { query: { status, page } }),
  });
  return (
    <Card>
      <CardHeader
        title="Claims"
        actions={
          <Select
            aria-label="Status"
            className="h-8 w-44"
            value={status}
            onChange={(e) => {
              setStatus(e.target.value);
              setPage(1);
            }}
          >
            <option value="">All</option>
            <option value="pending">Pending approval</option>
            <option value="approved">Approved (to be paid)</option>
            <option value="paid">Paid</option>
            <option value="rejected,cancelled">Rejected / cancelled</option>
          </Select>
        }
      />
      <p className="px-4 pt-3 text-xs text-slate-500">
        Approve or reject claims in Approvals. Approved claims are paid in the next payroll run.
      </p>
      {isLoading ? (
        <Spinner />
      ) : error ? (
        <ErrorMessage error={error} />
      ) : !data?.results.length ? (
        <EmptyState title="No claims" />
      ) : (
        <>
          <Table>
            <thead className="bg-slate-50">
              <tr>
                <Th>Employee</Th>
                <Th>Category</Th>
                <Th>Bill date</Th>
                <Th className="text-right">Claimed</Th>
                <Th className="text-right">Approved</Th>
                <Th>Status</Th>
                <Th />
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {data.results.map((c) => (
                <tr key={c.public_id}>
                  <Td>
                    <EmployeeCell e={c.employee} />
                  </Td>
                  <Td>{c.category}</Td>
                  <Td>{formatDate(c.bill_date)}</Td>
                  <Td className="text-right tabular-nums">{formatINR(c.amount)}</Td>
                  <Td className="text-right tabular-nums">
                    {c.approved_amount ? formatINR(c.approved_amount) : '—'}
                  </Td>
                  <Td>
                    <Badge tone={c.status === 'paid' ? 'green' : statusTone(c.status)}>
                      {c.status}
                    </Badge>
                  </Td>
                  <Td className="text-right">
                    {c.has_bill && (
                      <Button
                        size="sm"
                        variant="ghost"
                        onClick={() =>
                          void openFile(`/payroll/reimbursements/${c.public_id}/bill/`)
                        }
                      >
                        Bill
                      </Button>
                    )}
                  </Td>
                </tr>
              ))}
            </tbody>
          </Table>
          <Pagination page={page} pageSize={50} count={data.count} onPage={setPage} />
        </>
      )}
    </Card>
  );
}

// ---------------------------------------------------------------------------- loans
export function LoanSchedule({ loan, onSkip }: { loan: Loan; onSkip?: (emi: number) => void }) {
  return (
    <Table>
      <thead className="bg-slate-50">
        <tr>
          <Th>Month</Th>
          <Th className="text-right">Opening</Th>
          <Th className="text-right">Principal</Th>
          <Th className="text-right">Interest</Th>
          <Th className="text-right">EMI</Th>
          <Th className="text-right">Closing</Th>
          <Th>Status</Th>
          {onSkip && <Th />}
        </tr>
      </thead>
      <tbody className="divide-y divide-slate-100">
        {loan.schedule.map((e) => (
          <tr key={e.id}>
            <Td>{formatMonth(e.due_month.slice(0, 7))}</Td>
            <Td className="text-right tabular-nums">{formatINR(e.opening_principal)}</Td>
            <Td className="text-right tabular-nums">{formatINR(e.principal_part)}</Td>
            <Td className="text-right tabular-nums">{formatINR(e.interest_part)}</Td>
            <Td className="text-right font-medium tabular-nums">{formatINR(e.amount)}</Td>
            <Td className="text-right tabular-nums">{formatINR(e.closing_principal)}</Td>
            <Td>
              <Badge
                tone={e.status === 'deducted' ? 'green' : e.status === 'skipped' ? 'amber' : 'gray'}
              >
                {e.status}
              </Badge>
            </Td>
            {onSkip && (
              <Td className="text-right">
                {e.status === 'due' && (
                  <Button size="sm" variant="ghost" onClick={() => onSkip(e.id)}>
                    Skip
                  </Button>
                )}
              </Td>
            )}
          </tr>
        ))}
      </tbody>
    </Table>
  );
}

function LoanDialog({ id, onClose }: { id: string | null; onClose: () => void }) {
  const { can } = useAuth();
  const queryClient = useQueryClient();
  const [mode, setMode] = useState<'view' | 'disburse' | 'prepay'>('view');
  const { data: loan, isLoading } = useQuery({
    queryKey: ['loan', id],
    queryFn: () => api<Loan>(`/payroll/loans/${id}/`),
    enabled: id !== null,
  });
  const act = useMutation({
    mutationFn: ({ path, body }: { path: string; body?: Record<string, unknown> }) =>
      api<Loan>(`/payroll/loans/${id}/${path}/`, { method: 'POST', body }),
    onSuccess: (d) => {
      queryClient.setQueryData(['loan', id], d);
      void queryClient.invalidateQueries({ queryKey: ['payroll-loans'] });
      setMode('view');
    },
  });
  const editable = can('loan.edit', 'company');
  return (
    <Dialog
      open={id !== null}
      onClose={() => {
        setMode('view');
        onClose();
      }}
      title={
        loan
          ? `${loan.loan_type === 'loan' ? 'Loan' : 'Salary advance'} · ${loan.employee.name}`
          : 'Loan'
      }
      wide
    >
      {isLoading || !loan ? (
        <Spinner />
      ) : (
        <div className="space-y-4">
          <ErrorMessage error={act.error} />
          <dl className="grid gap-3 text-sm sm:grid-cols-4">
            <div>
              <dt className="text-slate-500">Principal</dt>
              <dd className="font-medium">{formatINR(loan.principal)}</dd>
            </div>
            <div>
              <dt className="text-slate-500">Interest</dt>
              <dd>{loan.interest_rate}% p.a.</dd>
            </div>
            <div>
              <dt className="text-slate-500">EMI × tenure</dt>
              <dd>
                {formatINR(loan.emi_amount)} × {loan.tenure_months}
              </dd>
            </div>
            <div>
              <dt className="text-slate-500">Outstanding</dt>
              <dd className="font-medium">{formatINR(loan.outstanding_principal)}</dd>
            </div>
          </dl>
          <p className="text-sm text-slate-600">
            {loan.purpose} · <Badge tone={statusTone(loan.status)}>{loan.status}</Badge>
            {loan.disbursed_on && ` · disbursed ${formatDate(loan.disbursed_on)}`}
          </p>
          {mode === 'disburse' && (
            <form
              className="grid gap-3 rounded-md border border-slate-200 p-3 sm:grid-cols-4"
              onSubmit={(e) => {
                e.preventDefault();
                const f = new FormData(e.currentTarget);
                act.mutate({
                  path: 'disburse',
                  body: {
                    disbursed_on: f.get('disbursed_on'),
                    first_emi_month: f.get('first_emi_month'),
                    interest_rate: f.get('interest_rate') || '0',
                  },
                });
              }}
            >
              <Field label="Disbursed on">
                {(p) => <Input {...p} name="disbursed_on" type="date" required />}
              </Field>
              <Field label="First EMI month">
                {(p) => (
                  <Input
                    {...p}
                    name="first_emi_month"
                    type="month"
                    required
                    defaultValue={currentMonth()}
                  />
                )}
              </Field>
              <Field label="Interest % p.a.">
                {(p) => (
                  <Input
                    {...p}
                    name="interest_rate"
                    type="number"
                    step="0.01"
                    min={0}
                    defaultValue={loan.interest_rate}
                  />
                )}
              </Field>
              <div className="flex items-end">
                <Button type="submit" loading={act.isPending}>
                  Disburse
                </Button>
              </div>
            </form>
          )}
          {mode === 'prepay' && (
            <form
              className="grid gap-3 rounded-md border border-slate-200 p-3 sm:grid-cols-3"
              onSubmit={(e) => {
                e.preventDefault();
                const f = new FormData(e.currentTarget);
                act.mutate({
                  path: 'prepay',
                  body: { amount: f.get('amount'), paid_on: f.get('paid_on') },
                });
              }}
            >
              <Field label="Amount (₹)">
                {(p) => <Input {...p} name="amount" type="number" min="1" step="0.01" required />}
              </Field>
              <Field label="Paid on">
                {(p) => <Input {...p} name="paid_on" type="date" required />}
              </Field>
              <div className="flex items-end">
                <Button type="submit" loading={act.isPending}>
                  Record prepayment
                </Button>
              </div>
            </form>
          )}
          {editable && mode === 'view' && (
            <div className="flex flex-wrap gap-2">
              {loan.status === 'approved' && (
                <Button size="sm" onClick={() => setMode('disburse')}>
                  Disburse
                </Button>
              )}
              {loan.status === 'disbursed' && (
                <>
                  <Button size="sm" variant="secondary" onClick={() => setMode('prepay')}>
                    Part prepayment
                  </Button>
                  <Button
                    size="sm"
                    variant="secondary"
                    onClick={() => act.mutate({ path: 'foreclose' })}
                  >
                    Recover the balance in the next run
                  </Button>
                </>
              )}
            </div>
          )}
          {loan.schedule.length > 0 && (
            <LoanSchedule
              loan={loan}
              onSkip={
                editable && loan.status === 'disbursed'
                  ? (emi) => act.mutate({ path: 'skip', body: { emi } })
                  : undefined
              }
            />
          )}
        </div>
      )}
    </Dialog>
  );
}

function LoansTab() {
  const [status, setStatus] = useState('');
  const [page, setPage] = useState(1);
  const [selected, setSelected] = useState<string | null>(null);
  const { data, isLoading, error } = useQuery({
    queryKey: ['payroll-loans', status, page],
    queryFn: () => api<Paginated<Loan>>('/payroll/loans/', { query: { status, page } }),
  });
  return (
    <Card>
      <CardHeader
        title="Loans & advances"
        actions={
          <Select
            aria-label="Status"
            className="h-8 w-44"
            value={status}
            onChange={(e) => {
              setStatus(e.target.value);
              setPage(1);
            }}
          >
            <option value="">All</option>
            <option value="pending">Pending approval</option>
            <option value="approved">Approved (to disburse)</option>
            <option value="disbursed">Active (recovering)</option>
            <option value="closed">Closed</option>
          </Select>
        }
      />
      {isLoading ? (
        <Spinner />
      ) : error ? (
        <ErrorMessage error={error} />
      ) : !data?.results.length ? (
        <EmptyState title="No loans" />
      ) : (
        <>
          <Table>
            <thead className="bg-slate-50">
              <tr>
                <Th>Employee</Th>
                <Th>Type</Th>
                <Th className="text-right">Principal</Th>
                <Th className="text-right">EMI</Th>
                <Th className="text-right">Outstanding</Th>
                <Th>Status</Th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {data.results.map((l) => (
                <tr
                  key={l.public_id}
                  className="cursor-pointer hover:bg-slate-50"
                  onClick={() => setSelected(l.public_id)}
                >
                  <Td>
                    <button
                      type="button"
                      className="text-left font-medium text-indigo-700 hover:underline"
                    >
                      {l.employee.name}
                    </button>
                    <span className="block text-xs text-slate-500">{l.employee.employee_code}</span>
                  </Td>
                  <Td>{l.loan_type === 'loan' ? 'Loan' : 'Salary advance'}</Td>
                  <Td className="text-right tabular-nums">{formatINR(l.principal)}</Td>
                  <Td className="text-right tabular-nums">{formatINR(l.emi_amount)}</Td>
                  <Td className="text-right tabular-nums">{formatINR(l.outstanding_principal)}</Td>
                  <Td>
                    <Badge tone={l.status === 'closed' ? 'gray' : statusTone(l.status)}>
                      {l.status}
                    </Badge>
                  </Td>
                </tr>
              ))}
            </tbody>
          </Table>
          <Pagination page={page} pageSize={50} count={data.count} onPage={setPage} />
        </>
      )}
      <LoanDialog id={selected} onClose={() => setSelected(null)} />
    </Card>
  );
}
