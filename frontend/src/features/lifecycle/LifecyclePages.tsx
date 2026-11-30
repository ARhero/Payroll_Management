import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Plus, Trash2 } from 'lucide-react';
import { useState } from 'react';
import { Link, useParams } from 'react-router-dom';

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
  Select,
  Spinner,
  statusTone,
  Table,
  Td,
  Textarea,
  Th,
} from '@/components/ui';
import { api, type Paginated } from '@/lib/api';
import { cn } from '@/lib/cn';
import { formatDate, formatINR } from '@/lib/format';
import type { Ref } from '@/lib/types';

import { EmployeePicker } from '../employees/EmployeePicker';
import { useMasters } from '../employees/hooks';
import type { EmpRef } from '../payroll/types';
import { todayIso } from '../time/shared';

// ---------------------------------------------------------------------------- onboarding
type Task = {
  public_id: string;
  employee: EmpRef;
  title: string;
  description: string;
  category: string;
  owner: 'hr' | 'it' | 'manager' | 'employee' | 'payroll';
  due_date: string;
  status: 'pending' | 'done' | 'skipped';
  notes: string;
};

const OWNER: Record<Task['owner'], string> = {
  hr: 'HR',
  it: 'IT',
  manager: 'Manager',
  employee: 'Employee',
  payroll: 'Payroll',
};

function TaskRow({
  task,
  canAct,
  onUpdate,
}: {
  task: Task;
  canAct: boolean;
  onUpdate: (status: Task['status']) => void;
}) {
  const overdue = task.status === 'pending' && task.due_date < todayIso();
  return (
    <li className="flex flex-wrap items-center justify-between gap-2 py-2 text-sm">
      <span className={cn(task.status !== 'pending' && 'text-slate-400 line-through')}>
        {task.title}
        <span className="ml-2 text-xs text-slate-500">
          {OWNER[task.owner]} · due {formatDate(task.due_date)}
        </span>
        {overdue && <Badge tone="red">overdue</Badge>}
      </span>
      {canAct &&
        (task.status === 'pending' ? (
          <span className="flex gap-1">
            <Button size="sm" variant="secondary" onClick={() => onUpdate('done')}>
              Done
            </Button>
            <Button size="sm" variant="ghost" onClick={() => onUpdate('skipped')}>
              Skip
            </Button>
          </span>
        ) : (
          <Button size="sm" variant="ghost" onClick={() => onUpdate('pending')}>
            Reopen
          </Button>
        ))}
    </li>
  );
}

export function OnboardingPage() {
  const { can, me } = useAuth();
  const queryClient = useQueryClient();
  const [status, setStatus] = useState('pending');
  const { data, isLoading, error } = useQuery({
    queryKey: ['onboarding-tasks', status],
    queryFn: () =>
      api<Paginated<Task>>('/onboarding/tasks/', { query: { status, page_size: 200 } }),
  });
  const update = useMutation({
    mutationFn: ({ id, s }: { id: string; s: string }) =>
      api(`/onboarding/tasks/${id}/update/`, { method: 'POST', body: { status: s } }),
    onSuccess: () => void queryClient.invalidateQueries({ queryKey: ['onboarding-tasks'] }),
  });
  const admin = can('onboarding.edit', 'company');
  const groups = new Map<string, { employee: EmpRef; tasks: Task[] }>();
  for (const t of data?.results ?? []) {
    const g = groups.get(t.employee.public_id) ?? { employee: t.employee, tasks: [] };
    g.tasks.push(t);
    groups.set(t.employee.public_id, g);
  }
  return (
    <>
      <PageHeader
        title="Onboarding"
        description="Checklists for new joiners. HR sees everyone; managers see their team."
        actions={
          <Select
            aria-label="Show"
            className="h-9 w-40"
            value={status}
            onChange={(e) => setStatus(e.target.value)}
          >
            <option value="pending">Open tasks</option>
            <option value="">All tasks</option>
          </Select>
        }
      />
      <ErrorMessage error={update.error} />
      {isLoading ? (
        <Spinner />
      ) : error ? (
        <ErrorMessage error={error} />
      ) : !groups.size ? (
        <Card>
          <EmptyState title="Nothing to do" />
        </Card>
      ) : (
        <div className="grid gap-4 lg:grid-cols-2">
          {[...groups.values()].map((g) => (
            <Card key={g.employee.public_id}>
              <CardHeader
                title={
                  <Link
                    to={`/admin/employees/${g.employee.public_id}`}
                    className="text-indigo-700 hover:underline"
                  >
                    {g.employee.name} · {g.employee.employee_code}
                  </Link>
                }
              />
              <ul className="divide-y divide-slate-100 px-4">
                {g.tasks.map((t) => (
                  <TaskRow
                    key={t.public_id}
                    task={t}
                    canAct={
                      admin ||
                      (t.owner === 'manager' && t.employee.public_id !== me?.employee?.public_id)
                    }
                    onUpdate={(s) => update.mutate({ id: t.public_id, s })}
                  />
                ))}
              </ul>
            </Card>
          ))}
        </div>
      )}
    </>
  );
}

