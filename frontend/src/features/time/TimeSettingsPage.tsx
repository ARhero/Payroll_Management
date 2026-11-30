import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Copy, Plus, Trash2 } from 'lucide-react';
import { useState } from 'react';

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
  Table,
  Tabs,
  Td,
  Th,
} from '@/components/ui';
import { api, ApiError } from '@/lib/api';
import { formatDate, formatDateTime } from '@/lib/format';
import type { Ref } from '@/lib/types';

import { EmployeePicker } from '../employees/EmployeePicker';
import { useMasters } from '../employees/hooks';
import { WEEKDAYS } from './shared';

type Shift = {
  public_id: string;
  code: string;
  name: string;
  start_time: string;
  end_time: string;
  crosses_midnight: boolean;
  break_minutes: number;
  grace_in_minutes: number;
  grace_out_minutes: number;
  half_day_min_minutes: number;
  full_day_min_minutes: number;
  late_marks_per_half_day: number;
  ot_eligible: boolean;
  ot_after_minutes: number;
  is_default: boolean;
  is_active: boolean;
};
type Rule = { weekday: number; weeks: 'all' | number[] };
type Policy = { public_id: string; name: string; rules: Rule[]; is_default: boolean };
type Calendar = {
  public_id: string;
  name: string;
  year: number;
  branches: string[];
  holidays: { date: string; name: string; is_optional: boolean }[];
};
type Device = {
  public_id: string;
  name: string;
  serial_number: string;
  branch: string;
  branch_name: string;
  key_prefix: string;
  is_active: boolean;
  last_seen_at: string | null;
};

function fieldError(error: unknown, name: string) {
  return error instanceof ApiError ? error.field(name) : undefined;
}

// ---------------------------------------------------------------------------- shifts
const SHIFT_NUMBERS: [keyof Shift, string, string][] = [
  ['break_minutes', 'Break (min)', 'Deducted from full-day spans'],
  ['grace_in_minutes', 'Grace in (min)', 'Late after this'],
  ['grace_out_minutes', 'Grace out (min)', 'Early-out after this'],
  ['half_day_min_minutes', 'Half day from (min)', 'Less = absent'],
  ['full_day_min_minutes', 'Full day from (min)', 'Less = half day'],
  ['late_marks_per_half_day', 'Late marks per ½ day LOP', '0 = no deduction'],
  ['ot_after_minutes', 'OT after (min)', 'Extra time before OT counts'],
];

