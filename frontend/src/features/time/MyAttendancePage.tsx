import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Clock } from 'lucide-react';
import { useState } from 'react';

import { useAuth } from '@/app/auth';
import {
  Badge,
  Button,
  Card,
  CardHeader,
  DetailList,
  Dialog,
  ErrorMessage,
  Field,
  Input,
  PageHeader,
  Spinner,
  statusTone,
  Table,
  Td,
  Th,
} from '@/components/ui';
import { api, ApiError, type Paginated } from '@/lib/api';
import { cn } from '@/lib/cn';
import { formatDate, formatDays, formatMinutes, formatTime } from '@/lib/format';

import {
  currentMonth,
  MonthPicker,
  StatusLegend,
  statusMeta,
  todayIso,
  WEEKDAYS,
  weekdayIndex,
} from './shared';

export type AttendanceDay = {
  work_date: string;
  status: string;
  shift: string | null;
  first_in: string | null;
  last_out: string | null;
  worked_minutes: number;
  late_minutes: number;
  early_out_minutes: number;
  is_late: boolean;
  ot_minutes: number;
  paid_days: string;
  lop_days: string;
  leave_days: string;
  leave_type: string | null;
  holiday_name: string;
  source: string;
  remarks: string;
  is_locked: boolean;
};

type MyMonth = {
  month: string;
  dates: string[];
  days: AttendanceDay[];
  holidays: Record<string, string>;
  shift: {
    code: string;
    name: string;
    start_time: string;
    end_time: string;
    grace_in_minutes: number;
  };
  totals: { present: string; lop: string; late: number; leave: string };
  today_punches: string[];
  is_locked: boolean;
};

type Regularization = {
  public_id: string;
  work_date: string;
  requested_in: string;
  requested_out: string;
  reason: string;
  status: string;
};

function PunchCard({ punches, onPunched }: { punches: string[]; onPunched: () => void }) {
  const punch = useMutation({
    mutationFn: () => api<{ punched_at: string }>('/me/attendance/punch/', { method: 'POST' }),
    onSuccess: onPunched,
  });
  const next = punches.length % 2 === 0 ? 'Punch in' : 'Punch out';
  return (
    <Card className="p-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <p className="text-sm font-medium text-slate-900">Today</p>
          <p className="text-sm text-slate-600">
            {punches.length ? punches.map((p) => formatTime(p)).join(' · ') : 'No punches yet'}
          </p>
        </div>
        <Button onClick={() => punch.mutate()} loading={punch.isPending}>
          <Clock className="size-4" aria-hidden /> {next}
        </Button>
      </div>
      <ErrorMessage error={punch.error} />
    </Card>
  );
}

function RegularizeDialog({
  day,
  onClose,
}: {
  day: AttendanceDay | { work_date: string } | null;
  onClose: () => void;
}) {
  const queryClient = useQueryClient();
  const [inTime, setIn] = useState('09:30');
  const [outTime, setOut] = useState('18:30');
  const [reason, setReason] = useState('');
  const submit = useMutation({
    mutationFn: () =>
      api('/me/regularizations/', {
        method: 'POST',
        body: { work_date: day?.work_date, in_time: inTime, out_time: outTime, reason },
      }),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['me', 'regularizations'] });
      onClose();
    },
  });
  const err = submit.error instanceof ApiError ? submit.error : null;
  return (
    <Dialog
      open={day !== null}
      onClose={onClose}
      title={`Regularise ${day ? formatDate(day.work_date) : ''}`}
    >
      <form
        className="space-y-3"
        onSubmit={(e) => {
          e.preventDefault();
          submit.mutate();
        }}
      >
        <p className="text-sm text-slate-600">
          Tell your manager the times you actually worked. Once approved, the day is recalculated.
        </p>
        {err && (
          <ErrorMessage
            error={new Error(err.field('work_date') ?? err.field('reason') ?? err.message)}
          />
        )}
        <div className="grid grid-cols-2 gap-3">
          <Field label="In">
            {(p) => (
              <Input
                {...p}
                type="time"
                required
                value={inTime}
                onChange={(e) => setIn(e.target.value)}
              />
            )}
          </Field>
          <Field label="Out" hint="Earlier than In = next day">
            {(p) => (
              <Input
                {...p}
                type="time"
                required
                value={outTime}
                onChange={(e) => setOut(e.target.value)}
              />
            )}
          </Field>
        </div>
        <Field label="Reason">
          {(p) => (
            <Input {...p} required value={reason} onChange={(e) => setReason(e.target.value)} />
          )}
        </Field>
        <div className="flex justify-end gap-2">
          <Button type="button" variant="secondary" onClick={onClose}>
            Cancel
          </Button>
          <Button type="submit" loading={submit.isPending}>
            Send for approval
          </Button>
        </div>
      </form>
    </Dialog>
  );
}