export function MyOnboardingCard() {
  const queryClient = useQueryClient();
  const { data } = useQuery({
    queryKey: ['my-onboarding'],
    queryFn: () =>
      api<{ progress: { total: number; done: number }; tasks: Task[] }>('/me/onboarding/'),
  });
  const update = useMutation({
    mutationFn: ({ id, s }: { id: string; s: string }) =>
      api(`/me/onboarding/${id}/`, { method: 'POST', body: { status: s } }),
    onSuccess: () => void queryClient.invalidateQueries({ queryKey: ['my-onboarding'] }),
  });
  if (!data?.tasks?.length || !data.progress || data.progress.done === data.progress.total)
    return null;
  return (
    <Card>
      <CardHeader
        title={`Welcome! Onboarding ${data.progress.done} of ${data.progress.total} done`}
      />
      <div className="px-4 pb-2">
        <div className="mb-2 h-2 overflow-hidden rounded bg-slate-100" aria-hidden>
          <div
            className="h-full bg-emerald-500"
            style={{ width: `${(data.progress.done / data.progress.total) * 100}%` }}
          />
        </div>
        <ul className="divide-y divide-slate-100">
          {data.tasks.map((t) => (
            <TaskRow
              key={t.public_id}
              task={t}
              canAct={t.owner === 'employee'}
              onUpdate={(s) => update.mutate({ id: t.public_id, s })}
            />
          ))}
        </ul>
      </div>
    </Card>
  );
}

// ---------------------------------------------------------------------------- transfers
type Transfer = {
  public_id: string;
  employee: EmpRef;
  to_branch: Ref;
  to_department: Ref | null;
  to_designation: Ref | null;
  to_manager: Ref | null;
  effective_from: string;
  reason: string;
  status: string;
};

