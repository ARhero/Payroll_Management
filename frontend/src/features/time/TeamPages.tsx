import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { FileSpreadsheet, Lock, Unlock } from 'lucide-react';
import { useState } from 'react';
import { useNavigate } from 'react-router-dom';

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
import { api, ApiError, type Paginated } from '@/lib/api';
import { cn } from '@/lib/cn';
import { formatDate, formatDateTime, formatDays, formatMinutes, formatMonth } from '@/lib/format';

import { useDebounced, useMasters } from '../employees/hooks';
import type { LeaveRequestRow } from './MyLeavePage';
import {
  currentMonth,
  MonthPicker,
  shiftMonth,
  StatusLegend,
  statusMeta,
  todayIso,
} from './shared';

// ============================================================================ register
type Register = {
  month: string;
  dates: string[];
  is_locked: boolean;
  count: number;
  page: number;
  page_size: number;
  rows: {
    employee: { public_id: string; name: string; employee_code: string; designation: string };
    days: Record<string, { status: string; late: boolean; manual: boolean }>;
    totals: { paid: string; lop: string; late: number; ot: number };
  }[];
};

type Editing = { employee: Register['rows'][number]['employee']; date: string; status?: string };
type DayBody =
  { status: string; remarks: string } | { in_time: string; out_time: string; remarks: string };