function ShiftsTab() {
  const queryClient = useQueryClient();
  const [editing, setEditing] = useState<Shift | 'new' | null>(null);
  const { data, isLoading } = useQuery({
    queryKey: ['shifts'],
    queryFn: () => api<Shift[]>('/attendance/shifts/'),
  });
  const save = useMutation({
    mutationFn: (body: Record<string, unknown>) =>
      editing && editing !== 'new'
        ? api(`/attendance/shifts/${editing.public_id}/`, { method: 'PATCH', body })
        : api('/attendance/shifts/', { method: 'POST', body }),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['shifts'] });
      setEditing(null);
    },
  });
  const current = editing && editing !== 'new' ? editing : null;
  return (
    <Card>
      <CardHeader
        title="Shifts"
        actions={
          <Button size="sm" onClick={() => setEditing('new')}>
            <Plus className="size-4" aria-hidden /> Add shift
          </Button>
        }
      />
      {isLoading ? (
        <Spinner />
      ) : (
        <Table>
          <thead className="bg-slate-50">
            <tr>
              <Th>Code</Th>
              <Th>Name</Th>
              <Th>Timing</Th>
              <Th className="hidden md:table-cell">Grace</Th>
              <Th className="hidden md:table-cell">Half / full day</Th>
              <Th>OT</Th>
              <Th />
            </tr>
          </thead>
          <tbody className="divide-y divide-slate-100">
            {data?.map((s) => (
              <tr key={s.public_id}>
                <Td className="font-mono">{s.code}</Td>
                <Td>
                  {s.name} {s.is_default && <Badge tone="blue">default</Badge>}
                </Td>
                <Td>
                  {s.start_time.slice(0, 5)}–{s.end_time.slice(0, 5)}
                  {s.crosses_midnight && <span className="text-xs text-slate-500"> (+1 day)</span>}
                </Td>
                <Td className="hidden md:table-cell">{s.grace_in_minutes} min</Td>
                <Td className="hidden md:table-cell">
                  {s.half_day_min_minutes / 60}h / {s.full_day_min_minutes / 60}h
                </Td>
                <Td>{s.ot_eligible ? 'Yes' : 'No'}</Td>
                <Td className="text-right">
                  <Button size="sm" variant="ghost" onClick={() => setEditing(s)}>
                    Edit
                  </Button>
                </Td>
              </tr>
            ))}
          </tbody>
        </Table>
      )}
      <Dialog
        open={editing !== null}
        onClose={() => setEditing(null)}
        title={current ? `Edit ${current.code}` : 'Add shift'}
        wide
      >
        <form
          className="grid gap-3 sm:grid-cols-3"
          onSubmit={(e) => {
            e.preventDefault();
            const d = Object.fromEntries(new FormData(e.currentTarget).entries()) as Record<
              string,
              string
            >;
            const body: Record<string, unknown> = {
              code: d.code,
              name: d.name,
              start_time: d.start_time,
              end_time: d.end_time,
              ot_eligible: d.ot_eligible === 'on',
              is_default: d.is_default === 'on',
            };
            for (const [k] of SHIFT_NUMBERS) body[k] = Number(d[k] ?? 0);
            save.mutate(body);
          }}
        >
          {save.error &&
            !(save.error instanceof ApiError && Object.keys(save.error.fields).length) && (
              <div className="sm:col-span-3">
                <ErrorMessage error={save.error} />
              </div>
            )}
          <Field label="Code" error={fieldError(save.error, 'code')}>
            {(p) => <Input {...p} name="code" required defaultValue={current?.code} />}
          </Field>
          <Field label="Name" className="sm:col-span-2">
            {(p) => <Input {...p} name="name" required defaultValue={current?.name} />}
          </Field>
          <Field label="Start">
            {(p) => (
              <Input
                {...p}
                name="start_time"
                type="time"
                required
                defaultValue={current?.start_time.slice(0, 5) ?? '09:30'}
              />
            )}
          </Field>
          <Field label="End" hint="Earlier than start = night shift">
            {(p) => (
              <Input
                {...p}
                name="end_time"
                type="time"
                required
                defaultValue={current?.end_time.slice(0, 5) ?? '18:30'}
              />
            )}
          </Field>
          <div />
          {SHIFT_NUMBERS.map(([key, label, hint]) => (
            <Field key={key} label={label} hint={hint} error={fieldError(save.error, key)}>
              {(p) => (
                <Input
                  {...p}
                  name={key}
                  type="number"
                  min={0}
                  defaultValue={
                    current
                      ? Number(current[key])
                      : key === 'half_day_min_minutes'
                        ? 240
                        : key === 'full_day_min_minutes'
                          ? 480
                          : 0
                  }
                />
              )}
            </Field>
          ))}
          <label className="flex items-center gap-2 text-sm">
            <input
              type="checkbox"
              name="ot_eligible"
              defaultChecked={current?.ot_eligible}
              className="size-4"
            />{' '}
            Overtime eligible
          </label>
          <label className="flex items-center gap-2 text-sm">
            <input
              type="checkbox"
              name="is_default"
              defaultChecked={current?.is_default}
              className="size-4"
            />{' '}
            Default shift
          </label>
          <div className="flex justify-end gap-2 sm:col-span-3">
            <Button type="button" variant="secondary" onClick={() => setEditing(null)}>
              Cancel
            </Button>
            <Button type="submit" loading={save.isPending}>
              Save
            </Button>
          </div>
        </form>
      </Dialog>
    </Card>
  );
}

// ---------------------------------------------------------------------------- weekly offs
function describeRules(rules: Rule[]) {
  return rules
    .map(
      (r) =>
        `${WEEKDAYS[r.weekday]}${r.weeks === 'all' ? ' (every)' : ` (${r.weeks.map((w) => ['1st', '2nd', '3rd', '4th', '5th'][w - 1]).join(', ')})`}`,
    )
    .join(' · ');
}