export function TransfersPage() {
  const { can } = useAuth();
  const queryClient = useQueryClient();
  const masters = useMasters();
  const [open, setOpen] = useState(false);
  const [employee, setEmployee] = useState<Ref | null>(null);
  const [manager, setManager] = useState<Ref | null>(null);
  const { data, isLoading, error } = useQuery({
    queryKey: ['transfers'],
    queryFn: () => api<Paginated<Transfer>>('/transfers/'),
  });
  const create = useMutation({
    mutationFn: (body: Record<string, unknown>) => api('/transfers/', { method: 'POST', body }),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['transfers'] });
      setOpen(false);
      setEmployee(null);
      setManager(null);
    },
  });
  return (
    <>
      <PageHeader
        title="Transfers"
        description="Moves between locations, departments or managers. The current manager and HR approve; the change and transfer letter follow."
        actions={
          can('job_history.create', 'company') && (
            <Button onClick={() => setOpen(true)}>
              <Plus className="size-4" aria-hidden /> New transfer
            </Button>
          )
        }
      />
      <Card>
        {isLoading ? (
          <Spinner />
        ) : error ? (
          <ErrorMessage error={error} />
        ) : !data?.results.length ? (
          <EmptyState title="No transfers" />
        ) : (
          <Table>
            <thead className="bg-slate-50">
              <tr>
                <Th>Employee</Th>
                <Th>To</Th>
                <Th>From date</Th>
                <Th className="hidden md:table-cell">Reason</Th>
                <Th>Status</Th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {data.results.map((t) => (
                <tr key={t.public_id}>
                  <Td>
                    {t.employee.name}
                    <span className="block text-xs text-slate-500">{t.employee.employee_code}</span>
                  </Td>
                  <Td className="whitespace-normal">
                    {t.to_branch.name}
                    {t.to_department && ` · ${t.to_department.name}`}
                    {t.to_designation && ` · ${t.to_designation.name}`}
                    {t.to_manager && ` · reports to ${t.to_manager.name}`}
                  </Td>
                  <Td>{formatDate(t.effective_from)}</Td>
                  <Td className="hidden whitespace-normal md:table-cell">{t.reason}</Td>
                  <Td>
                    <Badge tone={statusTone(t.status)}>{t.status}</Badge>
                  </Td>
                </tr>
              ))}
            </tbody>
          </Table>
        )}
      </Card>
      <Dialog open={open} onClose={() => setOpen(false)} title="New transfer">
        <form
          className="space-y-3"
          onSubmit={(e) => {
            e.preventDefault();
            const f = Object.fromEntries(new FormData(e.currentTarget).entries()) as Record<
              string,
              string
            >;
            create.mutate({
              ...f,
              employee: employee?.public_id,
              to_manager: manager?.public_id ?? '',
            });
          }}
        >
          <ErrorMessage error={create.error} />
          <Field label="Employee">
            {(p) => <EmployeePicker {...p} value={employee} onChange={setEmployee} />}
          </Field>
          <div className="grid gap-3 sm:grid-cols-2">
            <Field label="To location">
              {(p) => (
                <Select {...p} name="to_branch" required>
                  <option value="">Choose…</option>
                  {masters.branches.map((b) => (
                    <option key={b.public_id} value={b.public_id}>
                      {b.name}
                    </option>
                  ))}
                </Select>
              )}
            </Field>
            <Field label="Department (if it changes)">
              {(p) => (
                <Select {...p} name="to_department">
                  <option value="">No change</option>
                  {masters.departments.map((b) => (
                    <option key={b.public_id} value={b.public_id}>
                      {b.name}
                    </option>
                  ))}
                </Select>
              )}
            </Field>
            <Field label="Designation (if it changes)">
              {(p) => (
                <Select {...p} name="to_designation">
                  <option value="">No change</option>
                  {masters.designations.map((b) => (
                    <option key={b.public_id} value={b.public_id}>
                      {b.name}
                    </option>
                  ))}
                </Select>
              )}
            </Field>
            <Field label="Effective from">
              {(p) => <Input {...p} name="effective_from" type="date" required />}
            </Field>
          </div>
          <Field label="New manager (if it changes)">
            {(p) => <EmployeePicker {...p} value={manager} onChange={setManager} />}
          </Field>
          <Field label="Reason">{(p) => <Input {...p} name="reason" required />}</Field>
          <div className="flex justify-end gap-2">
            <Button type="button" variant="secondary" onClick={() => setOpen(false)}>
              Cancel
            </Button>
            <Button type="submit" loading={create.isPending} disabled={!employee}>
              Send for approval
            </Button>
          </div>
        </form>
      </Dialog>
    </>
  );
}

// ---------------------------------------------------------------------------- exits
type SettlementLine = {
  code: string;
  label: string;
  kind: 'earning' | 'deduction';
  amount: string;
  taxable: boolean;
  is_manual: boolean;
  meta: Record<string, string>;
};
type Settlement = {
  public_id: string;
  status: 'draft' | 'approved' | 'paid';
  last_working_day: string;
  inputs: Record<string, unknown>;
  lines: SettlementLine[];
  gross_earnings: string;
  total_deductions: string;
  tds: string;
  net_payable: string;
  warnings: string[];
  paid_on: string | null;
  payment_reference: string;
  letters: Record<string, string>;
};
type Exit = {
  public_id: string;
  employee: EmpRef & { designation: string; department: string };
  exit_type: string;
  resignation_date: string;
  requested_last_day: string;
  approved_last_day: string | null;
  notice_days: number;
  notice_waived: boolean;
  reason: string;
  status: string;
  settlement_status: string | null;
  remarks?: string;
  exit_interview_notes?: string;
  clearances?: {
    id: number;
    title: string;
    owner: string;
    status: string;
    recovery_amount: string;
    remarks: string;
  }[];
  settlement?: Settlement | null;
};

