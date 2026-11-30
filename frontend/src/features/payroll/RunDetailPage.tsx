import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Check, Download, FileSpreadsheet, Lock, Play, Undo2 } from 'lucide-react';
import { useState } from 'react';
import { useParams } from 'react-router-dom';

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
  Td,
  Th,
} from '@/components/ui';
import { api, apiFetch, downloadFile, type Paginated } from '@/lib/api';
import { cn } from '@/lib/cn';
import { formatDate, formatDateTime, formatDays, formatINR, formatMonth } from '@/lib/format';

import { useDebounced } from '../employees/hooks';
import { runTone } from './RunsPage';
import { RUN_STEPS, type Run, type RunEmployee, type RunLine } from './types';

function Stepper({ status }: { status: Run['status'] }) {
  const index = RUN_STEPS.indexOf(
    status === 'processing' || status === 'failed' ? 'draft' : status,
  );
  return (
    <ol className="flex flex-wrap items-center gap-2 text-sm" aria-label="Run progress">
      {RUN_STEPS.map((step, i) => (
        <li key={step} className="flex items-center gap-2">
          <span
            className={cn(
              'flex size-6 items-center justify-center rounded-full text-xs font-semibold',
              i < index || (i === index && step === 'paid')
                ? 'bg-emerald-600 text-white'
                : i === index
                  ? 'bg-indigo-600 text-white'
                  : 'bg-slate-200 text-slate-600',
            )}
            aria-current={i === index ? 'step' : undefined}
          >
            {i < index ? <Check className="size-3.5" aria-hidden /> : i + 1}
          </span>
          <span
            className={cn(
              'capitalize',
              i === index ? 'font-semibold text-slate-900' : 'text-slate-500',
            )}
          >
            {step}
          </span>
          {i < RUN_STEPS.length - 1 && <span className="h-px w-6 bg-slate-300" aria-hidden />}
        </li>
      ))}
    </ol>
  );
}

function Total({ label, value, strong }: { label: string; value: string; strong?: boolean }) {
  return (
    <Card className="p-4">
      <p className="text-sm text-slate-600">{label}</p>
      <p
        className={cn(
          'mt-1 text-xl tabular-nums',
          strong ? 'font-bold text-slate-900' : 'font-semibold text-slate-800',
        )}
      >
        {formatINR(value, { whole: true })}
      </p>
    </Card>
  );
}

function variance(row: RunEmployee) {
  if (row.previous_net === null) return null;
  const prev = Number(row.previous_net);
  const diff = Number(row.net_pay) - prev;
  if (!prev) return null;
  return { diff, pct: (diff / prev) * 100 };
}