function WeeklyOffTab() {
  const queryClient = useQueryClient();
  const [editing, setEditing] = useState<Policy | 'new' | null>(null);
  const [rules, setRules] = useState<Rule[]>([]);
  const { data, isLoading } = useQuery({
    queryKey: ['weekly-offs'],
    queryFn: () => api<Policy[]>('/attendance/weekly-off-policies/'),
  });
  const save = useMutation({
    mutationFn: (body: Record<string, unknown>) =>
      editing && editing !== 'new'
        ? api(`/attendance/weekly-off-policies/${editing.public_id}/`, { method: 'PATCH', body })
        : api('/attendance/weekly-off-policies/', { method: 'POST', body }),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['weekly-offs'] });
      setEditing(null);
    },
  });
  const open = (p: Policy | 'new') => {
    setRules(p === 'new' ? [{ weekday: 6, weeks: 'all' }] : p.rules);
    setEditing(p);
  };
  const toggleWeek = (i: number, week: number) =>
    setRules(
      rules.map((r, j) => {
        if (j !== i) return r;
        const weeks = r.weeks === 'all' ? [1, 2, 3, 4, 5] : r.weeks;
        const next = weeks.includes(week)
          ? weeks.filter((w) => w !== week)
          : [...weeks, week].sort();
        return { ...r, weeks: next.length === 5 ? 'all' : next };
      }),
    );
  const current = editing && editing !== 'new' ? editing : null;
  return (
    <Card>
      <CardHeader
        title="Weekly-off policies"
        actions={
          <Button size="sm" onClick={() => open('new')}>
            <Plus className="size-4" aria-hidden /> Add policy
          </Button>
        }
      />
      {isLoading ? (
        <Spinner />
      ) : (
        <ul className="divide-y divide-slate-100">
          {data?.map((p) => (
            <li
              key={p.public_id}
              className="flex flex-wrap items-center justify-between gap-2 px-4 py-3 text-sm"
            >
              <div>
                <p className="font-medium">
                  {p.name} {p.is_default && <Badge tone="blue">default</Badge>}
                </p>
                <p className="text-slate-500">{describeRules(p.rules)}</p>
              </div>
              <Button size="sm" variant="ghost" onClick={() => open(p)}>
                Edit
              </Button>
            </li>
          ))}
        </ul>
      )}
      <Dialog
        open={editing !== null}
        onClose={() => setEditing(null)}
        title={current ? 'Edit policy' : 'Add policy'}
      >
        <form
          className="space-y-3"
          onSubmit={(e) => {
            e.preventDefault();
            const d = Object.fromEntries(new FormData(e.currentTarget).entries()) as Record<
              string,
              string
            >;
            save.mutate({ name: d.name, is_default: d.is_default === 'on', rules });
          }}
        >
          <ErrorMessage error={save.error} />
          <Field label="Name">
            {(p) => <Input {...p} name="name" required defaultValue={current?.name} />}
          </Field>
          {rules.map((r, i) => (
            <fieldset key={i} className="rounded-md border border-slate-200 p-3">
              <legend className="sr-only">Rule {i + 1}</legend>
              <div className="flex items-center gap-2">
                <Select
                  aria-label="Weekday"
                  value={r.weekday}
                  onChange={(e) =>
                    setRules(
                      rules.map((x, j) =>
                        j === i ? { ...x, weekday: Number(e.target.value) } : x,
                      ),
                    )
                  }
                >
                  {WEEKDAYS.map((w, idx) => (
                    <option key={w} value={idx}>
                      {w}
                    </option>
                  ))}
                </Select>
                <Button
                  type="button"
                  size="sm"
                  variant="ghost"
                  aria-label="Remove rule"
                  onClick={() => setRules(rules.filter((_, j) => j !== i))}
                >
                  <Trash2 className="size-4" />
                </Button>
              </div>
              <div className="mt-2 flex flex-wrap gap-3 text-sm">
                {[1, 2, 3, 4, 5].map((w) => (
                  <label key={w} className="flex items-center gap-1">
                    <input
                      type="checkbox"
                      className="size-4"
                      checked={r.weeks === 'all' || r.weeks.includes(w)}
                      onChange={() => toggleWeek(i, w)}
                    />
                    {['1st', '2nd', '3rd', '4th', '5th'][w - 1]}
                  </label>
                ))}
              </div>
            </fieldset>
          ))}
          <Button
            type="button"
            size="sm"
            variant="secondary"
            onClick={() => setRules([...rules, { weekday: 5, weeks: [2, 4] }])}
          >
            Add a day
          </Button>
          <label className="flex items-center gap-2 text-sm">
            <input
              type="checkbox"
              name="is_default"
              defaultChecked={current?.is_default}
              className="size-4"
            />{' '}
            Default for employees without an assignment
          </label>
          <div className="flex justify-end gap-2">
            <Button type="button" variant="secondary" onClick={() => setEditing(null)}>
              Cancel
            </Button>
            <Button type="submit" loading={save.isPending}>
              Save
            </Button>
          </div>
        </form>
      </Dialog>
    </Card>
  );
}