export function ExitsPage() {
  const { can } = useAuth();
  const queryClient = useQueryClient();
  const [status, setStatus] = useState('pending,approved');
  const [open, setOpen] = useState(false);
  const [employee, setEmployee] = useState<Ref | null>(null);
  const { data, isLoading, error } = useQuery({
    queryKey: ['exits', status],
    queryFn: () => api<Paginated<Exit>>('/exits/', { query: { status } }),
  });
  const create = useMutation({
    mutationFn: (body: Record<string, unknown>) => api<Exit>('/exits/', { method: 'POST', body }),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['exits'] });
      setOpen(false);
    },
  });
  return (
    <>
      <PageHeader
        title="Exits"
        description="Resignations and separations, clearance and full & final settlement."
        actions={
          <div className="flex gap-2">
            <Select
              aria-label="Status"
              className="h-9 w-44"
              value={status}
              onChange={(e) => setStatus(e.target.value)}
            >
              <option value="pending,approved">In progress</option>
              <option value="completed">Completed</option>
              <option value="">All</option>
            </Select>
            {can('exit.create', 'company') && (
              <Button onClick={() => setOpen(true)}>
                <Plus className="size-4" aria-hidden /> Record exit
              </Button>
            )}
          </div>
        }
      />
      <Card>
        {isLoading ? (
          <Spinner />
        ) : error ? (
          <ErrorMessage error={error} />
        ) : !data?.results.length ? (
          <EmptyState title="No exits" />
        ) : (
          <Table>
            <thead className="bg-slate-50">
              <tr>
                <Th>Employee</Th>
                <Th>Type</Th>
                <Th>Last day</Th>
                <Th>Status</Th>
                <Th>Settlement</Th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {data.results.map((x) => (
                <tr key={x.public_id} className="hover:bg-slate-50">
                  <Td>
                    <Link
                      to={`/exits/${x.public_id}`}
                      className="font-medium text-indigo-700 hover:underline"
                    >
                      {x.employee.name}
                    </Link>
                    <span className="block text-xs text-slate-500">
                      {x.employee.employee_code} · {x.employee.designation}
                    </span>
                  </Td>
                  <Td className="capitalize">{x.exit_type.replace('_', ' ')}</Td>
                  <Td>{formatDate(x.approved_last_day ?? x.requested_last_day)}</Td>
                  <Td>
                    <Badge tone={statusTone(x.status === 'completed' ? 'completed' : x.status)}>
                      {x.status}
                    </Badge>
                  </Td>
                  <Td>
                    {x.settlement_status ? (
                      <Badge tone={x.settlement_status === 'paid' ? 'green' : 'blue'}>
                        {x.settlement_status}
                      </Badge>
                    ) : (
                      '—'
                    )}
                  </Td>
                </tr>
              ))}
            </tbody>
          </Table>
        )}
      </Card>
      <Dialog open={open} onClose={() => setOpen(false)} title="Record an exit">
        <form
          className="space-y-3"
          onSubmit={(e) => {
            e.preventDefault();
            create.mutate({
              ...Object.fromEntries(new FormData(e.currentTarget).entries()),
              employee: employee?.public_id,
            });
          }}
        >
          <ErrorMessage error={create.error} />
          <Field label="Employee">
            {(p) => <EmployeePicker {...p} value={employee} onChange={setEmployee} />}
          </Field>
          <div className="grid gap-3 sm:grid-cols-3">
            <Field label="Type">
              {(p) => (
                <Select {...p} name="exit_type">
                  <option value="resignation">Resignation</option>
                  <option value="termination">Termination</option>
                  <option value="retirement">Retirement</option>
                  <option value="contract_end">End of contract</option>
                  <option value="absconding">Absconding</option>
                  <option value="death">Death</option>
                </Select>
              )}
            </Field>
            <Field label="Resignation / notice date">
              {(p) => <Input {...p} name="resignation_date" type="date" required />}
            </Field>
            <Field label="Last working day">
              {(p) => <Input {...p} name="requested_last_day" type="date" required />}
            </Field>
          </div>
          <Field label="Reason">{(p) => <Input {...p} name="reason" />}</Field>
          <p className="text-xs text-slate-500">Exits recorded by HR are approved straight away.</p>
          <div className="flex justify-end gap-2">
            <Button type="button" variant="secondary" onClick={() => setOpen(false)}>
              Cancel
            </Button>
            <Button type="submit" loading={create.isPending} disabled={!employee}>
              Save
            </Button>
          </div>
        </form>
      </Dialog>
    </>
  );
}

