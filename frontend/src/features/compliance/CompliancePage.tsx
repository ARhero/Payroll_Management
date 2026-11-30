import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { AlertTriangle, Download, FileUp, Play } from 'lucide-react';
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
  Table,
  Tabs,
  Td,
  Th,
} from '@/components/ui';
import { api, type Paginated } from '@/lib/api';
import { formatDate, formatINR, formatMonth } from '@/lib/format';

import { currentMonth, shiftMonth, todayIso } from '../time/shared';

type Tab = 'calendar' | 'filings' | 'bonus' | 'form16' | 'settings';

export type CalendarItem = {
  return_type: string;
  label: string;
  state: string | null;
  period_start: string;
  period_end: string;
  due_date: string;
  status: 'not_due' | 'due' | 'overdue' | 'generated' | 'filed' | 'paid' | 'before_go_live';
  filing: string | null;
  amount_due: string | null;
  rule: { id: number; version: number; verified: boolean };
};

export type Filing = {
  public_id: string;
  return_type: string;
  return_label: string;
  state: string | null;
  period_start: string;
  period_end: string;
  due_date: string | null;
  status: 'generated' | 'filed' | 'paid' | 'superseded';
  version: number;
  revises: string | null;
  file_name: string;
  has_file: boolean;
  totals: Record<string, string | number>;
  params: Record<string, unknown>;
  warnings: string[];
  acknowledgement_no: string;
  filed_on: string | null;
  generated_at: string;
  challans: {
    public_id: string;
    challan_no: string;
    bsr_code: string;
    amount: string;
    paid_on: string;
  }[];
  rule_versions?: Record<string, unknown>;
  lines?: Record<string, unknown>[];
  line_count?: number;
};

export function fyNow() {
  const [y, m] = todayIso().split('-').map(Number) as [number, number];
  return m >= 4 ? y : y - 1;
}

export const fyLabel = (fy: number) => `${fy}-${String((fy + 1) % 100).padStart(2, '0')}`;

export function statusBadge(status: string) {
  const tone =
    (
      {
        paid: 'green',
        filed: 'green',
        generated: 'blue',
        overdue: 'red',
        due: 'amber',
        not_due: 'gray',
        superseded: 'gray',
      } as const
    )[status as 'paid'] ?? 'gray';
  return <Badge tone={tone}>{status.replace(/_/g, ' ')}</Badge>;
}

function periodText(start: string, end: string) {
  const a = start.slice(0, 7);
  const b = end.slice(0, 7);
  return a === b ? formatMonth(a) : `${formatMonth(a)} – ${formatMonth(b)}`;
}

export function CompliancePage() {
  const [tab, setTab] = useState<Tab>('calendar');
  const [fy, setFy] = useState(fyNow());
  const [open, setOpen] = useState<string | null>(null);
  return (
    <>
      <PageHeader
        title="Compliance"
        description="Statutory returns and registers generated from locked payroll, with due dates and filing status."
        actions={
          <Select
            aria-label="Financial year"
            className="h-9 w-36"
            value={fy}
            onChange={(e) => setFy(Number(e.target.value))}
          >
            {[fyNow(), fyNow() - 1].map((y) => (
              <option key={y} value={y}>
                FY {fyLabel(y)}
              </option>
            ))}
          </Select>
        }
      />
      <Tabs<Tab>
        value={tab}
        onChange={setTab}
        tabs={[
          { value: 'calendar', label: 'Calendar' },
          { value: 'filings', label: 'Filings' },
          { value: 'bonus', label: 'Bonus & gratuity' },
          { value: 'form16', label: 'Form 16' },
          { value: 'settings', label: 'Settings' },
        ]}
      />
      {tab === 'calendar' && <CalendarTab fy={fy} onOpen={setOpen} onGoto={setTab} />}
      {tab === 'filings' && <FilingsTab fy={fy} onOpen={setOpen} />}
      {tab === 'bonus' && <BonusTab fy={fy} onOpen={setOpen} />}
      {tab === 'form16' && <Form16Tab fy={fy} />}
      {tab === 'settings' && <SettingsTab />}
      <FilingDialog id={open} onClose={() => setOpen(null)} onOpen={setOpen} />
    </>
  );
}