// ---------------------------------------------------------------------------- holidays
function HolidaysTab() {
  const queryClient = useQueryClient();
  const masters = useMasters();
  const [year, setYear] = useState(new Date().getFullYear());
  const [editing, setEditing] = useState<Calendar | null>(null);
  const { data, isLoading } = useQuery({
    queryKey: ['holiday-calendars', year],
    queryFn: () => api<Calendar[]>('/attendance/holiday-calendars/', { query: { year } }),
  });
  const save = useMutation({
    mutationFn: (c: Calendar) =>
      c.public_id
        ? api(`/attendance/holiday-calendars/${c.public_id}/`, { method: 'PUT', body: c })
        : api('/attendance/holiday-calendars/', { method: 'POST', body: c }),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['holiday-calendars'] });
      setEditing(null);
    },
  });
  const branchName = (id: string) => masters.branches.find((b) => b.public_id === id)?.name ?? id;
  return (
    <Card>
      <CardHeader
        title="Holiday calendars"
        actions={
          <>
            <Input
              type="number"
              aria-label="Year"
              className="h-8 w-24"
              value={year}
              onChange={(e) => setYear(Number(e.target.value))}
            />
            <Button
              size="sm"
              onClick={() =>
                setEditing({ public_id: '', name: '', year, branches: [], holidays: [] })
              }
            >
              <Plus className="size-4" aria-hidden /> Add calendar
            </Button>
          </>
        }
      />
      <p className="px-4 pt-3 text-xs text-amber-800">
        Verify holiday dates against the official state notification each year.
      </p>
      {isLoading ? (
        <Spinner />
      ) : !data?.length ? (
        <EmptyState title={`No calendars for ${year}`} />
      ) : (
        <div className="grid gap-4 p-4 md:grid-cols-2">
          {data.map((c) => (
            <section key={c.public_id} className="rounded-md border border-slate-200">
              <div className="flex items-center justify-between border-b border-slate-200 px-3 py-2">
                <div>
                  <p className="font-medium">{c.name}</p>
                  <p className="text-xs text-slate-500">
                    {c.branches.length ? c.branches.map(branchName).join(', ') : 'All branches'}
                  </p>
                </div>
                <Button size="sm" variant="ghost" onClick={() => setEditing(c)}>
                  Edit
                </Button>
              </div>
              <ul className="divide-y divide-slate-100 text-sm">
                {c.holidays.map((h) => (
                  <li key={h.date} className="flex justify-between px-3 py-1.5">
                    <span>
                      {h.name} {h.is_optional && <Badge tone="amber">optional</Badge>}
                    </span>
                    <span className="text-slate-600">{formatDate(h.date)}</span>
                  </li>
                ))}
              </ul>
            </section>
          ))}
        </div>
      )}
      {editing && (
        <Dialog
          open
          onClose={() => setEditing(null)}
          title={editing.public_id ? `Edit ${editing.name}` : 'Add calendar'}
          wide
        >
          <form
            className="space-y-3"
            onSubmit={(e) => {
              e.preventDefault();
              save.mutate(editing);
            }}
          >
            <ErrorMessage error={save.error} />
            <div className="grid gap-3 sm:grid-cols-2">
              <Field label="Name">
                {(p) => (
                  <Input
                    {...p}
                    required
                    value={editing.name}
                    onChange={(e) => setEditing({ ...editing, name: e.target.value })}
                  />
                )}
              </Field>
              <Field label="Year">
                {(p) => (
                  <Input
                    {...p}
                    type="number"
                    required
                    value={editing.year}
                    onChange={(e) => setEditing({ ...editing, year: Number(e.target.value) })}
                  />
                )}
              </Field>
            </div>
            <fieldset>
              <legend className="text-sm font-medium text-slate-700">Applies to</legend>
              <p className="text-xs text-slate-500">No branch selected = all branches.</p>
              <div className="mt-1 flex flex-wrap gap-3 text-sm">
                {masters.branches.map((b) => (
                  <label key={b.public_id} className="flex items-center gap-1.5">
                    <input
                      type="checkbox"
                      className="size-4"
                      checked={editing.branches.includes(b.public_id)}
                      onChange={(e) =>
                        setEditing({
                          ...editing,
                          branches: e.target.checked
                            ? [...editing.branches, b.public_id]
                            : editing.branches.filter((x) => x !== b.public_id),
                        })
                      }
                    />
                    {b.name} ({b.state})
                  </label>
                ))}
              </div>
            </fieldset>
            <div className="space-y-2">
              {editing.holidays.map((h, i) => (
                <div key={i} className="grid grid-cols-[9rem_1fr_auto_auto] items-center gap-2">
                  <Input
                    type="date"
                    aria-label="Date"
                    required
                    value={h.date}
                    onChange={(e) =>
                      setEditing({
                        ...editing,
                        holidays: editing.holidays.map((x, j) =>
                          j === i ? { ...x, date: e.target.value } : x,
                        ),
                      })
                    }
                  />
                  <Input
                    aria-label="Holiday name"
                    required
                    value={h.name}
                    onChange={(e) =>
                      setEditing({
                        ...editing,
                        holidays: editing.holidays.map((x, j) =>
                          j === i ? { ...x, name: e.target.value } : x,
                        ),
                      })
                    }
                  />
                  <label className="flex items-center gap-1 text-xs">
                    <input
                      type="checkbox"
                      className="size-4"
                      checked={h.is_optional}
                      onChange={(e) =>
                        setEditing({
                          ...editing,
                          holidays: editing.holidays.map((x, j) =>
                            j === i ? { ...x, is_optional: e.target.checked } : x,
                          ),
                        })
                      }
                    />{' '}
                    optional
                  </label>
                  <Button
                    type="button"
                    size="sm"
                    variant="ghost"
                    aria-label="Remove holiday"
                    onClick={() =>
                      setEditing({
                        ...editing,
                        holidays: editing.holidays.filter((_, j) => j !== i),
                      })
                    }
                  >
                    <Trash2 className="size-4" />
                  </Button>
                </div>
              ))}
              <Button
                type="button"
                size="sm"
                variant="secondary"
                onClick={() =>
                  setEditing({
                    ...editing,
                    holidays: [
                      ...editing.holidays,
                      { date: `${editing.year}-01-01`, name: '', is_optional: false },
                    ],
                  })
                }
              >
                Add holiday
              </Button>
            </div>
            <div className="flex justify-end gap-2">
              <Button type="button" variant="secondary" onClick={() => setEditing(null)}>
                Cancel
              </Button>
              <Button type="submit" loading={save.isPending}>
                Save calendar
              </Button>
            </div>
          </form>
        </Dialog>
      )}
    </Card>
  );
}