export function MonthCalendar({
  dates,
  days,
  holidays,
  selected,
  onSelect,
}: {
  dates: string[];
  days: AttendanceDay[];
  holidays: Record<string, string>;
  selected?: string | null;
  onSelect?: (date: string) => void;
}) {
  const byDate = new Map(days.map((d) => [d.work_date, d]));
  const lead = dates.length ? weekdayIndex(dates[0]!) : 0;
  const today = todayIso();
  return (
    <div>
      <div
        className="grid grid-cols-7 gap-1 text-center text-xs font-medium text-slate-500"
        aria-hidden
      >
        {WEEKDAYS.map((w) => (
          <div key={w} className="py-1">
            {w}
          </div>
        ))}
      </div>
      <div className="grid grid-cols-7 gap-1">
        {Array.from({ length: lead }).map((_, i) => (
          <div key={`lead-${i}`} />
        ))}
        {dates.map((date) => {
          const recorded = byDate.get(date);
          // Today is still in progress: don't show "absent" before the day is over.
          const inProgress =
            date === today &&
            recorded &&
            !['WO', 'H', 'L', 'LOP'].includes(recorded.status) &&
            recorded.status !== 'P';
          const d = inProgress ? undefined : recorded;
          const meta = statusMeta(d?.status);
          const future = date > today;
          return (
            <button
              key={date}
              type="button"
              onClick={() => onSelect?.(date)}
              aria-pressed={selected === date}
              aria-label={`${formatDate(date)}: ${d ? meta.label : inProgress ? 'in progress' : future ? 'upcoming' : 'no record'}`}
              className={cn(
                'flex min-h-16 flex-col items-start rounded-md border p-1.5 text-left text-xs transition-colors sm:min-h-20',
                d ? meta.cell : 'bg-white text-slate-400',
                selected === date ? 'border-indigo-500 ring-2 ring-indigo-200' : 'border-slate-200',
                date === today && 'font-semibold',
              )}
            >
              <span>{Number(date.slice(8))}</span>
              {d && <span className="mt-auto font-mono text-[11px] font-semibold">{d.status}</span>}
              {inProgress && (
                <span className="mt-auto text-[10px] text-indigo-700">in progress</span>
              )}
              {!d && holidays[date] && (
                <span className="mt-auto truncate text-[10px] text-violet-700">
                  {holidays[date]}
                </span>
              )}
              {d?.is_late && <span className="text-[10px] text-red-700">late</span>}
            </button>
          );
        })}
      </div>
    </div>
  );
}