export function RegisterPage() {
  const { can } = useAuth();
  const queryClient = useQueryClient();
  const masters = useMasters();
  const [month, setMonth] = useState(currentMonth());
  const [branch, setBranch] = useState('');
  const [department, setDepartment] = useState('');
  const [q, setQ] = useState('');
  const [page, setPage] = useState(1);
  const [editing, setEditing] = useState<Editing | null>(null);
  const [selected, setSelected] = useState<Map<string, string>>(new Map());
  const [bulkOpen, setBulkOpen] = useState(false);
  const navigate = useNavigate();
  const search = useDebounced(q);
  const key = ['attendance-register', { month, branch, department, search, page }];
  const { data, isLoading, error } = useQuery({
    queryKey: key,
    queryFn: () =>
      api<Register>('/attendance/register/', {
        query: { month, branch, department, q: search, page },
      }),
    placeholderData: (prev) => prev,
  });
  const canEdit = can('attendance.edit') && !data?.is_locked;
  const save = useMutation({
    mutationFn: (body: DayBody) =>
      api('/attendance/days/', {
        method: 'POST',
        body: { employee: editing?.employee.public_id, work_date: editing?.date, ...body },
      }),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['attendance-register'] });
      setEditing(null);
    },
  });
  const process = useMutation({
    mutationFn: () =>
      api<{ processed_days: number }>('/attendance/process/', { method: 'POST', body: { month } }),
    onSuccess: () => void queryClient.invalidateQueries({ queryKey: ['attendance-register'] }),
  });
  const today = todayIso();
  const pageIds = data?.rows.map((r) => r.employee.public_id) ?? [];
  const allOnPage = pageIds.length > 0 && pageIds.every((id) => selected.has(id));
  const toggle = (id: string, name: string) =>
    setSelected((prev) => {
      const next = new Map(prev);
      if (next.has(id)) next.delete(id);
      else next.set(id, name);
      return next;
    });
  const togglePage = () =>
    setSelected((prev) => {
      const next = new Map(prev);
      for (const r of data?.rows ?? []) {
        if (allOnPage) next.delete(r.employee.public_id);
        else next.set(r.employee.public_id, r.employee.name);
      }
      return next;
    });

  return (
    <>
      <PageHeader
        title="Attendance register"
        description="Monthly muster. Late arrivals are underlined; manual or imported entries are marked with a dot."
        actions={
          <>
            <MonthPicker
              value={month}
              onChange={(m) => {
                setMonth(m);
                setPage(1);
                setSelected(new Map());
              }}
            />
            {canEdit && (
              <Button
                variant="secondary"
                onClick={() => process.mutate()}
                loading={process.isPending}
              >
                Recalculate
              </Button>
            )}
            {can('import.create') && (
              <Button
                variant="secondary"
                onClick={() => navigate('/admin/imports?kind=attendance')}
              >
                <FileSpreadsheet className="size-4" aria-hidden /> Import from Excel
              </Button>
            )}
            {canEdit && (
              <Button
                disabled={selected.size === 0}
                title={selected.size === 0 ? 'Tick employees in the register first' : undefined}
                onClick={() => setBulkOpen(true)}
              >
                Mark selected{selected.size > 0 ? ` (${selected.size})` : ''}
              </Button>
            )}
          </>
        }
      />
      <Card>
        <div className="grid gap-3 border-b border-slate-200 p-4 sm:grid-cols-3">
          <Input
            aria-label="Search"
            placeholder="Search name or code"
            value={q}
            onChange={(e) => {
              setQ(e.target.value);
              setPage(1);
            }}
          />
          <Select
            aria-label="Branch"
            value={branch}
            onChange={(e) => {
              setBranch(e.target.value);
              setPage(1);
            }}
          >
            <option value="">All branches</option>
            {masters.branches.map((b) => (
              <option key={b.public_id} value={b.public_id}>
                {b.name}
              </option>
            ))}
          </Select>
          <Select
            aria-label="Department"
            value={department}
            onChange={(e) => {
              setDepartment(e.target.value);
              setPage(1);
            }}
          >
            <option value="">All departments</option>
            {masters.departments.map((d) => (
              <option key={d.public_id} value={d.public_id}>
                {d.name}
              </option>
            ))}
          </Select>
        </div>
        {data?.is_locked && (
          <p className="flex items-center gap-2 border-b border-slate-200 px-4 py-2 text-sm text-slate-600">
            <Lock className="size-4" aria-hidden /> {formatMonth(month)} is locked for payroll.
          </p>
        )}
        <ErrorMessage error={error ?? process.error} />
        {isLoading ? (
          <Spinner />
        ) : !data?.rows.length ? (
          <EmptyState title="Nobody to show" />
        ) : (
          <>
            <div className="overflow-x-auto">
              <table className="min-w-full border-separate border-spacing-0 text-xs">
                <thead>
                  <tr>
                    <th
                      scope="col"
                      className="sticky left-0 z-10 bg-slate-50 px-3 py-2 text-left font-semibold text-slate-600"
                    >
                      {canEdit && (
                        <input
                          type="checkbox"
                          className="mr-2 size-4 align-middle"
                          aria-label="Select everyone on this page"
                          checked={allOnPage}
                          onChange={togglePage}
                        />
                      )}
                      Employee
                    </th>
                    {data.dates.map((d) => (
                      <th
                        key={d}
                        scope="col"
                        className="bg-slate-50 px-1 py-2 text-center font-medium text-slate-500"
                      >
                        {Number(d.slice(8))}
                      </th>
                    ))}
                    <th
                      scope="col"
                      className="bg-slate-50 px-2 py-2 text-right font-semibold text-slate-600"
                    >
                      Paid
                    </th>
                    <th
                      scope="col"
                      className="bg-slate-50 px-2 py-2 text-right font-semibold text-slate-600"
                    >
                      LOP
                    </th>
                    <th
                      scope="col"
                      className="bg-slate-50 px-2 py-2 text-right font-semibold text-slate-600"
                    >
                      Late
                    </th>
                    <th
                      scope="col"
                      className="bg-slate-50 px-2 py-2 text-right font-semibold text-slate-600"
                    >
                      OT
                    </th>
                  </tr>
                </thead>
                <tbody>
                  {data.rows.map((row) => (
                    <tr key={row.employee.public_id}>
                      <th
                        scope="row"
                        className="sticky left-0 z-10 whitespace-nowrap border-b border-slate-100 bg-white px-3 py-1.5 text-left font-normal"
                      >
                        {canEdit && (
                          <input
                            type="checkbox"
                            className="mr-2 size-4 align-middle"
                            aria-label={`Select ${row.employee.name}`}
                            checked={selected.has(row.employee.public_id)}
                            onChange={() => toggle(row.employee.public_id, row.employee.name)}
                          />
                        )}
                        <span className="font-medium text-slate-900">{row.employee.name}</span>{' '}
                        <span className="text-slate-500">{row.employee.employee_code}</span>
                      </th>
                      {data.dates.map((d) => {
                        const cell = row.days[d];
                        const meta = statusMeta(cell?.status);
                        const clickable = canEdit && d <= today;
                        return (
                          <td key={d} className="border-b border-slate-100 p-0.5">
                            <button
                              type="button"
                              disabled={!clickable}
                              onClick={() => {
                                save.reset();
                                setEditing({
                                  employee: row.employee,
                                  date: d,
                                  status: cell?.status,
                                });
                              }}
                              aria-label={`${row.employee.name}, ${formatDate(d)}: ${cell ? meta.label : 'no record'}`}
                              className={cn(
                                'relative flex h-7 w-8 items-center justify-center rounded font-mono text-[11px] font-semibold',
                                cell ? meta.cell : 'text-slate-300',
                                cell?.late && 'underline decoration-red-500 decoration-2',
                                clickable && 'hover:ring-2 hover:ring-indigo-300',
                              )}
                            >
                              {cell?.status === 'NA' ? '' : (cell?.status ?? '·')}
                              {cell?.manual && (
                                <span
                                  className="absolute right-0.5 top-0.5 size-1.5 rounded-full bg-indigo-600"
                                  aria-hidden
                                />
                              )}
                            </button>
                          </td>
                        );
                      })}
                      <td className="border-b border-slate-100 px-2 text-right">
                        {formatDays(row.totals.paid)}
                      </td>
                      <td className="border-b border-slate-100 px-2 text-right">
                        {formatDays(row.totals.lop)}
                      </td>
                      <td className="border-b border-slate-100 px-2 text-right">
                        {row.totals.late}
                      </td>
                      <td className="border-b border-slate-100 px-2 text-right">
                        {formatMinutes(row.totals.ot)}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            <div className="px-4 py-3">
              <StatusLegend />
            </div>
            <Pagination
              page={data.page}
              pageSize={data.page_size}
              count={data.count}
              onPage={setPage}
            />
          </>
        )}
      </Card>
      <Dialog
        open={editing !== null}
        onClose={() => setEditing(null)}
        title={editing ? `${editing.employee.name} · ${formatDate(editing.date)}` : ''}
      >
        {editing && (
          <DayOverrideForm
            key={`${editing.employee.public_id}-${editing.date}`}
            initialStatus={editing.status}
            error={save.error}
            saving={save.isPending}
            onCancel={() => setEditing(null)}
            onSave={(body) => save.mutate(body)}
          />
        )}
      </Dialog>
      <Dialog
        open={bulkOpen}
        onClose={() => setBulkOpen(false)}
        title={`Mark attendance · ${selected.size} employee${selected.size === 1 ? '' : 's'}`}
      >
        {bulkOpen && (
          <BulkMarkForm
            month={month}
            today={today}
            employees={selected}
            onCancel={() => setBulkOpen(false)}
            onDone={() => {
              void queryClient.invalidateQueries({ queryKey: ['attendance-register'] });
              setSelected(new Map());
            }}
          />
        )}
      </Dialog>
    </>
  );
}

const OVERRIDE_STATUSES = ['P', 'A', 'HD', 'WO', 'H'];

/** HR override for one register cell: a status, or in/out times that the shift rules
 * turn into a status (forgot to punch). A reason is required unless going back to "Automatic". */
function DayOverrideForm({
  initialStatus,
  error,
  saving,
  onCancel,
  onSave,
}: {
  initialStatus?: string;
  error: unknown;
  saving: boolean;
  onCancel: () => void;
  onSave: (body: DayBody) => void;
}) {
  const [mode, setMode] = useState<'status' | 'times'>('status');
  const [status, setStatus] = useState(
    OVERRIDE_STATUSES.includes(initialStatus ?? '') ? (initialStatus as string) : 'P',
  );
  const [inTime, setInTime] = useState('');
  const [outTime, setOutTime] = useState('');
  const [remarks, setRemarks] = useState('');
  const reasonRequired = mode === 'times' || status !== 'auto';
  const apiError = error instanceof ApiError ? error : null;
  return (
    <form
      className="space-y-3"
      onSubmit={(e) => {
        e.preventDefault();
        onSave(
          mode === 'times' ? { in_time: inTime, out_time: outTime, remarks } : { status, remarks },
        );
      }}
    >
      <p className="text-sm text-slate-600">
        Set a status, or enter the in and out times and let the shift rules work out Present, Half
        day and late. Leave must be applied as a leave request.
      </p>
      <div role="radiogroup" aria-label="How to set this day" className="flex gap-4 text-sm">
        <label className="flex items-center gap-2">
          <input
            type="radio"
            name="mode"
            checked={mode === 'status'}
            onChange={() => setMode('status')}
          />
          Status
        </label>
        <label className="flex items-center gap-2">
          <input
            type="radio"
            name="mode"
            checked={mode === 'times'}
            onChange={() => setMode('times')}
          />
          In / out times
        </label>
      </div>
      <ErrorMessage error={error} />
      {mode === 'status' ? (
        <Field label="Status" error={apiError?.field('status')}>
          {(p) => (
            <Select {...p} value={status} onChange={(e) => setStatus(e.target.value)}>
              <option value="P">Present</option>
              <option value="HD">Half day</option>
              <option value="A">Absent</option>
              <option value="WO">Weekly off</option>
              <option value="H">Holiday</option>
              <option value="auto">Automatic (from punches)</option>
            </Select>
          )}
        </Field>
      ) : (
        <div className="grid grid-cols-2 gap-3">
          <Field label="In time" required error={apiError?.field('in_time')}>
            {(p) => (
              <Input
                {...p}
                type="time"
                required
                value={inTime}
                onChange={(e) => setInTime(e.target.value)}
              />
            )}
          </Field>
          <Field
            label="Out time"
            required
            hint="Earlier than in time = next day"
            error={apiError?.field('out_time')}
          >
            {(p) => (
              <Input
                {...p}
                type="time"
                required
                value={outTime}
                onChange={(e) => setOutTime(e.target.value)}
              />
            )}
          </Field>
        </div>
      )}
      <Field
        label="Reason"
        required={reasonRequired}
        hint="Recorded in the audit log"
        error={apiError?.field('remarks')}
      >
        {(p) => (
          <Input
            {...p}
            required={reasonRequired}
            maxLength={300}
            placeholder={reasonRequired ? 'e.g. Forgot to punch, confirmed by manager' : ''}
            value={remarks}
            onChange={(e) => setRemarks(e.target.value)}
          />
        )}
      </Field>
      <div className="flex justify-end gap-2">
        <Button type="button" variant="secondary" onClick={onCancel}>
          Cancel
        </Button>
        <Button type="submit" loading={saving}>
          Save
        </Button>
      </div>
    </form>
  );
}

function monthEnd(month: string) {
  const [y, m] = month.split('-').map(Number) as [number, number];
  return new Date(Date.UTC(y, m, 0)).toISOString().slice(0, 10);
}

/** Mark one status for the ticked employees over a date range. */
function BulkMarkForm({
  month,
  today,
  employees,
  onCancel,
  onDone,
}: {
  month: string;
  today: string;
  employees: Map<string, string>;
  onCancel: () => void;
  onDone: () => void;
}) {
  const first = `${month}-01`;
  const last = monthEnd(month) < today ? monthEnd(month) : today;
  const [from, setFrom] = useState(today >= first && today <= monthEnd(month) ? today : first);
  const [to, setTo] = useState(today >= first && today <= monthEnd(month) ? today : last);
  const [status, setStatus] = useState('P');
  const [remarks, setRemarks] = useState('');
  const [onlyWorking, setOnlyWorking] = useState(true);
  const mark = useMutation({
    mutationFn: () =>
      api<{ updated: number; skipped: number }>('/attendance/days/bulk/', {
        method: 'POST',
        body: {
          employees: [...employees.keys()],
          from_date: from,
          to,
          status,
          remarks,
          only_working_days: onlyWorking,
        },
      }),
    onSuccess: onDone,
  });
  const apiError = mark.error instanceof ApiError ? mark.error : null;
  const names = [...employees.values()];

  if (mark.data) {
    return (
      <div className="space-y-4">
        <p className="text-sm text-slate-700">
          Updated {mark.data.updated} day{mark.data.updated === 1 ? '' : 's'}
          {mark.data.skipped > 0 &&
            `; left ${mark.data.skipped} alone (weekly offs, holidays, leave or not employed)`}
          .
        </p>
        <div className="flex justify-end">
          <Button onClick={onCancel}>Close</Button>
        </div>
      </div>
    );
  }
  return (
    <form
      className="space-y-3"
      onSubmit={(e) => {
        e.preventDefault();
        mark.mutate();
      }}
    >
      <p className="text-sm text-slate-600">
        {names.slice(0, 5).join(', ')}
        {names.length > 5 && ` and ${names.length - 5} more`}
      </p>
      <ErrorMessage error={mark.error} />
      <div className="grid grid-cols-2 gap-3">
        <Field label="From" required error={apiError?.field('from_date')}>
          {(p) => (
            <Input
              {...p}
              type="date"
              required
              max={today}
              value={from}
              onChange={(e) => setFrom(e.target.value)}
            />
          )}
        </Field>
        <Field label="To" required error={apiError?.field('to')}>
          {(p) => (
            <Input
              {...p}
              type="date"
              required
              min={from}
              max={today}
              value={to}
              onChange={(e) => setTo(e.target.value)}
            />
          )}
        </Field>
      </div>
      <Field label="Status" error={apiError?.field('status')}>
        {(p) => (
          <Select {...p} value={status} onChange={(e) => setStatus(e.target.value)}>
            <option value="P">Present</option>
            <option value="HD">Half day</option>
            <option value="A">Absent</option>
            <option value="WO">Weekly off</option>
            <option value="H">Holiday</option>
            <option value="auto">Automatic (undo manual marks)</option>
          </Select>
        )}
      </Field>
      {status !== 'auto' && (
        <label className="flex items-start gap-2 text-sm text-slate-700">
          <input
            type="checkbox"
            className="mt-0.5 size-4"
            checked={onlyWorking}
            onChange={(e) => setOnlyWorking(e.target.checked)}
          />
          Only working days (leave weekly offs, holidays and leave as they are)
        </label>
      )}
      <Field
        label="Reason"
        required={status !== 'auto'}
        hint="Recorded in the audit log"
        error={apiError?.field('remarks')}
      >
        {(p) => (
          <Input
            {...p}
            required={status !== 'auto'}
            maxLength={300}
            placeholder="e.g. Biometric device was down"
            value={remarks}
            onChange={(e) => setRemarks(e.target.value)}
          />
        )}
      </Field>
      <div className="flex justify-end gap-2">
        <Button type="button" variant="secondary" onClick={onCancel}>
          Cancel
        </Button>
        <Button type="submit" loading={mark.isPending}>
          Mark attendance
        </Button>
      </div>
    </form>
  );
}

// ============================================================================ team leave
export function TeamLeavePage() {
  const { can } = useAuth();
  const queryClient = useQueryClient();
  const [status, setStatus] = useState('pending,approved');
  const [month, setMonth] = useState(currentMonth());
  const [page, setPage] = useState(1);
  const from = `${month}-01`;
  const to = `${shiftMonth(month, 1)}-01`;
  const { data, isLoading, error } = useQuery({
    queryKey: ['leave-requests', { status, month, page }],
    queryFn: () =>
      api<Paginated<LeaveRequestRow>>('/leave/requests/', { query: { status, from, to, page } }),
    placeholderData: (prev) => prev,
  });
  const cancel = useMutation({
    mutationFn: (id: string) => api(`/leave/requests/${id}/cancel/`, { method: 'POST' }),
    onSuccess: () => void queryClient.invalidateQueries({ queryKey: ['leave-requests'] }),
  });
  return (
    <>
      <PageHeader
        title="Team leave"
        description="Leave of the people you manage. Approve or reject pending requests under Approvals."
        actions={
          <MonthPicker
            value={month}
            onChange={(m) => {
              setMonth(m);
              setPage(1);
            }}
          />
        }
      />
      <Card>
        <div className="border-b border-slate-200 p-4">
          <Select
            aria-label="Status"
            className="max-w-xs"
            value={status}
            onChange={(e) => {
              setStatus(e.target.value);
              setPage(1);
            }}
          >
            <option value="pending,approved">Pending and approved</option>
            <option value="pending">Pending</option>
            <option value="approved">Approved</option>
            <option value="rejected,cancelled">Rejected or cancelled</option>
          </Select>
        </div>
        <ErrorMessage error={error ?? cancel.error} />
        {isLoading ? (
          <Spinner />
        ) : !data?.results.length ? (
          <EmptyState title="No leave in this month" />
        ) : (
          <>
            <Table>
              <thead className="bg-slate-50">
                <tr>
                  <Th>Employee</Th>
                  <Th>Type</Th>
                  <Th>Dates</Th>
                  <Th>Days</Th>
                  <Th className="hidden lg:table-cell">Reason</Th>
                  <Th>Status</Th>
                  <Th />
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {data.results.map((r) => (
                  <tr key={r.public_id}>
                    <Td>
                      <span className="font-medium">{r.employee.name}</span>{' '}
                      <span className="text-xs text-slate-500">{r.employee.employee_code}</span>
                    </Td>
                    <Td>
                      <span className="inline-flex items-center gap-1.5">
                        <span
                          className="size-2 rounded-full"
                          style={{ background: r.leave_type.color }}
                          aria-hidden
                        />
                        {r.leave_type.code}
                      </span>
                    </Td>
                    <Td>
                      {formatDate(r.from_date)}
                      {r.to_date !== r.from_date && ` – ${formatDate(r.to_date)}`}
                    </Td>
                    <Td>{formatDays(r.days)}</Td>
                    <Td className="hidden max-w-64 truncate lg:table-cell">{r.reason || '—'}</Td>
                    <Td>
                      <Badge tone={statusTone(r.status)}>{r.status}</Badge>
                    </Td>
                    <Td className="text-right">
                      {can('leave.edit') && ['pending', 'approved'].includes(r.status) && (
                        <Button
                          size="sm"
                          variant="ghost"
                          onClick={() => cancel.mutate(r.public_id)}
                        >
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
      </Card>
    </>
  );
}

// ============================================================================ month lock
type Period = {
  public_id: string;
  month: string;
  is_locked: boolean;
  locked_at: string | null;
  locked_by: string | null;
  consumed_by_payroll: boolean;
};
type LockStatus = {
  month: string;
  period: Period | null;
  pending: { leave_requests: number; regularizations: number };
  can_lock: boolean;
};
type Summary = {
  employee: { public_id: string; name: string; employee_code: string };
  employed_days: number;
  present_days: string;
  paid_leave_days: string;
  unpaid_leave_days: string;
  absent_days: string;
  late_marks: number;
  late_deduction_days: string;
  lop_days: string;
  paid_days: string;
  ot_minutes: number;
};

export function AttendanceLockPage() {
  const queryClient = useQueryClient();
  const [month, setMonth] = useState(shiftMonth(currentMonth(), -1));
  const [unlocking, setUnlocking] = useState<Period | null>(null);
  const [reason, setReason] = useState('');
  const status = useQuery({
    queryKey: ['attendance-lock', month],
    queryFn: () => api<LockStatus>('/attendance/periods/status/', { query: { month } }),
  });
  const periods = useQuery({
    queryKey: ['attendance-periods'],
    queryFn: () => api<Paginated<Period>>('/attendance/periods/'),
  });
  const period = status.data?.period;
  const summaries = useQuery({
    queryKey: ['attendance-summaries', period?.public_id],
    queryFn: () => api<Summary[]>(`/attendance/periods/${period?.public_id}/summaries/`),
    enabled: Boolean(period?.is_locked),
  });
  const refresh = () => {
    void queryClient.invalidateQueries({ queryKey: ['attendance-lock'] });
    void queryClient.invalidateQueries({ queryKey: ['attendance-periods'] });
    void queryClient.invalidateQueries({ queryKey: ['attendance-summaries'] });
  };
  const lock = useMutation({
    mutationFn: (force: boolean) =>
      api('/attendance/periods/lock/', { method: 'POST', body: { month, force } }),
    onSuccess: refresh,
  });
  const unlock = useMutation({
    mutationFn: () =>
      api(`/attendance/periods/${unlocking?.public_id}/unlock/`, {
        method: 'POST',
        body: { reason },
      }),
    onSuccess: () => {
      setUnlocking(null);
      setReason('');
      refresh();
    },
  });
  const pending = status.data?.pending;
  const hasPending = Boolean(pending && (pending.leave_requests || pending.regularizations));

  return (
    <>
      <PageHeader
        title="Attendance lock"
        description="Locking a month freezes its attendance and stores paid days, LOP and overtime for payroll."
        actions={<MonthPicker value={month} onChange={setMonth} />}
      />
      <Card className="mb-6 p-4">
        {status.isLoading ? (
          <Spinner />
        ) : (
          <div className="space-y-3">
            <p className="text-sm">
              <strong>{formatMonth(month)}</strong>:{' '}
              {period?.is_locked ? (
                <>
                  <Badge tone="green">locked</Badge> by {period.locked_by ?? 'system'} on{' '}
                  {formatDateTime(period.locked_at)}
                </>
              ) : (
                <Badge tone="amber">open</Badge>
              )}
            </p>
            {!period?.is_locked && pending && (
              <p className={cn('text-sm', hasPending ? 'text-amber-800' : 'text-slate-600')}>
                {pending.leave_requests} pending leave request(s), {pending.regularizations} pending
                regularisation(s) in this month.
                {hasPending && ' Decide them first, or lock anyway (pending items will not count).'}
              </p>
            )}
            <ErrorMessage error={lock.error} />
            {!period?.is_locked && (
              <div className="flex flex-wrap gap-2">
                <Button
                  onClick={() => lock.mutate(false)}
                  loading={lock.isPending && lock.variables === false}
                  disabled={!status.data?.can_lock || hasPending}
                >
                  <Lock className="size-4" aria-hidden /> Lock {formatMonth(month)}
                </Button>
                {hasPending && status.data?.can_lock && (
                  <Button
                    variant="secondary"
                    onClick={() => lock.mutate(true)}
                    loading={lock.isPending && lock.variables === true}
                  >
                    Lock anyway
                  </Button>
                )}
                {!status.data?.can_lock && (
                  <p className="self-center text-sm text-slate-500">
                    Only a month that has ended can be locked.
                  </p>
                )}
              </div>
            )}
            {period?.is_locked && !period.consumed_by_payroll && (
              <Button variant="secondary" onClick={() => setUnlocking(period)}>
                <Unlock className="size-4" aria-hidden /> Unlock
              </Button>
            )}
          </div>
        )}
      </Card>
      {period?.is_locked && (
        <Card className="mb-6">
          <CardHeader title="Summary for payroll" />
          {summaries.isLoading ? (
            <Spinner />
          ) : (
            <Table>
              <thead className="bg-slate-50">
                <tr>
                  <Th>Employee</Th>
                  <Th>Employed</Th>
                  <Th>Present</Th>
                  <Th>Paid leave</Th>
                  <Th>Unpaid</Th>
                  <Th>Absent</Th>
                  <Th>Late (deduction)</Th>
                  <Th>LOP</Th>
                  <Th>Paid days</Th>
                  <Th>OT</Th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {summaries.data?.map((s) => (
                  <tr key={s.employee.public_id}>
                    <Td>
                      {s.employee.name}{' '}
                      <span className="text-xs text-slate-500">{s.employee.employee_code}</span>
                    </Td>
                    <Td>{s.employed_days}</Td>
                    <Td>{formatDays(s.present_days)}</Td>
                    <Td>{formatDays(s.paid_leave_days)}</Td>
                    <Td>{formatDays(s.unpaid_leave_days)}</Td>
                    <Td>{formatDays(s.absent_days)}</Td>
                    <Td>
                      {s.late_marks} ({formatDays(s.late_deduction_days)})
                    </Td>
                    <Td className="font-medium">{formatDays(s.lop_days)}</Td>
                    <Td className="font-medium">{formatDays(s.paid_days)}</Td>
                    <Td>{formatMinutes(s.ot_minutes)}</Td>
                  </tr>
                ))}
              </tbody>
            </Table>
          )}
        </Card>
      )}
      <Card>
        <CardHeader title="All months" />
        <ul className="divide-y divide-slate-100">
          {periods.data?.results.map((p) => (
            <li key={p.public_id} className="flex items-center justify-between px-4 py-2 text-sm">
              <button
                type="button"
                className="text-indigo-700 hover:underline"
                onClick={() => setMonth(p.month)}
              >
                {formatMonth(p.month)}
              </button>
              <Badge tone={p.is_locked ? 'green' : 'amber'}>
                {p.is_locked ? 'locked' : 'open'}
              </Badge>
            </li>
          ))}
        </ul>
      </Card>
      <Dialog
        open={unlocking !== null}
        onClose={() => setUnlocking(null)}
        title={`Unlock ${unlocking ? formatMonth(unlocking.month) : ''}`}
      >
        <form
          className="space-y-3"
          onSubmit={(e) => {
            e.preventDefault();
            unlock.mutate();
          }}
        >
          <p className="text-sm text-slate-600">
            The stored summaries are discarded and the month can be edited again. Lock it again when
            done.
          </p>
          <ErrorMessage error={unlock.error} />
          <Field label="Reason" hint="Recorded in the audit log">
            {(p) => (
              <Input {...p} required value={reason} onChange={(e) => setReason(e.target.value)} />
            )}
          </Field>
          <div className="flex justify-end gap-2">
            <Button type="button" variant="secondary" onClick={() => setUnlocking(null)}>
              Cancel
            </Button>
            <Button type="submit" variant="danger" loading={unlock.isPending}>
              Unlock
            </Button>
          </div>
        </form>
      </Dialog>
    </>
  );
}