// ---------------------------------------------------------------------------- calendar
function CalendarTab({
  fy,
  onOpen,
  onGoto,
}: {
  fy: number;
  onOpen: (id: string) => void;
  onGoto: (t: Tab) => void;
}) {
  const { can } = useAuth();
  const queryClient = useQueryClient();
  const [show, setShow] = useState<'open' | 'all'>('open');
  const [deposit, setDeposit] = useState<CalendarItem | null>(null);
  const { data, isLoading, error } = useQuery({
    queryKey: ['compliance-calendar', fy],
    queryFn: () =>
      api<{ items: CalendarItem[]; unverified: Record<string, number> }>('/compliance/calendar/', {
        query: { fy },
      }),
  });
  const generate = useMutation({
    mutationFn: (item: CalendarItem) =>
      api<Filing>('/compliance/filings/generate/', {
        method: 'POST',
        body: {
          return_type: item.return_type,
          period_start: item.period_start,
          state: item.state ?? '',
        },
      }),
    onSuccess: (f) => {
      void queryClient.invalidateQueries({ queryKey: ['compliance-calendar'] });
      void queryClient.invalidateQueries({ queryKey: ['compliance-filings'] });
      onOpen(f.public_id);
    },
  });
  if (isLoading) return <Spinner />;
  if (!data) return <ErrorMessage error={error} />;
  const today = todayIso();
  const items = data.items.filter(
    (i) => show === 'all' || !['paid', 'filed', 'before_go_live'].includes(i.status),
  );
  const unverified = data.unverified.due_dates ?? 0;
  return (
    <div className="space-y-4">
      {unverified > 0 && (
        <div
          role="alert"
          className="flex gap-2 rounded-md border border-amber-300 bg-amber-50 p-3 text-sm text-amber-900"
        >
          <AlertTriangle className="mt-0.5 size-4 shrink-0" aria-hidden />
          Due dates are seeded defaults ({unverified} unverified). Verify them, especially state PT
          and LWF dates, before relying on this calendar.
        </div>
      )}
      <Card>
        <CardHeader
          title={`FY ${fyLabel(fy)} obligations`}
          actions={
            <Select
              aria-label="Show"
              className="h-8 w-40"
              value={show}
              onChange={(e) => setShow(e.target.value as 'open' | 'all')}
            >
              <option value="open">Open items</option>
              <option value="all">Everything</option>
            </Select>
          }
        />
        <ErrorMessage error={generate.error} />
        {!items.length ? (
          <EmptyState title="Nothing open" />
        ) : (
          <Table>
            <thead className="bg-slate-50">
              <tr>
                <Th>Due</Th>
                <Th>Return</Th>
                <Th>Period</Th>
                <Th>Status</Th>
                <Th className="text-right">Amount</Th>
                <Th />
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {items.map((i) => {
                const ended = i.period_end < today;
                const key = `${i.return_type}-${i.state}-${i.period_start}`;
                return (
                  <tr key={key}>
                    <Td className={i.status === 'overdue' ? 'font-semibold text-red-700' : ''}>
                      {formatDate(i.due_date)}
                    </Td>
                    <Td className="whitespace-normal">
                      {i.label}
                      {!i.rule.verified && (
                        <span
                          className="ml-1 text-xs text-amber-700"
                          title="Due-date rule not verified"
                        >
                          *
                        </span>
                      )}
                    </Td>
                    <Td>{periodText(i.period_start, i.period_end)}</Td>
                    <Td>{statusBadge(i.status)}</Td>
                    <Td className="text-right tabular-nums">
                      {i.amount_due !== null ? formatINR(i.amount_due, { whole: true }) : '—'}
                    </Td>
                    <Td className="text-right">
                      {i.status === 'before_go_live' ? null : i.filing ? (
                        <Button size="sm" variant="ghost" onClick={() => onOpen(i.filing!)}>
                          Open
                        </Button>
                      ) : i.return_type === 'TDS_PAYMENT' ? (
                        ended &&
                        can('compliance.edit', 'company') && (
                          <Button size="sm" variant="secondary" onClick={() => setDeposit(i)}>
                            Record deposit
                          </Button>
                        )
                      ) : i.return_type === 'FORM16' ? (
                        <Button size="sm" variant="ghost" onClick={() => onGoto('form16')}>
                          Form 16
                        </Button>
                      ) : i.return_type === 'BONUS' ? (
                        <Button size="sm" variant="ghost" onClick={() => onGoto('bonus')}>
                          Bonus
                        </Button>
                      ) : (
                        ended &&
                        can('compliance.create', 'company') && (
                          <Button
                            size="sm"
                            variant="secondary"
                            loading={generate.isPending && generate.variables === i}
                            onClick={() => generate.mutate(i)}
                          >
                            <Play className="size-3.5" aria-hidden /> Generate
                          </Button>
                        )
                      )}
                    </Td>
                  </tr>
                );
              })}
            </tbody>
          </Table>
        )}
      </Card>
      <TdsDepositDialog item={deposit} onClose={() => setDeposit(null)} />
    </div>
  );
}