// ---------------------------------------------------------------------------- devices
function DevicesTab() {
  const queryClient = useQueryClient();
  const masters = useMasters();
  const [adding, setAdding] = useState(false);
  const [key, setKey] = useState<{ name: string; key: string } | null>(null);
  const { data, isLoading } = useQuery({
    queryKey: ['devices'],
    queryFn: () => api<Device[]>('/attendance/devices/'),
  });
  const add = useMutation({
    mutationFn: (body: Record<string, unknown>) =>
      api<Device & { api_key: string }>('/attendance/devices/', { method: 'POST', body }),
    onSuccess: (d) => {
      void queryClient.invalidateQueries({ queryKey: ['devices'] });
      setAdding(false);
      setKey({ name: d.name, key: d.api_key });
    },
  });
  const rotate = useMutation({
    mutationFn: (d: Device) =>
      api<{ api_key: string }>(`/attendance/devices/${d.public_id}/rotate-key/`, {
        method: 'POST',
      }).then((r) => ({ name: d.name, key: r.api_key })),
    onSuccess: (r) => {
      void queryClient.invalidateQueries({ queryKey: ['devices'] });
      setKey(r);
    },
  });
  return (
    <Card>
      <CardHeader
        title="Biometric devices"
        actions={
          <Button size="sm" onClick={() => setAdding(true)}>
            <Plus className="size-4" aria-hidden /> Add device
          </Button>
        }
      />
      <p className="px-4 pt-3 text-sm text-slate-600">
        Devices send punches to{' '}
        <code className="rounded bg-slate-100 px-1">POST /api/v1/attendance/device/punches/</code>{' '}
        with header <code className="rounded bg-slate-100 px-1">X-Device-Key</code>.
      </p>
      {isLoading ? (
        <Spinner />
      ) : !data?.length ? (
        <EmptyState title="No devices yet" />
      ) : (
        <Table>
          <thead className="bg-slate-50">
            <tr>
              <Th>Name</Th>
              <Th>Branch</Th>
              <Th>Key</Th>
              <Th>Last seen</Th>
              <Th />
            </tr>
          </thead>
          <tbody className="divide-y divide-slate-100">
            {data.map((d) => (
              <tr key={d.public_id}>
                <Td>
                  {d.name} {!d.is_active && <Badge>inactive</Badge>}
                </Td>
                <Td>{d.branch_name}</Td>
                <Td className="font-mono text-xs">dev_{d.key_prefix}…</Td>
                <Td>{d.last_seen_at ? formatDateTime(d.last_seen_at) : 'never'}</Td>
                <Td className="text-right">
                  <Button size="sm" variant="ghost" onClick={() => rotate.mutate(d)}>
                    New key
                  </Button>
                </Td>
              </tr>
            ))}
          </tbody>
        </Table>
      )}
      <Dialog open={adding} onClose={() => setAdding(false)} title="Add device">
        <form
          className="space-y-3"
          onSubmit={(e) => {
            e.preventDefault();
            add.mutate(Object.fromEntries(new FormData(e.currentTarget).entries()));
          }}
        >
          <ErrorMessage error={add.error} />
          <Field label="Name">{(p) => <Input {...p} name="name" required />}</Field>
          <Field label="Serial number">{(p) => <Input {...p} name="serial_number" />}</Field>
          <Field label="Branch">
            {(p) => (
              <Select {...p} name="branch" required>
                {masters.branches.map((b) => (
                  <option key={b.public_id} value={b.public_id}>
                    {b.name}
                  </option>
                ))}
              </Select>
            )}
          </Field>
          <div className="flex justify-end gap-2">
            <Button type="button" variant="secondary" onClick={() => setAdding(false)}>
              Cancel
            </Button>
            <Button type="submit" loading={add.isPending}>
              Create
            </Button>
          </div>
        </form>
      </Dialog>
      <Dialog open={key !== null} onClose={() => setKey(null)} title={`Key for ${key?.name ?? ''}`}>
        <p className="text-sm text-slate-700">
          Copy this key into the device now. It is shown only once; if it is lost, create a new key.
        </p>
        <div className="mt-3 flex items-center gap-2">
          <code className="block flex-1 break-all rounded bg-slate-100 p-2 text-xs">
            {key?.key}
          </code>
          <Button
            size="sm"
            variant="secondary"
            onClick={() => void navigator.clipboard?.writeText(key?.key ?? '')}
            aria-label="Copy key"
          >
            <Copy className="size-4" />
          </Button>
        </div>
      </Dialog>
    </Card>
  );
}