function EmployeeDialog({
  run,
  row,
  onClose,
}: {
  run: Run;
  row: RunEmployee | null;
  onClose: () => void;
}) {
  const { data, isLoading } = useQuery({
    queryKey: ['payroll-run-employee', run.public_id, row?.employee.public_id],
    queryFn: () =>
      api<
        RunEmployee & {
          lines: RunLine[];
          rule_versions: Record<string, { version: number }>;
          tax: {
            regime: string;
            total_tax: string;
            tds_till_date: string;
            months_remaining: number;
            monthly_tds: string;
          } | null;
        }
      >(`/payroll/runs/${run.public_id}/employee/`, {
        query: { employee: row?.employee.public_id },
      }),
    enabled: row !== null,
  });
  const openPayslip = async () => {
    const res = await apiFetch(`/payroll/runs/${run.public_id}/payslip/`, {
      query: { employee: row?.employee.public_id },
    });
    if ((res.headers.get('Content-Type') ?? '').includes('json')) {
      const { url } = (await res.json()) as { url: string };
      window.open(url, '_blank', 'noopener');
    } else {
      const blob = await res.blob();
      window.open(URL.createObjectURL(blob), '_blank', 'noopener');
    }
  };
  const section = (title: string, kinds: RunLine['kind'][]) => {
    const lines = data?.lines.filter((l) => kinds.includes(l.kind)) ?? [];
    if (!lines.length) return null;
    return (
      <div>
        <h3 className="mb-1 text-xs font-semibold uppercase tracking-wide text-slate-500">
          {title}
        </h3>
        <table className="w-full text-sm">
          <tbody>
            {lines.map((l, i) => (
              <tr key={i} className="border-b border-slate-100">
                <td className="py-1.5">
                  {l.name}
                  {l.rule && (
                    <span
                      className="ml-2 rounded bg-slate-100 px-1 font-mono text-[10px] text-slate-600"
                      title="Statutory rule used"
                    >
                      {l.rule.table.toUpperCase()} v{l.rule.version}
                    </span>
                  )}
                  {l.basis && (
                    <span className="ml-2 text-xs text-slate-500">
                      {l.rule ? 'on' : 'rate'} {formatINR(l.basis, { whole: true })}
                    </span>
                  )}
                </td>
                <td className="py-1.5 text-right tabular-nums">{formatINR(l.amount)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    );
  };
  return (
    <Dialog
      open={row !== null}
      onClose={onClose}
      title={row ? `${row.employee.name} · ${row.employee.employee_code}` : ''}
      wide
    >
      {isLoading || !data ? (
        <Spinner />
      ) : (
        <div className="space-y-4">
          <p className="text-sm text-slate-600">
            Paid days {formatDays(data.paid_days)} of {data.days_in_period}
            {Number(data.lop_days) > 0 && ` · LOP ${formatDays(data.lop_days)}`}
            {data.is_on_hold && <Badge tone="amber">on hold</Badge>}
          </p>
          {data.messages.length > 0 && (
            <ul className="rounded-md bg-amber-50 p-3 text-sm text-amber-900">
              {data.messages.map((m) => (
                <li key={m}>{m}</li>
              ))}
            </ul>
          )}
          <div className="grid gap-4 md:grid-cols-2">
            {section('Earnings', ['earning', 'reimbursement'])}
            {section('Deductions', ['deduction', 'rounding'])}
          </div>
          {section('Employer contributions', ['employer_contribution'])}
          <div className="flex flex-wrap items-center justify-between gap-2 rounded-md bg-indigo-50 p-3">
            <span>
              Gross {formatINR(data.gross_earnings)} − deductions {formatINR(data.total_deductions)}
            </span>
            <strong className="text-lg">Net {formatINR(data.net_pay)}</strong>
          </div>
          {data.tax && (
            <p className="text-sm text-slate-600">
              Income tax ({data.tax.regime} regime):{' '}
              {formatINR(data.tax.total_tax, { whole: true })} for the year,{' '}
              {formatINR(data.tax.tds_till_date, { whole: true })} deducted before this month,{' '}
              {formatINR(data.tax.monthly_tds)} this month ({data.tax.months_remaining} month(s)
              left).
            </p>
          )}
          <div className="flex justify-end">
            <Button variant="secondary" onClick={() => void openPayslip()}>
              <Download className="size-4" aria-hidden />{' '}
              {['locked', 'paid'].includes(run.status) ? 'Payslip' : 'Payslip preview'}
            </Button>
          </div>
        </div>
      )}
    </Dialog>
  );
}

function BankFiles({ run }: { run: Run }) {
  const queryClient = useQueryClient();
  const [open, setOpen] = useState(false);
  const formats = useQuery({
    queryKey: ['bank-formats'],
    queryFn: () => api<{ code: string; name: string }[]>('/payroll/runs/formats/'),
  });
  const files = useQuery({
    queryKey: ['bank-files', run.public_id],
    queryFn: () =>
      api<
        {
          public_id: string;
          format: string;
          record_count: number;
          total_amount: string;
          held_released: boolean;
          created_at: string;
          url: string;
        }[]
      >(`/payroll/runs/${run.public_id}/bank-files/`),
  });
  const generate = useMutation({
    mutationFn: (body: Record<string, unknown>) =>
      api<{ problems: string[]; url: string }>(`/payroll/runs/${run.public_id}/bank-files/`, {
        method: 'POST',
        body,
      }),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['bank-files', run.public_id] });
      setOpen(false);
    },
  });
  return (
    <Card>
      <CardHeader
        title="Bank transfer files"
        actions={
          <Button size="sm" variant="secondary" onClick={() => setOpen(true)}>
            Generate
          </Button>
        }
      />
      {generate.data?.problems.length ? (
        <p className="px-4 pt-3 text-sm text-amber-800">
          Skipped: {generate.data.problems.join('; ')}
        </p>
      ) : null}
      {!files.data?.length ? (
        <p className="p-4 text-sm text-slate-500">
          None yet. Salaries on hold are left out; generate a “released holds” file after releasing
          them.
        </p>
      ) : (
        <ul className="divide-y divide-slate-100 text-sm">
          {files.data.map((f) => (
            <li
              key={f.public_id}
              className="flex flex-wrap items-center justify-between gap-2 px-4 py-2"
            >
              <span>
                {f.format}
                {f.held_released && <Badge tone="amber">released holds</Badge>} · {f.record_count}{' '}
                payments · {formatINR(f.total_amount)}
                <span className="text-slate-500"> · {formatDateTime(f.created_at)}</span>
              </span>
              <a
                href={f.url}
                className="text-indigo-700 hover:underline"
                target="_blank"
                rel="noopener"
              >
                Download
              </a>
            </li>
          ))}
        </ul>
      )}
      <Dialog open={open} onClose={() => setOpen(false)} title="Generate bank file">
        <form
          className="space-y-3"
          onSubmit={(e) => {
            e.preventDefault();
            const d = Object.fromEntries(new FormData(e.currentTarget).entries()) as Record<
              string,
              string
            >;
            generate.mutate({
              format: d.format,
              payment_date: d.payment_date,
              released_holds: d.released_holds === 'on',
            });
          }}
        >
          <ErrorMessage error={generate.error} />
          <Field label="Format">
            {(p) => (
              <Select {...p} name="format">
                {formats.data?.map((f) => (
                  <option key={f.code} value={f.code}>
                    {f.name}
                  </option>
                ))}
              </Select>
            )}
          </Field>
          <Field label="Payment date">
            {(p) => <Input {...p} name="payment_date" type="date" required />}
          </Field>
          <label className="flex items-center gap-2 text-sm">
            <input type="checkbox" name="released_holds" className="size-4" /> Only salaries
            released from hold
          </label>
          <p className="text-xs text-amber-800">Account numbers are included in full.</p>
          <div className="flex justify-end gap-2">
            <Button type="button" variant="secondary" onClick={() => setOpen(false)}>
              Cancel
            </Button>
            <Button type="submit" loading={generate.isPending}>
              Generate
            </Button>
          </div>
        </form>
      </Dialog>
    </Card>
  );
}

export function RunDetailPage() {
  const { id = '' } = useParams();
  const { can } = useAuth();
  const queryClient = useQueryClient();
  const [q, setQ] = useState('');
  const [filter, setFilter] = useState('');
  const [page, setPage] = useState(1);
  const [selected, setSelected] = useState<RunEmployee | null>(null);
  const [dialog, setDialog] = useState<'pay' | 'reverse' | 'hold' | null>(null);
  const [holdFor, setHoldFor] = useState<RunEmployee | null>(null);
  const search = useDebounced(q);
  const run = useQuery({
    queryKey: ['payroll-run', id],
    queryFn: () => api<Run>(`/payroll/runs/${id}/`),
    refetchInterval: (query) => (query.state.data?.status === 'processing' ? 1500 : false),
  });
  const employees = useQuery({
    queryKey: ['payroll-run-employees', id, search, filter, page, run.data?.status],
    queryFn: () =>
      api<Paginated<RunEmployee>>(`/payroll/runs/${id}/employees/`, {
        query: { q: search, status: filter, page },
      }),
    enabled: Boolean(run.data && run.data.status !== 'draft' && run.data.status !== 'processing'),
    placeholderData: (prev) => prev,
  });
  const refresh = () => {
    void queryClient.invalidateQueries({ queryKey: ['payroll-run', id] });
    void queryClient.invalidateQueries({ queryKey: ['payroll-run-employees', id] });
    void queryClient.invalidateQueries({ queryKey: ['payroll-runs'] });
  };
  const act = useMutation({
    mutationFn: ({ path, body }: { path: string; body?: Record<string, unknown> }) =>
      api<Run>(`/payroll/runs/${id}/${path}/`, { method: 'POST', body }),
    onSuccess: () => {
      setDialog(null);
      setHoldFor(null);
      refresh();
    },
  });
  if (run.isLoading) return <Spinner />;
  if (!run.data) return <ErrorMessage error={run.error} />;
  const r = run.data;
  const editable = ['processed', 'reviewed'].includes(r.status);

  return (
    <>
      <PageHeader
        title={`Payroll · ${formatMonth(r.month)}`}
        description={
          r.run_type === 'reversal'
            ? `Reversal run: ${r.notes}`
            : `${formatDate(r.period_start)} to ${formatDate(r.period_end)}`
        }
        actions={<Badge tone={runTone(r.status)}>{r.status}</Badge>}
      />
      {r.run_type === 'regular' && (
        <Card className="mb-4 flex flex-wrap items-center justify-between gap-3 p-4">
          <Stepper status={r.status} />
          <div className="flex flex-wrap gap-2">
            {can('payroll.edit', 'company') &&
              ['draft', 'processed', 'reviewed', 'failed'].includes(r.status) && (
                <Button
                  variant={r.status === 'draft' ? 'primary' : 'secondary'}
                  onClick={() => act.mutate({ path: 'process' })}
                  loading={act.isPending && act.variables?.path === 'process'}
                >
                  <Play className="size-4" aria-hidden />{' '}
                  {r.status === 'draft' ? 'Process' : 'Re-process'}
                </Button>
              )}
            {can('payroll.approve', 'company') && r.status === 'processed' && (
              <Button
                onClick={() => act.mutate({ path: 'review' })}
                loading={act.isPending && act.variables?.path === 'review'}
              >
                <Check className="size-4" aria-hidden /> Mark reviewed
              </Button>
            )}
            {can('payroll.lock', 'company') && r.status === 'reviewed' && (
              <Button
                onClick={() => act.mutate({ path: 'lock' })}
                loading={act.isPending && act.variables?.path === 'lock'}
              >
                <Lock className="size-4" aria-hidden /> Lock &amp; publish payslips
              </Button>
            )}
            {can('payroll.approve', 'company') && r.status === 'locked' && (
              <Button onClick={() => setDialog('pay')}>Mark as paid</Button>
            )}
            {can('payroll.reverse', 'company') && r.status === 'locked' && (
              <Button variant="secondary" onClick={() => setDialog('reverse')}>
                <Undo2 className="size-4" aria-hidden /> Reverse
              </Button>
            )}
            {can('payroll.export', 'company') &&
              !['draft', 'processing', 'failed'].includes(r.status) && (
                <Button
                  variant="secondary"
                  onClick={() =>
                    void downloadFile(
                      `/payroll/runs/${id}/register/`,
                      `salary-register-${r.month}.xlsx`,
                    )
                  }
                >
                  <FileSpreadsheet className="size-4" aria-hidden /> Register
                </Button>
              )}
          </div>
        </Card>
      )}
      <ErrorMessage error={act.error} />
      {r.status === 'processing' && (
        <Card className="mb-4 p-4" aria-live="polite">
          <p className="text-sm">
            Processing… {r.processed_employees} of {r.total_employees || '…'} employees
          </p>
          <div className="mt-2 h-2 overflow-hidden rounded bg-slate-100">
            <div
              className="h-full bg-indigo-600 transition-all"
              style={{
                width: `${r.total_employees ? (r.processed_employees / r.total_employees) * 100 : 5}%`,
              }}
            />
          </div>
        </Card>
      )}
      {r.status === 'failed' && <ErrorMessage error={new Error(`Processing failed: ${r.error}`)} />}
      {r.status !== 'draft' && r.status !== 'processing' && (
        <div className="mb-4 grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
          <Total label="Gross earnings" value={r.total_gross} />
          <Total label="Deductions" value={r.total_deductions} />
          <Total label="Net pay" value={r.total_net} strong />
          <Total label="Employer contributions" value={r.total_employer} />
        </div>
      )}
      {r.skipped.length > 0 && (
        <Card className="mb-4 p-4 text-sm">
          <p className="font-medium text-amber-900">{r.skipped.length} employee(s) left out</p>
          <ul className="mt-1 text-slate-600">
            {r.skipped.map((s) => (
              <li key={s.employee_code}>
                {s.employee_code} {s.name}: {s.reason}
              </li>
            ))}
          </ul>
        </Card>
      )}
      {r.locked_at && (
        <p className="mb-4 text-sm text-slate-600">
          Locked by {r.locked_by ?? 'system'} on {formatDateTime(r.locked_at)}
          {r.paid_on && ` · paid on ${formatDate(r.paid_on)} (${r.payment_reference})`}
        </p>
      )}
      {['locked', 'paid'].includes(r.status) &&
        r.run_type === 'regular' &&
        can('payroll.export', 'company') && (
          <div className="mb-4">
            <BankFiles run={r} />
          </div>
        )}
      {r.status !== 'draft' && r.status !== 'processing' && (
        <Card>
          <div className="grid gap-3 border-b border-slate-200 p-4 sm:grid-cols-3">
            <Input
              aria-label="Search employees"
              placeholder="Search name or code"
              value={q}
              onChange={(e) => {
                setQ(e.target.value);
                setPage(1);
              }}
            />
            <Select
              aria-label="Filter"
              value={filter}
              onChange={(e) => {
                setFilter(e.target.value);
                setPage(1);
              }}
            >
              <option value="">Everyone</option>
              <option value="warning">Warnings</option>
              <option value="error">Errors</option>
              <option value="hold">On hold</option>
            </Select>
          </div>
          {employees.isLoading ? (
            <Spinner />
          ) : !employees.data?.results.length ? (
            <EmptyState title="Nobody matches" />
          ) : (
            <>
              <Table>
                <thead className="bg-slate-50">
                  <tr>
                    <Th>Employee</Th>
                    <Th className="text-right">Paid days</Th>
                    <Th className="hidden text-right md:table-cell">Gross</Th>
                    <Th className="hidden text-right md:table-cell">Deductions</Th>
                    <Th className="text-right">Net pay</Th>
                    <Th className="hidden text-right lg:table-cell">vs last month</Th>
                    <Th>Status</Th>
                    <Th />
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-100">
                  {employees.data.results.map((row) => {
                    const v = variance(row);
                    return (
                      <tr key={row.public_id} className="hover:bg-slate-50">
                        <Td>
                          <button
                            type="button"
                            className="text-left font-medium text-indigo-700 hover:underline"
                            onClick={() => setSelected(row)}
                          >
                            {row.employee.name}
                          </button>
                          <span className="block text-xs text-slate-500">
                            {row.employee.employee_code}
                          </span>
                        </Td>
                        <Td className="text-right">
                          {formatDays(row.paid_days)}/{row.days_in_period}
                        </Td>
                        <Td className="hidden text-right md:table-cell">
                          {formatINR(row.gross_earnings)}
                        </Td>
                        <Td className="hidden text-right md:table-cell">
                          {formatINR(row.total_deductions)}
                        </Td>
                        <Td className="text-right font-medium">{formatINR(row.net_pay)}</Td>
                        <Td
                          className={cn(
                            'hidden text-right lg:table-cell',
                            v && Math.abs(v.pct) >= 10
                              ? 'font-semibold text-amber-700'
                              : 'text-slate-500',
                          )}
                        >
                          {v
                            ? `${v.diff >= 0 ? '+' : ''}${formatINR(v.diff, { whole: true })} (${v.pct.toFixed(1)}%)`
                            : 'new'}
                        </Td>
                        <Td>
                          <span className="flex flex-wrap gap-1">
                            {row.status !== 'ok' && (
                              <Badge tone={row.status === 'error' ? 'red' : 'amber'}>
                                {row.status}
                              </Badge>
                            )}
                            {row.is_on_hold && (
                              <Badge tone={row.hold_released ? 'green' : 'amber'}>
                                {row.hold_released ? 'released' : 'on hold'}
                              </Badge>
                            )}
                            {row.status === 'ok' && !row.is_on_hold && (
                              <Badge tone={statusTone('active')}>ok</Badge>
                            )}
                          </span>
                        </Td>
                        <Td className="text-right">
                          {can('payroll.edit', 'company') && editable && !row.is_on_hold && (
                            <Button
                              size="sm"
                              variant="ghost"
                              onClick={() => {
                                setHoldFor(row);
                                setDialog('hold');
                              }}
                            >
                              Hold
                            </Button>
                          )}
                          {can('payroll.edit', 'company') &&
                            row.is_on_hold &&
                            !row.hold_released && (
                              <Button
                                size="sm"
                                variant="ghost"
                                onClick={() =>
                                  act.mutate({
                                    path: 'release',
                                    body: { employee: row.employee.public_id },
                                  })
                                }
                              >
                                Release
                              </Button>
                            )}
                        </Td>
                      </tr>
                    );
                  })}
                </tbody>
              </Table>
              <Pagination page={page} pageSize={50} count={employees.data.count} onPage={setPage} />
            </>
          )}
        </Card>
      )}
      <EmployeeDialog run={r} row={selected} onClose={() => setSelected(null)} />
      <Dialog
        open={dialog !== null}
        onClose={() => setDialog(null)}
        title={
          dialog === 'pay'
            ? 'Mark as paid'
            : dialog === 'reverse'
              ? 'Reverse this run'
              : `Hold salary — ${holdFor?.employee.name ?? ''}`
        }
      >
        <form
          className="space-y-3"
          onSubmit={(e) => {
            e.preventDefault();
            const d = Object.fromEntries(new FormData(e.currentTarget).entries()) as Record<
              string,
              string
            >;
            if (dialog === 'pay')
              act.mutate({ path: 'pay', body: { paid_on: d.paid_on, reference: d.reference } });
            if (dialog === 'reverse') act.mutate({ path: 'reverse', body: { reason: d.reason } });
            if (dialog === 'hold')
              act.mutate({
                path: 'hold',
                body: { employee: holdFor?.employee.public_id, reason: d.reason },
              });
          }}
        >
          <ErrorMessage error={act.error} />
          {dialog === 'pay' && (
            <>
              <Field label="Paid on">
                {(p) => <Input {...p} name="paid_on" type="date" required />}
              </Field>
              <Field label="Bank reference / UTR">
                {(p) => <Input {...p} name="reference" required />}
              </Field>
            </>
          )}
          {dialog === 'reverse' && (
            <p className="text-sm text-slate-600">
              A reversal run cancels every line of this run and gives back loan EMIs, claims,
              overtime and adjustments. You can then process the month again. Paid runs cannot be
              reversed.
            </p>
          )}
          {dialog !== 'pay' && (
            <Field label="Reason">{(p) => <Input {...p} name="reason" required />}</Field>
          )}
          <div className="flex justify-end gap-2">
            <Button type="button" variant="secondary" onClick={() => setDialog(null)}>
              Cancel
            </Button>
            <Button
              type="submit"
              variant={dialog === 'reverse' ? 'danger' : 'primary'}
              loading={act.isPending}
            >
              {dialog === 'pay'
                ? 'Mark paid'
                : dialog === 'reverse'
                  ? 'Reverse run'
                  : 'Hold salary'}
            </Button>
          </div>
        </form>
      </Dialog>
    </>
  );
}