function TdsDepositDialog({ item, onClose }: { item: CalendarItem | null; onClose: () => void }) {
  const queryClient = useQueryClient();
  const save = useMutation({
    mutationFn: (body: Record<string, unknown>) =>
      api<Filing>('/compliance/filings/tds-payment/', { method: 'POST', body }),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['compliance-calendar'] });
      onClose();
    },
  });
  return (
    <Dialog
      open={item !== null}
      onClose={onClose}
      title={item ? `TDS deposit · ${formatMonth(item.period_start.slice(0, 7))}` : ''}
    >
      <form
        className="space-y-3"
        onSubmit={(e) => {
          e.preventDefault();
          const f = Object.fromEntries(new FormData(e.currentTarget).entries());
          save.mutate({ ...f, month: item?.period_start.slice(0, 7) });
        }}
      >
        <ErrorMessage error={save.error} />
        <div className="grid gap-3 sm:grid-cols-2">
          <Field label="Challan serial no.">
            {(p) => <Input {...p} name="challan_no" required />}
          </Field>
          <Field label="BSR code">
            {(p) => <Input {...p} name="bsr_code" required maxLength={7} />}
          </Field>
          <Field label="Amount (₹)">
            {(p) => <Input {...p} name="amount" type="number" min="1" step="0.01" required />}
          </Field>
          <Field label="Deposited on">
            {(p) => <Input {...p} name="paid_on" type="date" required />}
          </Field>
        </div>
        <div className="flex justify-end gap-2">
          <Button type="button" variant="secondary" onClick={onClose}>
            Cancel
          </Button>
          <Button type="submit" loading={save.isPending}>
            Save
          </Button>
        </div>
      </form>
    </Dialog>
  );
}

// ---------------------------------------------------------------------------- filings
const TYPES: [string, string][] = [
  ['', 'All returns'],
  ['PF_ECR', 'PF ECR'],
  ['ESI', 'ESI'],
  ['PT', 'Professional tax'],
  ['LWF', 'Labour welfare fund'],
  ['TDS_PAYMENT', 'TDS deposits'],
  ['TDS_24Q', 'TDS return (24Q)'],
  ['BONUS', 'Bonus'],
  ['GRATUITY', 'Gratuity provision'],
  ['FORM16', 'Form 16'],
];