// ---------------------------------------------------------------------------- assignment
function AssignTab() {
  const queryClient = useQueryClient();
  const shifts = useQuery({
    queryKey: ['shifts'],
    queryFn: () => api<Shift[]>('/attendance/shifts/'),
  });
  const policies = useQuery({
    queryKey: ['weekly-offs'],
    queryFn: () => api<Policy[]>('/attendance/weekly-off-policies/'),
  });
  const current = useQuery({
    queryKey: ['shift-assignments'],
    queryFn: () =>
      api<{
        results: {
          public_id: string;
          employee: { name: string; employee_code: string };
          shift: string;
          weekly_off_policy: string;
          effective_from: string;
          effective_to: string | null;
        }[];
      }>('/attendance/shift-assignments/', { query: { current: true } }),
  });
  const [people, setPeople] = useState<Ref[]>([]);
  const [picker, setPicker] = useState<Ref | null>(null);
  const [done, setDone] = useState<number | null>(null);
  const assign = useMutation({
    mutationFn: (body: Record<string, unknown>) =>
      api<{ assigned: number }>('/attendance/shift-assignments/assign/', { method: 'POST', body }),
    onSuccess: (r) => {
      setDone(r.assigned);
      setPeople([]);
      void queryClient.invalidateQueries({ queryKey: ['shift-assignments'] });
    },
  });
  return (
    <div className="space-y-6">
      <Card>
        <CardHeader title="Assign a shift" />
        <form
          className="grid gap-3 p-4 sm:grid-cols-3"
          onSubmit={(e) => {
            e.preventDefault();
            const d = Object.fromEntries(new FormData(e.currentTarget).entries());
            assign.mutate({ ...d, employees: people.map((p) => p.public_id) });
          }}
        >
          <Field label="Shift">
            {(p) => (
              <Select {...p} name="shift" required>
                {shifts.data?.map((s) => (
                  <option key={s.public_id} value={s.public_id}>
                    {s.code} {s.name}
                  </option>
                ))}
              </Select>
            )}
          </Field>
          <Field label="Weekly offs">
            {(p) => (
              <Select {...p} name="weekly_off_policy" required>
                {policies.data?.map((s) => (
                  <option key={s.public_id} value={s.public_id}>
                    {s.name}
                  </option>
                ))}
              </Select>
            )}
          </Field>
          <Field label="From date">
            {(p) => <Input {...p} name="effective_from" type="date" required />}
          </Field>
          <Field label="Add employees" className="sm:col-span-2">
            {(p) => (
              <EmployeePicker
                {...p}
                value={picker}
                onChange={(v) => {
                  if (v && !people.some((x) => x.public_id === v.public_id))
                    setPeople([...people, v]);
                  setPicker(null);
                }}
              />
            )}
          </Field>
          <div className="flex items-end">
            <Button type="submit" disabled={!people.length} loading={assign.isPending}>
              Assign to {people.length}
            </Button>
          </div>
          {people.length > 0 && (
            <ul className="flex flex-wrap gap-2 sm:col-span-3">
              {people.map((p) => (
                <li
                  key={p.public_id}
                  className="flex items-center gap-1 rounded-full bg-slate-100 px-2 py-0.5 text-sm"
                >
                  {p.name}
                  <button
                    type="button"
                    aria-label={`Remove ${p.name}`}
                    className="text-slate-500 hover:text-red-700"
                    onClick={() => setPeople(people.filter((x) => x.public_id !== p.public_id))}
                  >
                    ×
                  </button>
                </li>
              ))}
            </ul>
          )}
          <div className="sm:col-span-3">
            <ErrorMessage error={assign.error} />
            {done !== null && (
              <p className="text-sm text-emerald-700">
                Assigned to {done} employee(s); their days from that date were recalculated.
              </p>
            )}
          </div>
        </form>
      </Card>
      <Card>
        <CardHeader title="Current assignments" />
        {!current.data?.results.length ? (
          <EmptyState title="Everyone uses the default shift" />
        ) : (
          <Table>
            <thead className="bg-slate-50">
              <tr>
                <Th>Employee</Th>
                <Th>Shift</Th>
                <Th>Weekly offs</Th>
                <Th>Since</Th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {current.data.results.map((a) => (
                <tr key={a.public_id}>
                  <Td>
                    {a.employee.name}{' '}
                    <span className="text-xs text-slate-500">{a.employee.employee_code}</span>
                  </Td>
                  <Td className="font-mono">{a.shift}</Td>
                  <Td>{a.weekly_off_policy}</Td>
                  <Td>{formatDate(a.effective_from)}</Td>
                </tr>
              ))}
            </tbody>
          </Table>
        )}
      </Card>
    </div>
  );
}

type Tab = 'shifts' | 'weekly' | 'holidays' | 'assign' | 'devices';

export function TimeSettingsPage() {
  const [tab, setTab] = useState<Tab>('shifts');
  return (
    <>
      <PageHeader
        title="Time & attendance settings"
        description="Shifts, weekly offs, holidays, shift assignment and biometric devices."
      />
      <Tabs<Tab>
        value={tab}
        onChange={setTab}
        tabs={[
          { value: 'shifts', label: 'Shifts' },
          { value: 'weekly', label: 'Weekly offs' },
          { value: 'holidays', label: 'Holidays' },
          { value: 'assign', label: 'Shift assignment' },
          { value: 'devices', label: 'Devices' },
        ]}
      />
      {tab === 'shifts' && <ShiftsTab />}
      {tab === 'weekly' && <WeeklyOffTab />}
      {tab === 'holidays' && <HolidaysTab />}
      {tab === 'assign' && <AssignTab />}
      {tab === 'devices' && <DevicesTab />}
    </>
  );
}