type Manual = { label: string; kind: 'earning' | 'deduction'; amount: string; taxable: boolean };

export function ExitDetailPage() {
  const { id = '' } = useParams();
  const { can } = useAuth();
  const queryClient = useQueryClient();
  const [manual, setManual] = useState<Manual[] | null>(null);
  const {
    data: x,
    isLoading,
    error,
  } = useQuery({ queryKey: ['exit', id], queryFn: () => api<Exit>(`/exits/${id}/`) });
  const act = useMutation({
    mutationFn: ({ path, body }: { path: string; body?: unknown }) =>
      api<Exit>(`/exits/${id}/${path}/`, { method: 'POST', body }),
    onSuccess: (d) => {
      queryClient.setQueryData(['exit', id], d);
      void queryClient.invalidateQueries({ queryKey: ['exits'] });
      setManual(null);
    },
  });
  const openLetter = async (letterId: string) => {
    const { url } = await api<{ url: string }>(`/letters/${letterId}/download/`);
    window.open(url, '_blank', 'noopener');
  };
  if (isLoading) return <Spinner />;
  if (!x) return <ErrorMessage error={error} />;
  const s = x.settlement;
  const edit = can('exit.edit', 'company');
  const current: Manual[] =
    manual ??
    s?.lines
      .filter((l) => l.is_manual)
      .map((l) => ({ label: l.label, kind: l.kind, amount: l.amount, taxable: l.taxable })) ??
    [];
  return (
    <>
      <PageHeader
        title={`${x.employee.name} · exit`}
        description={`${x.employee.employee_code} · ${x.employee.designation}, ${x.employee.department}`}
        actions={
          <Badge tone={statusTone(x.status === 'completed' ? 'completed' : x.status)}>
            {x.status}
          </Badge>
        }
      />
      <ErrorMessage error={act.error} />
      <div className="grid gap-4 lg:grid-cols-3">
        <Card className="lg:col-span-1">
          <CardHeader title="Details" />
          <dl className="space-y-2 p-4 text-sm">
            <div>
              <dt className="text-xs text-slate-500">Type</dt>
              <dd className="capitalize">{x.exit_type.replace('_', ' ')}</dd>
            </div>
            <div>
              <dt className="text-xs text-slate-500">Resignation date</dt>
              <dd>{formatDate(x.resignation_date)}</dd>
            </div>
            <div>
              <dt className="text-xs text-slate-500">Last working day</dt>
              <dd>{formatDate(x.approved_last_day ?? x.requested_last_day)}</dd>
            </div>
            <div>
              <dt className="text-xs text-slate-500">Notice</dt>
              <dd>
                {x.notice_days} days{x.notice_waived && ' (shortfall waived)'}
              </dd>
            </div>
            <div>
              <dt className="text-xs text-slate-500">Reason</dt>
              <dd>{x.reason || '—'}</dd>
            </div>
          </dl>
          {edit && x.status === 'approved' && s?.status !== 'paid' && (
            <form
              className="space-y-2 border-t border-slate-100 p-4"
              onSubmit={(e) => {
                e.preventDefault();
                const f = new FormData(e.currentTarget);
                act.mutate({
                  path: 'adjust',
                  body: {
                    approved_last_day: f.get('approved_last_day') || undefined,
                    notice_waived: f.get('notice_waived') === 'on',
                    exit_interview_notes: f.get('notes'),
                  },
                });
              }}
            >
              <Field label="Change last working day">
                {(p) => (
                  <Input
                    {...p}
                    name="approved_last_day"
                    type="date"
                    defaultValue={x.approved_last_day ?? ''}
                  />
                )}
              </Field>
              <label className="flex items-center gap-2 text-sm">
                <input
                  type="checkbox"
                  name="notice_waived"
                  defaultChecked={x.notice_waived}
                  className="size-4"
                />{' '}
                Waive notice shortfall
              </label>
              <Field label="Exit interview notes">
                {(p) => <Textarea {...p} name="notes" defaultValue={x.exit_interview_notes} />}
              </Field>
              <Button
                size="sm"
                type="submit"
                variant="secondary"
                loading={act.isPending && act.variables?.path === 'adjust'}
              >
                Save
              </Button>
            </form>
          )}
        </Card>
        <Card className="lg:col-span-2">
          <CardHeader title="Clearance" />
          {!x.clearances?.length ? (
            <p className="p-4 text-sm text-slate-500">Starts when the exit is approved.</p>
          ) : (
            <ul className="divide-y divide-slate-100 px-4 text-sm">
              {x.clearances.map((c) => (
                <li key={c.id} className="flex flex-wrap items-center justify-between gap-2 py-2">
                  <span>
                    {c.title} <span className="text-xs text-slate-500">({c.owner})</span>{' '}
                    <Badge
                      tone={
                        c.status === 'cleared' ? 'green' : c.status === 'pending' ? 'amber' : 'gray'
                      }
                    >
                      {c.status.replace('_', ' ')}
                    </Badge>
                    {Number(c.recovery_amount) > 0 && (
                      <span className="ml-1 text-red-700">
                        recover {formatINR(c.recovery_amount, { whole: true })}
                      </span>
                    )}
                  </span>
                  {edit && x.status === 'approved' && s?.status !== 'paid' && (
                    <form
                      className="flex items-center gap-1"
                      onSubmit={(e) => {
                        e.preventDefault();
                        const f = new FormData(e.currentTarget);
                        act.mutate({
                          path: 'clearance',
                          body: {
                            id: c.id,
                            status: f.get('status'),
                            recovery_amount: f.get('recovery') || '0',
                          },
                        });
                      }}
                    >
                      <Input
                        aria-label={`Recovery for ${c.title}`}
                        name="recovery"
                        type="number"
                        min={0}
                        placeholder="Recover ₹"
                        className="h-8 w-28"
                        defaultValue={Number(c.recovery_amount) || ''}
                      />
                      <Select
                        aria-label={`Status of ${c.title}`}
                        name="status"
                        className="h-8 w-36"
                        defaultValue={c.status}
                      >
                        <option value="pending">Pending</option>
                        <option value="cleared">Cleared</option>
                        <option value="not_applicable">Not applicable</option>
                      </Select>
                      <Button size="sm" type="submit" variant="secondary">
                        Save
                      </Button>
                    </form>
                  )}
                </li>
              ))}
            </ul>
          )}
        </Card>
      </div>
      {x.status !== 'pending' && x.status !== 'rejected' && x.status !== 'withdrawn' && (
        <Card className="mt-4">
          <CardHeader
            title="Full & final settlement"
            actions={
              s && (
                <Badge
                  tone={s.status === 'paid' ? 'green' : s.status === 'approved' ? 'blue' : 'gray'}
                >
                  {s.status}
                </Badge>
              )
            }
          />
          <div className="space-y-4 p-4 text-sm">
            {s?.warnings.map((w) => (
              <p key={w} className="rounded-md bg-amber-50 p-2 text-amber-900">
                {w}
              </p>
            ))}
            {s && (
              <table className="w-full max-w-2xl">
                <tbody>
                  {s.lines.map((l, i) => (
                    <tr key={i} className="border-b border-slate-100">
                      <td className="py-1.5">
                        {l.label}
                        {l.meta.days && (
                          <span className="text-xs text-slate-500">
                            {' '}
                            · {l.meta.per_day && `${formatINR(l.meta.per_day)}/day`}
                          </span>
                        )}
                      </td>
                      <td
                        className={cn(
                          'py-1.5 text-right tabular-nums',
                          l.kind === 'deduction' && 'text-red-700',
                        )}
                      >
                        {l.kind === 'deduction' ? '−' : ''}
                        {formatINR(l.amount)}
                      </td>
                    </tr>
                  ))}
                  <tr className="font-semibold">
                    <td className="py-2">Net payable</td>
                    <td className="py-2 text-right tabular-nums">{formatINR(s.net_payable)}</td>
                  </tr>
                </tbody>
              </table>
            )}
            {edit && s?.status !== 'paid' && s?.status !== 'approved' && (
              <div className="space-y-2">
                <p className="font-medium">Other items</p>
                {current.map((m, i) => (
                  <div key={i} className="flex flex-wrap items-center gap-2">
                    <Input
                      aria-label="Label"
                      className="h-8 w-56"
                      value={m.label}
                      onChange={(e) =>
                        setManual(
                          current.map((y, j) => (j === i ? { ...y, label: e.target.value } : y)),
                        )
                      }
                    />
                    <Select
                      aria-label="Kind"
                      className="h-8 w-32"
                      value={m.kind}
                      onChange={(e) =>
                        setManual(
                          current.map((y, j) =>
                            j === i ? { ...y, kind: e.target.value as Manual['kind'] } : y,
                          ),
                        )
                      }
                    >
                      <option value="earning">Earning</option>
                      <option value="deduction">Deduction</option>
                    </Select>
                    <Input
                      aria-label="Amount"
                      className="h-8 w-28"
                      type="number"
                      min={0}
                      value={m.amount}
                      onChange={(e) =>
                        setManual(
                          current.map((y, j) => (j === i ? { ...y, amount: e.target.value } : y)),
                        )
                      }
                    />
                    <label className="flex items-center gap-1 text-xs">
                      <input
                        type="checkbox"
                        checked={m.taxable}
                        onChange={(e) =>
                          setManual(
                            current.map((y, j) =>
                              j === i ? { ...y, taxable: e.target.checked } : y,
                            ),
                          )
                        }
                      />{' '}
                      taxable
                    </label>
                    <Button
                      size="sm"
                      variant="ghost"
                      aria-label="Remove item"
                      onClick={() => setManual(current.filter((_, j) => j !== i))}
                    >
                      <Trash2 className="size-4" aria-hidden />
                    </Button>
                  </div>
                ))}
                <div className="flex flex-wrap gap-2">
                  <Button
                    size="sm"
                    variant="ghost"
                    onClick={() =>
                      setManual([
                        ...current,
                        { label: '', kind: 'earning', amount: '', taxable: true },
                      ])
                    }
                  >
                    <Plus className="size-4" aria-hidden /> Add item
                  </Button>
                  <Button
                    size="sm"
                    onClick={() =>
                      act.mutate({
                        path: 'compute',
                        body: { manual: current.filter((m) => m.label && Number(m.amount) > 0) },
                      })
                    }
                    loading={act.isPending && act.variables?.path === 'compute'}
                  >
                    {s ? 'Recalculate' : 'Calculate settlement'}
                  </Button>
                  {s && can('exit.approve', 'company') && (
                    <Button
                      size="sm"
                      variant="secondary"
                      onClick={() => act.mutate({ path: 'settlement/approve' })}
                    >
                      Approve
                    </Button>
                  )}
                </div>
              </div>
            )}
            {s?.status === 'approved' && (
              <div className="flex flex-wrap items-end gap-2">
                {can('exit.approve', 'company') && (
                  <Button
                    size="sm"
                    variant="ghost"
                    onClick={() => act.mutate({ path: 'settlement/reopen' })}
                  >
                    Reopen
                  </Button>
                )}
                {edit && (
                  <form
                    className="flex flex-wrap items-end gap-2"
                    onSubmit={(e) => {
                      e.preventDefault();
                      act.mutate({
                        path: 'settlement/pay',
                        body: Object.fromEntries(new FormData(e.currentTarget).entries()),
                      });
                    }}
                  >
                    <Field label="Paid on">
                      {(p) => (
                        <Input
                          {...p}
                          name="paid_on"
                          type="date"
                          required
                          defaultValue={todayIso()}
                        />
                      )}
                    </Field>
                    <Field label="Payment reference">
                      {(p) => <Input {...p} name="payment_reference" required />}
                    </Field>
                    <Button type="submit" loading={act.isPending}>
                      Mark paid & issue letters
                    </Button>
                  </form>
                )}
              </div>
            )}
            {s?.status === 'paid' && (
              <div className="flex flex-wrap items-center gap-2">
                <span>
                  Paid on {formatDate(s.paid_on)} ({s.payment_reference}).
                </span>
                {Object.entries(s.letters).map(([kind, letterId]) => (
                  <Button
                    key={kind}
                    size="sm"
                    variant="secondary"
                    onClick={() => void openLetter(letterId)}
                  >
                    {kind === 'fnf'
                      ? 'F&F statement'
                      : `${kind[0]!.toUpperCase()}${kind.slice(1)} letter`}
                  </Button>
                ))}
              </div>
            )}
          </div>
        </Card>
      )}
    </>
  );
}