function FilingsTab({ fy, onOpen }: { fy: number; onOpen: (id: string) => void }) {
  const [type, setType] = useState('');
  const [page, setPage] = useState(1);
  const { data, isLoading, error } = useQuery({
    queryKey: ['compliance-filings', fy, type, page],
    queryFn: () =>
      api<Paginated<Filing>>('/compliance/filings/', { query: { fy, return_type: type, page } }),
    placeholderData: (prev) => prev,
  });
  return (
    <Card>
      <CardHeader
        title="Generated returns and registers"
        actions={
          <Select
            aria-label="Return type"
            className="h-8 w-48"
            value={type}
            onChange={(e) => {
              setType(e.target.value);
              setPage(1);
            }}
          >
            {TYPES.map(([v, l]) => (
              <option key={v} value={v}>
                {l}
              </option>
            ))}
          </Select>
        }
      />
      {isLoading ? (
        <Spinner />
      ) : error ? (
        <ErrorMessage error={error} />
      ) : !data?.results.length ? (
        <EmptyState title="Nothing generated yet" />
      ) : (
        <>
          <Table>
            <thead className="bg-slate-50">
              <tr>
                <Th>Return</Th>
                <Th>Period</Th>
                <Th>Version</Th>
                <Th>Status</Th>
                <Th className="text-right">Amount</Th>
                <Th className="hidden md:table-cell">Warnings</Th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {data.results.map((f) => (
                <tr key={f.public_id} className="hover:bg-slate-50">
                  <Td>
                    <button
                      type="button"
                      className="text-left font-medium text-indigo-700 hover:underline"
                      onClick={() => onOpen(f.public_id)}
                    >
                      {f.return_label}
                      {f.state && ` · ${f.state}`}
                    </button>
                  </Td>
                  <Td>{periodText(f.period_start, f.period_end)}</Td>
                  <Td>
                    {f.version > 1 ? (
                      <Badge tone="blue">revision {f.version - 1}</Badge>
                    ) : (
                      'original'
                    )}
                  </Td>
                  <Td>{statusBadge(f.status)}</Td>
                  <Td className="text-right tabular-nums">
                    {formatINR(String(f.totals.amount_due ?? 0), { whole: true })}
                  </Td>
                  <Td className="hidden md:table-cell">
                    {f.warnings.length ? <Badge tone="amber">{f.warnings.length}</Badge> : '—'}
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

const TOTAL_LABELS: Record<string, string> = {
  members: 'Members',
  employees: 'Employees',
  gross: 'Gross wages',
  epf_wages: 'EPF wages',
  eps_wages: 'EPS wages',
  edli_wages: 'EDLI wages',
  ee_share: 'Employee share',
  er_share: 'Employer EPF share',
  eps_share: 'Pension (EPS)',
  edli: 'EDLI',
  admin: 'Admin charges',
  ac1: 'A/c 1',
  ac2: 'A/c 2',
  ac10: 'A/c 10',
  ac21: 'A/c 21',
  wages: 'Wages',
  employee: 'Employee contribution',
  employer: 'Employer contribution',
  amount_paid: 'Amount paid',
  tds: 'TDS deducted',
  deposited: 'TDS deposited',
  liability: 'Total liability',
  eligible_liability: 'Payable if all left today',
  change: 'Change from last provision',
  eligible: 'Eligible employees',
  signed: 'Signed',
  registration: 'Registration',
  amount_due: 'Amount due',
};

const MONEY = new Set([
  'gross',
  'epf_wages',
  'eps_wages',
  'edli_wages',
  'ee_share',
  'er_share',
  'eps_share',
  'edli',
  'admin',
  'ac1',
  'ac2',
  'ac10',
  'ac21',
  'wages',
  'employee',
  'employer',
  'amount_paid',
  'tds',
  'deposited',
  'liability',
  'eligible_liability',
  'change',
  'amount_due',
]);

function FilingDialog({
  id,
  onClose,
  onOpen,
}: {
  id: string | null;
  onClose: () => void;
  onOpen: (id: string) => void;
}) {
  const { can } = useAuth();
  const queryClient = useQueryClient();
  const [mode, setMode] = useState<'view' | 'filed' | 'challan' | 'bonus'>('view');
  const { data: f, isLoading } = useQuery({
    queryKey: ['compliance-filing', id],
    queryFn: () => api<Filing>(`/compliance/filings/${id}/`),
    enabled: id !== null,
  });
  const done = () => {
    void queryClient.invalidateQueries({ queryKey: ['compliance-filing', id] });
    void queryClient.invalidateQueries({ queryKey: ['compliance-calendar'] });
    void queryClient.invalidateQueries({ queryKey: ['compliance-filings'] });
    setMode('view');
  };
  const act = useMutation({
    mutationFn: ({ path, body }: { path: string; body: Record<string, unknown> }) =>
      api<Filing>(`/compliance/filings/${id}/${path}/`, { method: 'POST', body }),
    onSuccess: done,
  });
  const revise = useMutation({
    mutationFn: () =>
      api<Filing>('/compliance/filings/generate/', {
        method: 'POST',
        body: {
          return_type: f?.return_type,
          period_start: f?.period_start,
          state: f?.state ?? '',
          revise: true,
          percent: f?.params.percent,
        },
      }),
    onSuccess: (n) => {
      done();
      onOpen(n.public_id);
    },
  });
  const download = async () => {
    const { url } = await api<{ url: string }>(`/compliance/filings/${id}/download/`);
    window.open(url, '_blank', 'noopener');
  };
  const close = () => {
    setMode('view');
    onClose();
  };
  const columns = f?.lines?.length
    ? Object.keys(f.lines[0]!)
        .filter((k) => !['months'].includes(k))
        .slice(0, 9)
    : [];
  return (
    <Dialog
      open={id !== null}
      onClose={close}
      title={
        f
          ? `${f.return_label}${f.state ? ` · ${f.state}` : ''} · ${periodText(f.period_start, f.period_end)}`
          : 'Filing'
      }
      wide
    >
      {isLoading || !f ? (
        <Spinner />
      ) : (
        <div className="space-y-4">
          <ErrorMessage error={act.error ?? revise.error} />
          <div className="flex flex-wrap items-center gap-2 text-sm">
            {statusBadge(f.status)}
            {f.version > 1 && <Badge tone="blue">revision {f.version - 1}</Badge>}
            {f.due_date && <span>due {formatDate(f.due_date)}</span>}
            {f.acknowledgement_no && (
              <span>
                · ack {f.acknowledgement_no} on {formatDate(f.filed_on)}
              </span>
            )}
          </div>
          {f.warnings.length > 0 && (
            <ul className="max-h-32 overflow-y-auto rounded-md bg-amber-50 p-3 text-sm text-amber-900">
              {f.warnings.map((w) => (
                <li key={w}>{w}</li>
              ))}
            </ul>
          )}
          <dl className="grid gap-2 text-sm sm:grid-cols-3">
            {Object.entries(f.totals).map(([k, v]) => (
              <div key={k}>
                <dt className="text-xs text-slate-500">{TOTAL_LABELS[k] ?? k}</dt>
                <dd className="font-medium tabular-nums">
                  {MONEY.has(k) ? formatINR(String(v)) : String(v)}
                </dd>
              </div>
            ))}
          </dl>
          {f.challans.length > 0 && (
            <div className="text-sm">
              <p className="font-medium">Challans</p>
              {f.challans.map((c) => (
                <p key={c.public_id} className="text-slate-600">
                  {c.challan_no} {c.bsr_code && `(BSR ${c.bsr_code})`} · {formatINR(c.amount)} on{' '}
                  {formatDate(c.paid_on)}
                </p>
              ))}
            </div>
          )}
          {mode === 'filed' && (
            <form
              className="grid gap-3 rounded-md border border-slate-200 p-3 sm:grid-cols-3"
              onSubmit={(e) => {
                e.preventDefault();
                act.mutate({
                  path: 'filed',
                  body: Object.fromEntries(new FormData(e.currentTarget).entries()),
                });
              }}
            >
              <Field label="Acknowledgement / token no.">
                {(p) => <Input {...p} name="acknowledgement_no" required />}
              </Field>
              <Field label="Filed on">
                {(p) => (
                  <Input {...p} name="filed_on" type="date" required defaultValue={todayIso()} />
                )}
              </Field>
              <div className="flex items-end">
                <Button type="submit" loading={act.isPending}>
                  Save
                </Button>
              </div>
            </form>
          )}
          {mode === 'challan' && (
            <form
              className="grid gap-3 rounded-md border border-slate-200 p-3 sm:grid-cols-4"
              onSubmit={(e) => {
                e.preventDefault();
                act.mutate({
                  path: 'challans',
                  body: Object.fromEntries(new FormData(e.currentTarget).entries()),
                });
              }}
            >
              <Field label="Challan / CRN">
                {(p) => <Input {...p} name="challan_no" required />}
              </Field>
              <Field label="Amount (₹)">
                {(p) => (
                  <Input
                    {...p}
                    name="amount"
                    type="number"
                    step="0.01"
                    min="1"
                    required
                    defaultValue={String(f.totals.amount_due ?? '')}
                  />
                )}
              </Field>
              <Field label="Paid on">
                {(p) => (
                  <Input {...p} name="paid_on" type="date" required defaultValue={todayIso()} />
                )}
              </Field>
              <div className="flex items-end">
                <Button type="submit" loading={act.isPending}>
                  Add
                </Button>
              </div>
            </form>
          )}
          {mode === 'bonus' && (
            <form
              className="flex flex-wrap items-end gap-3 rounded-md border border-slate-200 p-3"
              onSubmit={(e) => {
                e.preventDefault();
                act.mutate({
                  path: 'post-bonus',
                  body: Object.fromEntries(new FormData(e.currentTarget).entries()),
                });
              }}
            >
              <Field label="Pay in payroll month">
                {(p) => (
                  <Input {...p} name="month" type="month" required defaultValue={currentMonth()} />
                )}
              </Field>
              <Button type="submit" loading={act.isPending}>
                Add to payroll
              </Button>
            </form>
          )}
          {mode === 'view' && (
            <div className="flex flex-wrap gap-2">
              {f.has_file && can('compliance.export', 'company') && (
                <Button size="sm" variant="secondary" onClick={() => void download()}>
                  <Download className="size-4" aria-hidden /> {f.file_name}
                </Button>
              )}
              {f.status === 'generated' &&
                !['GRATUITY', 'BONUS'].includes(f.return_type) &&
                can('compliance.edit', 'company') && (
                  <Button size="sm" onClick={() => setMode('filed')}>
                    Mark filed
                  </Button>
                )}
              {['generated', 'filed'].includes(f.status) &&
                Number(f.totals.amount_due ?? 0) > 0 &&
                !['GRATUITY', 'BONUS', 'TDS_24Q'].includes(f.return_type) &&
                can('compliance.edit', 'company') && (
                  <Button size="sm" variant="secondary" onClick={() => setMode('challan')}>
                    Add challan
                  </Button>
                )}
              {['filed', 'paid'].includes(f.status) &&
                !['TDS_PAYMENT', 'FORM16'].includes(f.return_type) &&
                can('compliance.create', 'company') && (
                  <Button
                    size="sm"
                    variant="secondary"
                    loading={revise.isPending}
                    onClick={() => revise.mutate()}
                  >
                    Generate revised return
                  </Button>
                )}
              {f.return_type === 'BONUS' &&
                f.status !== 'superseded' &&
                !f.params.posted_month &&
                can('compliance.approve', 'company') && (
                  <Button size="sm" onClick={() => setMode('bonus')}>
                    Pay through payroll
                  </Button>
                )}
              {typeof f.params.posted_month === 'string' && (
                <Badge tone="green">added to {formatMonth(f.params.posted_month)} payroll</Badge>
              )}
            </div>
          )}
          {f.lines && f.lines.length > 0 && (
            <details>
              <summary className="cursor-pointer text-sm font-medium">
                Rows ({f.line_count})
              </summary>
              <div className="mt-2 max-h-72 overflow-auto">
                <table className="w-full text-xs">
                  <thead>
                    <tr className="text-left text-slate-500">
                      {columns.map((c) => (
                        <th key={c} className="px-2 py-1">
                          {c.replace(/_/g, ' ')}
                        </th>
                      ))}
                    </tr>
                  </thead>
                  <tbody>
                    {f.lines.map((ln, i) => (
                      <tr key={i} className="border-t border-slate-100">
                        {columns.map((c) => (
                          <td key={c} className="px-2 py-1">
                            {String(ln[c] ?? '')}
                          </td>
                        ))}
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </details>
          )}
        </div>
      )}
    </Dialog>
  );
}

// ---------------------------------------------------------------------------- bonus & gratuity
function BonusTab({ fy, onOpen }: { fy: number; onOpen: (id: string) => void }) {
  const { can } = useAuth();
  const queryClient = useQueryClient();
  const settings = useQuery({
    queryKey: ['compliance-settings'],
    queryFn: () => api<Record<string, string | null>>('/compliance/settings/'),
  });
  const [percent, setPercent] = useState('');
  const [month, setMonth] = useState(shiftMonth(currentMonth(), -1));
  const gen = useMutation({
    mutationFn: (body: Record<string, unknown>) =>
      api<Filing>('/compliance/filings/generate/', { method: 'POST', body }),
    onSuccess: (f) => {
      void queryClient.invalidateQueries({ queryKey: ['compliance-filings'] });
      onOpen(f.public_id);
    },
  });
  const allowed = can('compliance.create', 'company');
  return (
    <div className="grid gap-4 lg:grid-cols-2">
      <Card>
        <CardHeader title={`Statutory bonus · FY ${fyLabel(fy)}`} />
        <form
          className="space-y-3 p-4"
          onSubmit={(e) => {
            e.preventDefault();
            gen.mutate({
              return_type: 'BONUS',
              period_start: `${fy}-04-01`,
              percent: percent || settings.data?.bonus_percent,
            });
          }}
        >
          <p className="text-sm text-slate-600">
            Works out bonus from locked payroll for the year: months where the wage is within the
            eligibility ceiling, wage capped at the calculation ceiling (or the minimum wage you
            set), at least the minimum days worked.
          </p>
          <Field
            label="Bonus %"
            hint={`Company default: ${settings.data?.bonus_percent ?? 'not set'}`}
          >
            {(p) => (
              <Input
                {...p}
                type="number"
                step="0.01"
                min="0"
                value={percent}
                onChange={(e) => setPercent(e.target.value)}
                placeholder={settings.data?.bonus_percent ?? ''}
              />
            )}
          </Field>
          <ErrorMessage error={gen.error} />
          {allowed && (
            <Button type="submit" loading={gen.isPending && gen.variables?.return_type === 'BONUS'}>
              Generate bonus register
            </Button>
          )}
        </form>
      </Card>
      <Card>
        <CardHeader title="Gratuity provision" />
        <form
          className="space-y-3 p-4"
          onSubmit={(e) => {
            e.preventDefault();
            gen.mutate({ return_type: 'GRATUITY', month });
          }}
        >
          <p className="text-sm text-slate-600">
            Liability for every employee on the month end: last drawn gratuity wage × days per year
            ÷ days per month × years counted, capped. Shows the change from the previous provision.
          </p>
          <Field label="Month">
            {(p) => (
              <Input
                {...p}
                type="month"
                value={month}
                onChange={(e) => setMonth(e.target.value)}
                required
              />
            )}
          </Field>
          {allowed && (
            <Button
              type="submit"
              loading={gen.isPending && gen.variables?.return_type === 'GRATUITY'}
            >
              Generate provision
            </Button>
          )}
        </form>
      </Card>
    </div>
  );
}

// ---------------------------------------------------------------------------- Form 16
type F16 = {
  public_id: string;
  employee: { public_id: string; name: string; employee_code: string };
  fy: number;
  has_part_a: boolean;
  has_part_b: boolean;
  signature_status: string;
  published: boolean;
  generated_at: string | null;
  summary: { total_tax?: string; tds?: string; regime?: string };
};

function Form16Tab({ fy }: { fy: number }) {
  const { can } = useAuth();
  const queryClient = useQueryClient();
  const [page, setPage] = useState(1);
  const { data, isLoading } = useQuery({
    queryKey: ['form16', fy, page],
    queryFn: () => api<Paginated<F16>>('/compliance/form16/', { query: { fy, page } }),
  });
  const refresh = () => void queryClient.invalidateQueries({ queryKey: ['form16'] });
  const generate = useMutation({
    mutationFn: () => api('/compliance/form16/generate/', { method: 'POST', body: { fy } }),
    onSuccess: refresh,
  });
  const publish = useMutation({
    mutationFn: () =>
      api<{ published: number }>('/compliance/form16/publish/', { method: 'POST', body: { fy } }),
    onSuccess: refresh,
  });
  const partA = useMutation({
    mutationFn: (fd: FormData) =>
      api<{ matched: number; unmatched: string[] }>('/compliance/form16/part-a/', {
        method: 'POST',
        form: fd,
      }),
    onSuccess: refresh,
  });
  const open = async (id: string, part: 'a' | 'b') => {
    const { url } = await api<{ url: string }>(`/compliance/form16/${id}/download/`, {
      query: { part },
    });
    window.open(url, '_blank', 'noopener');
  };
  return (
    <Card>
      <CardHeader
        title={`Form 16 · FY ${fyLabel(fy)}`}
        actions={
          <div className="flex flex-wrap gap-2">
            {can('compliance.create', 'company') && (
              <Button
                size="sm"
                variant="secondary"
                loading={generate.isPending}
                onClick={() => generate.mutate()}
              >
                Generate Part B
              </Button>
            )}
            {can('compliance.approve', 'company') && (
              <Button size="sm" loading={publish.isPending} onClick={() => publish.mutate()}>
                Publish to employees
              </Button>
            )}
          </div>
        }
      />
      <div className="space-y-2 p-4 text-sm">
        <p className="text-slate-600">
          Part B is generated from payroll and the final tax computation. Part A comes from TRACES:
          upload a zip of PDFs named by PAN (for example ABCDE1234F.pdf).
        </p>
        {can('compliance.create', 'company') && (
          <form
            className="flex flex-wrap items-center gap-2"
            onSubmit={(e) => {
              e.preventDefault();
              const fd = new FormData(e.currentTarget);
              fd.append('fy', String(fy));
              partA.mutate(fd);
            }}
          >
            <Input
              aria-label="Part A zip"
              name="file"
              type="file"
              accept=".zip"
              required
              className="h-9 w-64 py-1"
            />
            <Button size="sm" type="submit" variant="secondary" loading={partA.isPending}>
              <FileUp className="size-4" aria-hidden /> Upload Part A
            </Button>
          </form>
        )}
        {partA.data && (
          <p role="status" className="text-emerald-700">
            Matched {partA.data.matched}.{' '}
            {partA.data.unmatched.length > 0 && `Not matched: ${partA.data.unmatched.join(', ')}`}
          </p>
        )}
        {publish.data && (
          <p role="status" className="text-emerald-700">
            {publish.data.published} published.
          </p>
        )}
        <ErrorMessage error={generate.error ?? publish.error ?? partA.error} />
      </div>
      {isLoading ? (
        <Spinner />
      ) : !data?.results.length ? (
        <EmptyState title="No Form 16 yet">
          Generate Part B after the year's payroll is locked.
        </EmptyState>
      ) : (
        <>
          <Table>
            <thead className="bg-slate-50">
              <tr>
                <Th>Employee</Th>
                <Th className="text-right">Tax for the year</Th>
                <Th className="text-right">TDS</Th>
                <Th>Part A</Th>
                <Th>Signature</Th>
                <Th>Published</Th>
                <Th />
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {data.results.map((r) => (
                <tr key={r.public_id}>
                  <Td>
                    {r.employee.name}
                    <span className="block text-xs text-slate-500">{r.employee.employee_code}</span>
                  </Td>
                  <Td className="text-right tabular-nums">
                    {r.summary.total_tax ? formatINR(r.summary.total_tax, { whole: true }) : '—'}
                  </Td>
                  <Td className="text-right tabular-nums">
                    {r.summary.tds ? formatINR(r.summary.tds, { whole: true }) : '—'}
                  </Td>
                  <Td>
                    {r.has_part_a ? <Badge tone="green">uploaded</Badge> : <Badge>missing</Badge>}
                  </Td>
                  <Td>
                    <Badge
                      tone={
                        r.signature_status === 'signed'
                          ? 'green'
                          : r.signature_status === 'failed'
                            ? 'red'
                            : 'gray'
                      }
                    >
                      {r.signature_status}
                    </Badge>
                  </Td>
                  <Td>{r.published ? 'Yes' : 'No'}</Td>
                  <Td className="text-right">
                    {r.has_part_b && can('compliance.export', 'company') && (
                      <Button size="sm" variant="ghost" onClick={() => void open(r.public_id, 'b')}>
                        Part B
                      </Button>
                    )}
                    {r.has_part_a && can('compliance.export', 'company') && (
                      <Button size="sm" variant="ghost" onClick={() => void open(r.public_id, 'a')}>
                        Part A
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

// ---------------------------------------------------------------------------- settings
type Settings = {
  responsible_person_name: string;
  responsible_person_designation: string;
  responsible_person_pan_masked: string | null;
  responsible_person_email: string;
  responsible_person_phone: string;
  deductor_category: string;
  lwf_registrations: Record<string, string>;
  bonus_percent: string | null;
  bonus_minimum_wage: string | null;
  form16_signatory_place: string;
};

function SettingsTab() {
  const { can } = useAuth();
  const queryClient = useQueryClient();
  const { data, isLoading } = useQuery({
    queryKey: ['compliance-settings'],
    queryFn: () => api<Settings>('/compliance/settings/'),
  });
  const save = useMutation({
    mutationFn: (body: Record<string, unknown>) =>
      api<Settings>('/compliance/settings/', { method: 'PATCH', body }),
    onSuccess: (d) => queryClient.setQueryData(['compliance-settings'], d),
  });
  if (isLoading || !data) return <Spinner />;
  const editable = can('compliance.edit', 'company');
  return (
    <Card>
      <form
        className="space-y-4 p-4"
        onSubmit={(e) => {
          e.preventDefault();
          const f = Object.fromEntries(new FormData(e.currentTarget).entries()) as Record<
            string,
            string
          >;
          const body: Record<string, unknown> = {
            ...f,
            bonus_percent: f.bonus_percent || null,
            bonus_minimum_wage: f.bonus_minimum_wage || null,
          };
          if (!f.responsible_person_pan) delete body.responsible_person_pan;
          else body.responsible_person_pan = f.responsible_person_pan.toUpperCase();
          body.lwf_registrations = Object.fromEntries(
            (f.lwf_registrations ?? '')
              .split(',')
              .map((x) => x.split('=').map((y) => y.trim()))
              .filter((x) => x.length === 2 && x[0]),
          );
          save.mutate(body);
        }}
      >
        <ErrorMessage error={save.error} />
        {save.isSuccess && (
          <p role="status" className="text-sm text-emerald-700">
            Saved.
          </p>
        )}
        <p className="text-sm text-slate-600">
          TAN, PAN, PF establishment and ESI employer codes are on the company in Organisation; PT
          registration numbers are on each branch.
        </p>
        <fieldset disabled={!editable} className="grid gap-4 sm:grid-cols-3">
          <Field label="Person responsible for TDS">
            {(p) => (
              <Input
                {...p}
                name="responsible_person_name"
                defaultValue={data.responsible_person_name}
              />
            )}
          </Field>
          <Field label="Designation">
            {(p) => (
              <Input
                {...p}
                name="responsible_person_designation"
                defaultValue={data.responsible_person_designation}
              />
            )}
          </Field>
          <Field
            label="PAN"
            hint={
              data.responsible_person_pan_masked
                ? `Current ${data.responsible_person_pan_masked}; blank keeps it`
                : undefined
            }
          >
            {(p) => (
              <Input {...p} name="responsible_person_pan" maxLength={10} autoComplete="off" />
            )}
          </Field>
          <Field label="Email">
            {(p) => (
              <Input
                {...p}
                name="responsible_person_email"
                type="email"
                defaultValue={data.responsible_person_email}
              />
            )}
          </Field>
          <Field label="Phone">
            {(p) => (
              <Input
                {...p}
                name="responsible_person_phone"
                defaultValue={data.responsible_person_phone}
              />
            )}
          </Field>
          <Field label="Deductor category">
            {(p) => <Input {...p} name="deductor_category" defaultValue={data.deductor_category} />}
          </Field>
          <Field label="LWF registrations" hint="state=number, comma separated">
            {(p) => (
              <Input
                {...p}
                name="lwf_registrations"
                defaultValue={Object.entries(data.lwf_registrations)
                  .map(([k, v]) => `${k}=${v}`)
                  .join(', ')}
              />
            )}
          </Field>
          <Field label="Default bonus %">
            {(p) => (
              <Input
                {...p}
                name="bonus_percent"
                type="number"
                step="0.01"
                defaultValue={data.bonus_percent ?? ''}
              />
            )}
          </Field>
          <Field
            label="Minimum wage for bonus (₹/month)"
            hint="Used when higher than the bonus ceiling"
          >
            {(p) => (
              <Input
                {...p}
                name="bonus_minimum_wage"
                type="number"
                step="0.01"
                defaultValue={data.bonus_minimum_wage ?? ''}
              />
            )}
          </Field>
          <Field label="Form 16 place of signing">
            {(p) => (
              <Input
                {...p}
                name="form16_signatory_place"
                defaultValue={data.form16_signatory_place}
              />
            )}
          </Field>
        </fieldset>
        {editable && (
          <div className="flex justify-end">
            <Button type="submit" loading={save.isPending}>
              Save
            </Button>
          </div>
        )}
      </form>
    </Card>
  );
}