export function MyAttendancePage() {
  const { can } = useAuth();
  const queryClient = useQueryClient();
  const [month, setMonth] = useState(currentMonth());
  const [selected, setSelected] = useState<string | null>(null);
  const [regularize, setRegularize] = useState<{ work_date: string } | null>(null);
  const { data, isLoading, error } = useQuery({
    queryKey: ['me', 'attendance', month],
    queryFn: () => api<MyMonth>('/me/attendance/', { query: { month } }),
  });
  const regs = useQuery({
    queryKey: ['me', 'regularizations'],
    queryFn: () => api<Paginated<Regularization>>('/me/regularizations/'),
  });
  const cancel = useMutation({
    mutationFn: (id: string) => api(`/me/regularizations/${id}/cancel/`, { method: 'POST' }),
    onSuccess: () => void queryClient.invalidateQueries({ queryKey: ['me', 'regularizations'] }),
  });
  const day = data?.days.find((d) => d.work_date === selected);
  const isCurrent = month === currentMonth();

  return (
    <>
      <PageHeader
        title="My attendance"
        actions={
          <MonthPicker
            value={month}
            onChange={(m) => {
              setMonth(m);
              setSelected(null);
            }}
          />
        }
      />
      {isLoading ? (
        <Spinner />
      ) : error || !data ? (
        <ErrorMessage error={error} />
      ) : (
        <div className="grid gap-6 lg:grid-cols-[1fr_320px]">
          <div className="space-y-4">
            {isCurrent && can('attendance.create') && (
              <PunchCard
                punches={data.today_punches}
                onPunched={() =>
                  void queryClient.invalidateQueries({ queryKey: ['me', 'attendance'] })
                }
              />
            )}
            <Card className="p-3 sm:p-4">
              {data.is_locked && (
                <p className="mb-2 text-xs text-slate-500">This month is locked for payroll.</p>
              )}
              <MonthCalendar
                dates={data.dates}
                days={data.days}
                holidays={data.holidays}
                selected={selected}
                onSelect={setSelected}
              />
              <StatusLegend className="mt-3" />
            </Card>
          </div>
          <div className="space-y-4">
            <Card>
              <CardHeader title="This month" />
              <DetailList
                items={[
                  ['Present days', formatDays(data.totals.present)],
                  ['Leave days', formatDays(data.totals.leave)],
                  ['Loss of pay', formatDays(data.totals.lop)],
                  ['Late marks', data.totals.late],
                  [
                    'Shift',
                    `${data.shift.name} ${data.shift.start_time.slice(0, 5)}–${data.shift.end_time.slice(0, 5)}`,
                  ],
                ]}
              />
            </Card>
            {selected && (
              <Card>
                <CardHeader title={formatDate(selected)} />
                {day ? (
                  <DetailList
                    items={[
                      [
                        'Status',
                        statusMeta(day.status).label +
                          (day.leave_type ? ` (${day.leave_type})` : ''),
                      ],
                      ['In', formatTime(day.first_in)],
                      ['Out', formatTime(day.last_out)],
                      ['Worked', formatMinutes(day.worked_minutes)],
                      ['Late by', day.late_minutes ? `${day.late_minutes} min` : '—'],
                      ['Overtime', formatMinutes(day.ot_minutes)],
                      [
                        'Note',
                        day.holiday_name ||
                          day.remarks ||
                          (day.source !== 'computed' ? day.source : '—'),
                      ],
                    ]}
                  />
                ) : (
                  <p className="p-4 text-sm text-slate-500">
                    {data.holidays[selected] ?? 'No attendance recorded.'}
                  </p>
                )}
                {selected <= todayIso() &&
                  !data.is_locked &&
                  (!day || ['A', 'HD'].includes(day.status)) && (
                    <div className="px-4 pb-4">
                      <Button
                        size="sm"
                        variant="secondary"
                        onClick={() => setRegularize({ work_date: selected })}
                      >
                        Regularise this day
                      </Button>
                    </div>
                  )}
              </Card>
            )}
          </div>
        </div>
      )}
      <Card className="mt-6">
        <CardHeader title="My regularisation requests" />
        {regs.data?.results.length ? (
          <Table>
            <thead className="bg-slate-50">
              <tr>
                <Th>Date</Th>
                <Th>In – out</Th>
                <Th className="hidden sm:table-cell">Reason</Th>
                <Th>Status</Th>
                <Th />
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {regs.data.results.map((r) => (
                <tr key={r.public_id}>
                  <Td>{formatDate(r.work_date)}</Td>
                  <Td>
                    {formatTime(r.requested_in)} – {formatTime(r.requested_out)}
                  </Td>
                  <Td className="hidden max-w-64 truncate sm:table-cell">{r.reason}</Td>
                  <Td>
                    <Badge tone={statusTone(r.status)}>{r.status}</Badge>
                  </Td>
                  <Td className="text-right">
                    {r.status === 'pending' && (
                      <Button size="sm" variant="ghost" onClick={() => cancel.mutate(r.public_id)}>
                        Cancel
                      </Button>
                    )}
                  </Td>
                </tr>
              ))}
            </tbody>
          </Table>
        ) : (
          <p className="p-4 text-sm text-slate-500">
            None yet. Select a day in the calendar to regularise it.
          </p>
        )}
      </Card>
      <RegularizeDialog day={regularize} onClose={() => setRegularize(null)} />
    </>
  );
}