export function MyExitPage() {
  const queryClient = useQueryClient();
  const { data, isLoading, error } = useQuery({
    queryKey: ['my-exit'],
    queryFn: () =>
      api<{
        notice_days: number;
        exit: (Exit & { clearances: { title: string; owner: string; status: string }[] }) | null;
      }>('/me/exit/'),
  });
  const resign = useMutation({
    mutationFn: (body: Record<string, unknown>) => api('/me/exit/', { method: 'POST', body }),
    onSuccess: () => void queryClient.invalidateQueries({ queryKey: ['my-exit'] }),
  });
  const withdraw = useMutation({
    mutationFn: () => api('/me/exit/withdraw/', { method: 'POST' }),
    onSuccess: () => void queryClient.invalidateQueries({ queryKey: ['my-exit'] }),
  });
  if (isLoading) return <Spinner />;
  if (!data) return <ErrorMessage error={error} />;
  const x = data.exit;
  const active = x && ['pending', 'approved'].includes(x.status);
  const suggested = new Date(Date.now() + (data.notice_days - 1) * 86_400_000)
    .toISOString()
    .slice(0, 10);
  return (
    <>
      <PageHeader
        title="Resignation"
        description={`Your notice period is ${data.notice_days} days.`}
      />
      <ErrorMessage error={resign.error ?? withdraw.error} />
      {active && x ? (
        <Card className="space-y-3 p-4 text-sm">
          <p>
            Resignation submitted on {formatDate(x.resignation_date)}; last working day{' '}
            {formatDate(x.approved_last_day ?? x.requested_last_day)}.{' '}
            <Badge tone={statusTone(x.status)}>
              {x.status === 'pending' ? 'awaiting approval' : x.status}
            </Badge>
          </p>
          {x.clearances.length > 0 && (
            <ul className="list-inside list-disc text-slate-600">
              {x.clearances.map((c) => (
                <li key={c.title}>
                  {c.title} — {c.status.replace('_', ' ')}
                </li>
              ))}
            </ul>
          )}
          {x.status === 'pending' && (
            <Button
              variant="secondary"
              onClick={() => withdraw.mutate()}
              loading={withdraw.isPending}
            >
              Withdraw resignation
            </Button>
          )}
        </Card>
      ) : (
        <Card>
          <form
            className="space-y-3 p-4"
            onSubmit={(e) => {
              e.preventDefault();
              resign.mutate(Object.fromEntries(new FormData(e.currentTarget).entries()));
            }}
          >
            {x && <p className="text-sm text-slate-600">Your last request was {x.status}.</p>}
            <Field
              label="Last working day you request"
              hint="Ending before your notice period may lead to a recovery from your settlement."
            >
              {(p) => (
                <Input
                  {...p}
                  name="requested_last_day"
                  type="date"
                  defaultValue={suggested}
                  min={todayIso()}
                  required
                />
              )}
            </Field>
            <Field label="Reason">{(p) => <Textarea {...p} name="reason" required />}</Field>
            <p className="text-xs text-slate-500">Your manager and HR approve the resignation.</p>
            <Button type="submit" variant="danger" loading={resign.isPending}>
              Submit resignation
            </Button>
          </form>
        </Card>
      )}
    </>
  );
}
