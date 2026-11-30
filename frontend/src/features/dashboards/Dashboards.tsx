import { useQuery } from '@tanstack/react-query';
import { AlertTriangle, CalendarClock, Megaphone } from 'lucide-react';
import type { ReactNode } from 'react';
import { Link } from 'react-router-dom';
import {
  Bar,
  BarChart,
  CartesianGrid,
  Legend,
  Line,
  LineChart,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from 'recharts';

import {
  Badge,
  Card,
  CardHeader,
  EmptyState,
  ErrorMessage,
  Spinner,
  statusTone,
} from '@/components/ui';
import { api } from '@/lib/api';
import { formatDate, formatDateTime, formatDays, formatINR, formatINRCompact } from '@/lib/format';

// validated categorical slots 1-3 (see the dataviz reference palette); fixed order, never cycled
const SERIES = ['#2a78d6', '#eb6834', '#1baf7a'] as const;
const AXIS = { fontSize: 12, fill: '#52514e' };
const GRID = '#e5e7eb';

const monthLabel = (iso: string) =>
  new Intl.DateTimeFormat('en-IN', { month: 'short', year: '2-digit', timeZone: 'UTC' }).format(
    new Date(`${iso}T00:00:00Z`),
  );

export function Stat({
  label,
  value,
  hint,
  to,
}: {
  label: string;
  value: ReactNode;
  hint?: ReactNode;
  to?: string;
}) {
  const body = (
    <Card className="h-full p-4 transition-colors hover:border-indigo-300">
      <p className="text-sm text-slate-600">{label}</p>
      <p className="mt-1 text-2xl font-semibold text-slate-900 tabular-nums">{value}</p>
      {hint && <p className="mt-1 text-xs text-slate-500">{hint}</p>}
    </Card>
  );
  return to ? (
    <Link
      to={to}
      className="block rounded-lg focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-indigo-500"
    >
      {body}
    </Link>
  ) : (
    body
  );
}

/** Chart with a visually hidden data table for screen readers. */
function ChartCard({
  title,
  children,
  table,
}: {
  title: string;
  children: ReactNode;
  table: { head: string[]; rows: (string | number)[][] };
}) {
  return (
    <Card>
      <CardHeader title={title} />
      <div className="h-64 p-2" aria-hidden>
        {children}
      </div>
      <table className="sr-only">
        <caption>{title}</caption>
        <thead>
          <tr>
            {table.head.map((h) => (
              <th key={h}>{h}</th>
            ))}
          </tr>
        </thead>
        <tbody>
          {table.rows.map((r, i) => (
            <tr key={i}>
              {r.map((c, j) => (
                <td key={j}>{c}</td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </Card>
  );
}

// ---------------------------------------------------------------------------- employee
type MyDash = {
  leave: {
    code: string;
    name: string;
    color: string;
    closing: string;
    pending: string;
    tracked: boolean;
  }[];
  payslip: { public_id: string; month: string; net_pay: string } | null;
  pending_requests: { module: string; title: string; created_at: string }[];
  policies_to_acknowledge: number;
  announcements: {
    public_id: string;
    title: string;
    body: string;
    published_on: string;
    is_pinned: boolean;
  }[];
};

export function MyDashboard() {
  const { data, isLoading } = useQuery({
    queryKey: ['dashboard', 'me'],
    queryFn: () => api<MyDash>('/dashboards/me/'),
  });
  if (isLoading) return <Spinner />;
  if (!data || !Array.isArray(data.leave)) return null;
  return (
    <div className="space-y-4">
      {data.announcements.length > 0 && (
        <Card>
          <CardHeader title="Announcements" />
          <ul className="divide-y divide-slate-100">
            {data.announcements.map((a) => (
              <li key={a.public_id} className="flex gap-3 px-4 py-3 text-sm">
                <Megaphone className="mt-0.5 size-4 shrink-0 text-indigo-600" aria-hidden />
                <div>
                  <p className="font-medium">
                    {a.title} {a.is_pinned && <Badge tone="amber">pinned</Badge>}
                  </p>
                  <p className="whitespace-pre-line text-slate-700">{a.body}</p>
                  <p className="text-xs text-slate-500">{formatDate(a.published_on)}</p>
                </div>
              </li>
            ))}
          </ul>
        </Card>
      )}
      <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
        <Stat
          label="Latest payslip"
          value={data.payslip ? formatINR(data.payslip.net_pay) : '—'}
          hint={data.payslip ? `Net pay for ${monthLabel(data.payslip.month)}` : 'No payslip yet'}
          to="/me/pay"
        />
        {data.leave
          .filter((l) => l.tracked)
          .slice(0, 2)
          .map((l) => (
            <Stat
              key={l.code}
              label={`${l.name} balance`}
              value={`${formatDays(l.closing)} days`}
              hint={
                Number(l.pending) > 0 ? `${formatDays(l.pending)} days pending approval` : undefined
              }
              to="/me/leave"
            />
          ))}
        {data.policies_to_acknowledge > 0 && (
          <Stat
            label="Policies to acknowledge"
            value={data.policies_to_acknowledge}
            to="/me/policies"
          />
        )}
      </div>
      {data.pending_requests.length > 0 && (
        <Card>
          <CardHeader title="Your requests awaiting approval" />
          <ul className="divide-y divide-slate-100 text-sm">
            {data.pending_requests.map((r, i) => (
              <li key={i} className="flex items-center justify-between gap-2 px-4 py-2">
                <span>{r.title}</span>
                <span className="text-xs text-slate-500">{formatDateTime(r.created_at)}</span>
              </li>
            ))}
          </ul>
        </Card>
      )}
    </div>
  );
}

// ---------------------------------------------------------------------------- HR
type HRDash = {
  headcount: number;
  by_status: Record<string, number>;
  joiners_this_month: number;
  leavers_this_month: number;
  attrition_12m: string | null;
  trend: { month: string; joiners: number; leavers: number; headcount: number }[];
  departments: { name: string; count: number }[];
  confirmations_due: {
    public_id: string;
    name: string;
    employee_code: string;
    designation: string;
    date: string;
  }[];
  pending_approvals: { module: string; count: number }[];
  helpdesk?: { open: number; unassigned: number; overdue: number };
};

export function HRDashboard() {
  const { data, isLoading, error } = useQuery({
    queryKey: ['dashboard', 'hr'],
    queryFn: () => api<HRDash>('/dashboards/hr/'),
  });
  if (isLoading) return <Spinner />;
  if (!data) return <ErrorMessage error={error} />;
  const trend = data.trend.map((t) => ({ ...t, label: monthLabel(t.month) }));
  const pending = data.pending_approvals.reduce((s, p) => s + p.count, 0);
  return (
    <div className="space-y-4">
      <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
        <Stat
          label="Headcount"
          value={data.headcount}
          hint={`${data.by_status.probation ?? 0} on probation · ${data.by_status.notice ?? 0} on notice`}
          to="/admin/employees"
        />
        <Stat
          label="Joiners / leavers this month"
          value={`${data.joiners_this_month} / ${data.leavers_this_month}`}
        />
        <Stat
          label="Attrition, last 12 months"
          value={data.attrition_12m !== null ? `${data.attrition_12m}%` : '—'}
          hint="Leavers ÷ average headcount"
          to="/reports/attrition"
        />
        <Stat
          label="Pending approvals"
          value={pending}
          hint={
            data.pending_approvals
              .slice(0, 3)
              .map((p) => `${p.module} ${p.count}`)
              .join(' · ') || undefined
          }
          to="/approvals"
        />
      </div>
      <div className="grid gap-4 lg:grid-cols-2">
        <ChartCard
          title="Headcount, last 12 months"
          table={{ head: ['Month', 'Headcount'], rows: trend.map((t) => [t.label, t.headcount]) }}
        >
          <ResponsiveContainer>
            <LineChart data={trend} margin={{ top: 8, right: 16, bottom: 0, left: 0 }}>
              <CartesianGrid stroke={GRID} vertical={false} />
              <XAxis dataKey="label" tick={AXIS} tickLine={false} axisLine={false} />
              <YAxis
                tick={AXIS}
                tickLine={false}
                axisLine={false}
                allowDecimals={false}
                width={40}
              />
              <Tooltip />
              <Line
                isAnimationActive={false}
                type="monotone"
                dataKey="headcount"
                name="Headcount"
                stroke={SERIES[0]}
                strokeWidth={2}
                dot={{ r: 3 }}
                activeDot={{ r: 5 }}
              />
            </LineChart>
          </ResponsiveContainer>
        </ChartCard>
        <ChartCard
          title="Joiners and leavers"
          table={{
            head: ['Month', 'Joiners', 'Leavers'],
            rows: trend.map((t) => [t.label, t.joiners, t.leavers]),
          }}
        >
          <ResponsiveContainer>
            <BarChart data={trend} margin={{ top: 8, right: 16, bottom: 0, left: 0 }} barGap={2}>
              <CartesianGrid stroke={GRID} vertical={false} />
              <XAxis dataKey="label" tick={AXIS} tickLine={false} axisLine={false} />
              <YAxis
                tick={AXIS}
                tickLine={false}
                axisLine={false}
                allowDecimals={false}
                width={32}
              />
              <Tooltip cursor={{ fill: '#f1f5f9' }} />
              <Legend wrapperStyle={{ fontSize: 12 }} />
              <Bar
                isAnimationActive={false}
                dataKey="joiners"
                name="Joiners"
                fill={SERIES[0]}
                radius={[4, 4, 0, 0]}
                maxBarSize={14}
              />
              <Bar
                isAnimationActive={false}
                dataKey="leavers"
                name="Leavers"
                fill={SERIES[1]}
                radius={[4, 4, 0, 0]}
                maxBarSize={14}
              />
            </BarChart>
          </ResponsiveContainer>
        </ChartCard>
      </div>
      <div className="grid gap-4 lg:grid-cols-3">
        <Card>
          <CardHeader title="By department" />
          <ul className="space-y-2 p-4 text-sm">
            {data.departments.map((d) => (
              <li key={d.name}>
                <div className="flex justify-between">
                  <span>{d.name}</span>
                  <span className="tabular-nums">{d.count}</span>
                </div>
                <div className="mt-1 h-1.5 rounded-full bg-slate-100">
                  <div
                    className="h-1.5 rounded-full"
                    style={{
                      width: `${(d.count / Math.max(1, data.headcount)) * 100}%`,
                      background: SERIES[0],
                    }}
                  />
                </div>
              </li>
            ))}
          </ul>
        </Card>
        <Card>
          <CardHeader title="Confirmations due (30 days)" />
          {!data.confirmations_due.length ? (
            <EmptyState title="None due" />
          ) : (
            <ul className="divide-y divide-slate-100 text-sm">
              {data.confirmations_due.map((c) => (
                <li key={c.public_id} className="flex justify-between gap-2 px-4 py-2">
                  <Link
                    className="text-indigo-700 hover:underline"
                    to={`/admin/employees/${c.public_id}`}
                  >
                    {c.name}
                    <span className="block text-xs text-slate-500">{c.designation}</span>
                  </Link>
                  <span className="text-xs">{formatDate(c.date)}</span>
                </li>
              ))}
            </ul>
          )}
        </Card>
        {data.helpdesk && (
          <Card>
            <CardHeader title="Helpdesk" />
            <dl className="grid grid-cols-3 gap-2 p-4 text-center text-sm">
              <div>
                <dt className="text-slate-500">Open</dt>
                <dd className="text-xl font-semibold">{data.helpdesk.open}</dd>
              </div>
              <div>
                <dt className="text-slate-500">Unassigned</dt>
                <dd className="text-xl font-semibold">{data.helpdesk.unassigned}</dd>
              </div>
              <div>
                <dt className="text-slate-500">Past target</dt>
                <dd className="text-xl font-semibold">
                  {data.helpdesk.overdue > 0 && (
                    <AlertTriangle
                      className="mr-1 inline size-4 text-amber-600"
                      aria-label="attention"
                    />
                  )}
                  {data.helpdesk.overdue}
                </dd>
              </div>
            </dl>
            <p className="px-4 pb-4 text-sm">
              <Link className="text-indigo-700 hover:underline" to="/helpdesk">
                Open the queue
              </Link>
            </p>
          </Card>
        )}
      </div>
    </div>
  );
}

// ---------------------------------------------------------------------------- payroll
type PayrollDash = {
  trend: {
    month: string;
    gross: string;
    deductions: string;
    net: string;
    employer: string;
    cost: string;
    employees: number;
  }[];
  latest_month: string | null;
  previous_month: string | null;
  breakup: { code: string; name: string; kind: string; amount: string; previous: string | null }[];
  movers: {
    public_id: string;
    name: string;
    employee_code: string;
    net: string;
    previous: string;
    change: string;
    reason: string;
  }[];
  open_run: {
    public_id: string;
    period_start: string;
    status: string;
    processed: number;
    total: number;
  } | null;
};

function change(now: string, before: string | null) {
  if (before === null || Number(before) === 0) return null;
  return ((Number(now) - Number(before)) / Math.abs(Number(before))) * 100;
}

export function PayrollDashboard() {
  const { data, isLoading, error } = useQuery({
    queryKey: ['dashboard', 'payroll'],
    queryFn: () => api<PayrollDash>('/dashboards/payroll/'),
  });
  if (isLoading) return <Spinner />;
  if (!data) return <ErrorMessage error={error} />;
  const trend = data.trend.map((t) => ({
    label: monthLabel(t.month),
    net: Number(t.net),
    deductions: Number(t.deductions),
    employer: Number(t.employer),
    raw: t,
  }));
  const last = data.trend.at(-1);
  const prev = data.trend.at(-2);
  const delta = last && prev ? change(last.cost, prev.cost) : null;
  return (
    <div className="space-y-4">
      <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
        <Stat
          label={last ? `Cost to company, ${monthLabel(last.month)}` : 'Cost to company'}
          value={last ? formatINR(last.cost, { whole: true }) : '—'}
          hint={
            delta !== null
              ? `${delta >= 0 ? '+' : ''}${delta.toFixed(1)}% on the month before`
              : undefined
          }
        />
        <Stat
          label="Net pay"
          value={last ? formatINR(last.net, { whole: true }) : '—'}
          hint={last ? `${last.employees} employees` : undefined}
        />
        <Stat label="Deductions" value={last ? formatINR(last.deductions, { whole: true }) : '—'} />
        <Stat
          label="Current run"
          value={
            data.open_run ? (
              <Badge tone={statusTone(data.open_run.status)}>{data.open_run.status}</Badge>
            ) : (
              'None open'
            )
          }
          hint={
            data.open_run
              ? `${monthLabel(data.open_run.period_start)} · ${data.open_run.processed}/${data.open_run.total} processed`
              : undefined
          }
          to={data.open_run ? `/payroll/runs/${data.open_run.public_id}` : '/payroll/runs'}
        />
      </div>
      <ChartCard
        title="Monthly payroll cost (locked runs)"
        table={{
          head: ['Month', 'Net pay', 'Deductions', 'Employer contributions'],
          rows: trend.map((t) => [
            t.label,
            formatINR(t.raw.net),
            formatINR(t.raw.deductions),
            formatINR(t.raw.employer),
          ]),
        }}
      >
        <ResponsiveContainer>
          <BarChart data={trend} margin={{ top: 8, right: 16, bottom: 0, left: 8 }}>
            <CartesianGrid stroke={GRID} vertical={false} />
            <XAxis dataKey="label" tick={AXIS} tickLine={false} axisLine={false} />
            <YAxis
              tick={AXIS}
              tickLine={false}
              axisLine={false}
              width={64}
              tickFormatter={(v: number) => formatINRCompact(v)}
            />
            <Tooltip
              cursor={{ fill: '#f1f5f9' }}
              formatter={(v: number) => formatINR(v, { whole: true })}
            />
            <Legend wrapperStyle={{ fontSize: 12 }} />
            <Bar
              isAnimationActive={false}
              dataKey="net"
              name="Net pay"
              stackId="c"
              fill={SERIES[0]}
              stroke="#fff"
              strokeWidth={1}
              maxBarSize={36}
            />
            <Bar
              isAnimationActive={false}
              dataKey="deductions"
              name="Deductions"
              stackId="c"
              fill={SERIES[1]}
              stroke="#fff"
              strokeWidth={1}
              maxBarSize={36}
            />
            <Bar
              isAnimationActive={false}
              dataKey="employer"
              name="Employer contributions"
              stackId="c"
              fill={SERIES[2]}
              stroke="#fff"
              strokeWidth={1}
              radius={[4, 4, 0, 0]}
              maxBarSize={36}
            />
          </BarChart>
        </ResponsiveContainer>
      </ChartCard>
      <div className="grid gap-4 lg:grid-cols-2">
        <Card>
          <CardHeader
            title={data.latest_month ? `Pay heads, ${monthLabel(data.latest_month)}` : 'Pay heads'}
          />
          {!data.breakup.length ? (
            <EmptyState title="No locked payroll yet" />
          ) : (
            <table className="w-full text-sm">
              <thead className="bg-slate-50 text-left text-xs uppercase text-slate-500">
                <tr>
                  <th className="px-4 py-2">Head</th>
                  <th className="px-4 py-2 text-right">Amount</th>
                  <th className="px-4 py-2 text-right">vs last month</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {data.breakup.map((b) => {
                  const pct = change(b.amount, b.previous);
                  return (
                    <tr key={b.code}>
                      <td className="px-4 py-1.5">
                        {b.name}
                        <span className="ml-1 text-xs text-slate-500">
                          {b.kind.replace('_', ' ')}
                        </span>
                      </td>
                      <td className="px-4 py-1.5 text-right tabular-nums">
                        {formatINR(b.amount, { whole: true })}
                      </td>
                      <td className="px-4 py-1.5 text-right tabular-nums text-slate-600">
                        {pct === null ? 'new' : `${pct >= 0 ? '+' : ''}${pct.toFixed(1)}%`}
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          )}
        </Card>
        <Card>
          <CardHeader title="Biggest changes in net pay" />
          {!data.movers.length ? (
            <EmptyState title="Needs two locked months" />
          ) : (
            <ul className="divide-y divide-slate-100 text-sm">
              {data.movers.map((m) => (
                <li key={m.public_id} className="flex items-center justify-between gap-2 px-4 py-2">
                  <span>
                    {m.name} <span className="text-xs text-slate-500">{m.employee_code}</span>
                    {m.reason && <Badge tone="gray">{m.reason}</Badge>}
                  </span>
                  <span className="text-right tabular-nums">
                    {Number(m.change) >= 0 ? '+' : ''}
                    {formatINR(m.change, { whole: true })}
                    <span className="block text-xs text-slate-500">
                      {formatINR(m.previous, { whole: true })} → {formatINR(m.net, { whole: true })}
                    </span>
                  </span>
                </li>
              ))}
            </ul>
          )}
        </Card>
      </div>
    </div>
  );
}

// ---------------------------------------------------------------------------- compliance
type ComplianceDash = {
  counts: Record<string, number>;
  items: {
    return_type: string;
    label: string;
    period_start: string;
    period_end: string;
    due_date: string;
    status: string;
    filing: string | null;
    amount_due: string | null;
  }[];
};

export function ComplianceDashboard() {
  const { data, isLoading, error } = useQuery({
    queryKey: ['dashboard', 'compliance'],
    queryFn: () => api<ComplianceDash>('/dashboards/compliance/'),
  });
  if (isLoading) return <Spinner />;
  if (!data) return <ErrorMessage error={error} />;
  return (
    <div className="space-y-4">
      <div className="grid gap-4 sm:grid-cols-3">
        <Stat
          label="Overdue"
          value={
            <>
              {(data.counts.overdue ?? 0) > 0 && (
                <AlertTriangle className="mr-1 inline size-5 text-red-600" aria-label="attention" />
              )}
              {data.counts.overdue ?? 0}
            </>
          }
          to="/payroll/compliance"
        />
        <Stat label="Due now" value={data.counts.due ?? 0} to="/payroll/compliance" />
        <Stat
          label="Filed or paid this year"
          value={(data.counts.filed ?? 0) + (data.counts.paid ?? 0)}
        />
      </div>
      <Card>
        <CardHeader title="Due in the next 30 days and overdue" />
        {!data.items.length ? (
          <EmptyState title="Nothing due" />
        ) : (
          <ul className="divide-y divide-slate-100 text-sm">
            {data.items.map((i, n) => (
              <li key={n} className="flex flex-wrap items-center justify-between gap-2 px-4 py-2">
                <span className="flex items-center gap-2">
                  {i.status === 'overdue' ? (
                    <AlertTriangle className="size-4 text-red-600" aria-hidden />
                  ) : (
                    <CalendarClock className="size-4 text-slate-500" aria-hidden />
                  )}
                  {i.label}
                  <span className="text-xs text-slate-500">
                    {formatDate(i.period_start)} – {formatDate(i.period_end)}
                  </span>
                </span>
                <span className="flex items-center gap-2">
                  {i.amount_due && (
                    <span className="tabular-nums">{formatINR(i.amount_due, { whole: true })}</span>
                  )}
                  <span className="text-xs">due {formatDate(i.due_date)}</span>
                  <Badge
                    tone={i.status === 'overdue' ? 'red' : i.status === 'due' ? 'amber' : 'gray'}
                  >
                    {i.status.replace('_', ' ')}
                  </Badge>
                </span>
              </li>
            ))}
          </ul>
        )}
      </Card>
    </div>
  );
}
