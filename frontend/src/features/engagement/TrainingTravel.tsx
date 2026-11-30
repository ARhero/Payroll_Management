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
  Select,
  Spinner,
  statusTone,
  Table,
  Td,
  Textarea,
  Th,
} from '@/components/ui';
import { api, type Paginated } from '@/lib/api';
import { formatDate, formatDateTime, formatINR } from '@/lib/format';
import type { Ref } from '@/lib/types';

import { EmployeePicker } from '../employees/EmployeePicker';
import { todayIso } from '../time/shared';
import { openUrl } from './AssetsPolicies';

// ---------------------------------------------------------------------------- training
type Program = {
  public_id: string;
  title: string;
  description: string;
  category: string;
  mode: string;
  duration_hours: string;
  is_mandatory: boolean;
  self_enrol: boolean;
  is_active: boolean;
};
type Session = {
  public_id: string;
  program: { public_id: string; title: string; self_enrol: boolean };
  starts_at: string;
  ends_at: string;
  location: string;
  trainer: string;
  capacity: number;
  status: string;
  seats_taken: number;
  enrollments?: {
    id: number;
    employee: { public_id: string; name: string; employee_code: string };
    status: string;
    rating: number | null;
    feedback: string;
  }[];
};

export function TrainingAdminPage() {
  const { can } = useAuth();
  const queryClient = useQueryClient();
  const [dialog, setDialog] = useState<'program' | 'session' | null>(null);
  const [selected, setSelected] = useState<string | null>(null);
  const programs = useQuery({
    queryKey: ['training-programs'],
    queryFn: () => api<Program[]>('/training/programs/'),
  });
  const sessions = useQuery({
    queryKey: ['training-sessions'],
    queryFn: () => api<Paginated<Session>>('/training/sessions/'),
  });
  const refresh = () => {
    void queryClient.invalidateQueries({ queryKey: ['training-programs'] });
    void queryClient.invalidateQueries({ queryKey: ['training-sessions'] });
    setDialog(null);
  };
  const saveProgram = useMutation({
    mutationFn: (b: Record<string, unknown>) =>
      api('/training/programs/', { method: 'POST', body: b }),
    onSuccess: refresh,
  });
  const saveSession = useMutation({
    mutationFn: (b: Record<string, unknown>) =>
      api('/training/sessions/', { method: 'POST', body: b }),
    onSuccess: refresh,
  });
  const hr = can('training.edit', 'company');
  return (
    <>
      <PageHeader
        title="Training"
        description="Programmes, sessions, nominations and attendance."
        actions={
          hr && (
            <div className="flex gap-2">
              <Button variant="secondary" onClick={() => setDialog('program')}>
                New programme
              </Button>
              <Button onClick={() => setDialog('session')}>
                <Plus className="size-4" aria-hidden /> Schedule session
              </Button>
            </div>
          )
        }
      />
      <div className="grid gap-4 lg:grid-cols-3">
        <Card>
          <CardHeader title="Programmes" />
          <ul className="divide-y divide-slate-100 text-sm">
            {programs.data?.map((p) => (
              <li key={p.public_id} className="px-4 py-2">
                {p.title} {p.is_mandatory && <Badge tone="amber">mandatory</Badge>}
                <span className="block text-xs text-slate-500">
                  {p.mode} · {Number(p.duration_hours)} h{!p.self_enrol && ' · by nomination'}
                </span>
              </li>
            ))}
          </ul>
        </Card>
        <Card className="lg:col-span-2">
          <CardHeader title="Sessions" />
          {sessions.isLoading ? (
            <Spinner />
          ) : !sessions.data?.results.length ? (
            <EmptyState title="No sessions" />
          ) : (
            <Table>
              <thead className="bg-slate-50">
                <tr>
                  <Th>Programme</Th>
                  <Th>When</Th>
                  <Th className="text-right">Seats</Th>
                  <Th>Status</Th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {sessions.data.results.map((s) => (
                  <tr key={s.public_id} className="hover:bg-slate-50">
                    <Td>
                      <button
                        type="button"
                        className="text-left font-medium text-indigo-700 hover:underline"
                        onClick={() => setSelected(s.public_id)}
                      >
                        {s.program.title}
                      </button>
                      <span className="block text-xs text-slate-500">{s.location}</span>
                    </Td>
                    <Td>{formatDateTime(s.starts_at)}</Td>
                    <Td className="text-right">
                      {s.seats_taken}/{s.capacity}
                    </Td>
                    <Td>
                      <Badge
                        tone={
                          s.status === 'completed'
                            ? 'green'
                            : s.status === 'cancelled'
                              ? 'red'
                              : 'blue'
                        }
                      >
                        {s.status}
                      </Badge>
                    </Td>
                  </tr>
                ))}
              </tbody>
            </Table>
          )}
        </Card>
      </div>
      <Dialog open={dialog === 'program'} onClose={() => setDialog(null)} title="New programme">
        <form
          className="space-y-3"
          onSubmit={(e) => {
            e.preventDefault();
            const f = new FormData(e.currentTarget);
            saveProgram.mutate({
              title: f.get('title'),
              description: f.get('description'),
              mode: f.get('mode'),
              duration_hours: f.get('duration_hours') || '1',
              is_mandatory: f.get('is_mandatory') === 'on',
              self_enrol: f.get('self_enrol') === 'on',
            });
          }}
        >
          <ErrorMessage error={saveProgram.error} />
          <Field label="Title">{(p) => <Input {...p} name="title" required />}</Field>
          <Field label="Description">{(p) => <Textarea {...p} name="description" />}</Field>
          <div className="grid gap-3 sm:grid-cols-2">
            <Field label="Mode">
              {(p) => (
                <Select {...p} name="mode">
                  <option value="classroom">Classroom</option>
                  <option value="online">Online</option>
                  <option value="blended">Blended</option>
                </Select>
              )}
            </Field>
            <Field label="Hours">
              {(p) => (
                <Input
                  {...p}
                  name="duration_hours"
                  type="number"
                  step="0.5"
                  min="0.5"
                  defaultValue="2"
                />
              )}
            </Field>
          </div>
          <label className="flex items-center gap-2 text-sm">
            <input type="checkbox" name="is_mandatory" className="size-4" /> Mandatory
          </label>
          <label className="flex items-center gap-2 text-sm">
            <input type="checkbox" name="self_enrol" defaultChecked className="size-4" /> Employees
            can sign up themselves
          </label>
          <div className="flex justify-end gap-2">
            <Button type="button" variant="secondary" onClick={() => setDialog(null)}>
              Cancel
            </Button>
            <Button type="submit" loading={saveProgram.isPending}>
              Save
            </Button>
          </div>
        </form>
      </Dialog>
      <Dialog
        open={dialog === 'session'}
        onClose={() => setDialog(null)}
        title="Schedule a session"
      >
        <form
          className="space-y-3"
          onSubmit={(e) => {
            e.preventDefault();
            const f = Object.fromEntries(new FormData(e.currentTarget).entries()) as Record<
              string,
              string
            >;
            saveSession.mutate({
              ...f,
              starts_at: new Date(f.starts_at!).toISOString(),
              ends_at: new Date(f.ends_at!).toISOString(),
            });
          }}
        >
          <ErrorMessage error={saveSession.error} />
          <Field label="Programme">
            {(p) => (
              <Select {...p} name="program" required>
                {programs.data?.map((x) => (
                  <option key={x.public_id} value={x.public_id}>
                    {x.title}
                  </option>
                ))}
              </Select>
            )}
          </Field>
          <div className="grid gap-3 sm:grid-cols-2">
            <Field label="Starts">
              {(p) => <Input {...p} name="starts_at" type="datetime-local" required />}
            </Field>
            <Field label="Ends">
              {(p) => <Input {...p} name="ends_at" type="datetime-local" required />}
            </Field>
            <Field label="Capacity">
              {(p) => <Input {...p} name="capacity" type="number" min={1} defaultValue={20} />}
            </Field>
            <Field label="Trainer">{(p) => <Input {...p} name="trainer" />}</Field>
          </div>
          <Field label="Room or meeting link">{(p) => <Input {...p} name="location" />}</Field>
          <div className="flex justify-end gap-2">
            <Button type="button" variant="secondary" onClick={() => setDialog(null)}>
              Cancel
            </Button>
            <Button type="submit" loading={saveSession.isPending}>
              Schedule
            </Button>
          </div>
        </form>
      </Dialog>
      <SessionDialog id={selected} onClose={() => setSelected(null)} />
    </>
  );
}

function SessionDialog({ id, onClose }: { id: string | null; onClose: () => void }) {
  const { can } = useAuth();
  const queryClient = useQueryClient();
  const [people, setPeople] = useState<Ref[]>([]);
  const [picker, setPicker] = useState<Ref | null>(null);
  const [attended, setAttended] = useState<Set<string> | null>(null);
  const { data: s, isLoading } = useQuery({
    queryKey: ['training-session', id],
    queryFn: () => api<Session>(`/training/sessions/${id}/`),
    enabled: id !== null,
  });
  const act = useMutation({
    mutationFn: ({ path, body }: { path: string; body: Record<string, unknown> }) =>
      api<Session>(`/training/sessions/${id}/${path}/`, { method: 'POST', body }),
    onSuccess: (d) => {
      queryClient.setQueryData(['training-session', id], d);
      void queryClient.invalidateQueries({ queryKey: ['training-sessions'] });
      setPeople([]);
      setAttended(null);
    },
  });
  const present =
    attended ??
    new Set(
      (s?.enrollments ?? [])
        .filter((e) => e.status === 'attended')
        .map((e) => e.employee.public_id),
    );
  return (
    <Dialog
      open={id !== null}
      onClose={onClose}
      title={s ? `${s.program.title} · ${formatDateTime(s.starts_at)}` : 'Session'}
      wide
    >
      {isLoading || !s ? (
        <Spinner />
      ) : (
        <div className="space-y-4 text-sm">
          <ErrorMessage error={act.error} />
          <p>
            {s.location} {s.trainer && `· ${s.trainer}`} · {s.seats_taken}/{s.capacity} seats
          </p>
          {s.status === 'scheduled' && can('training.create', 'team') && (
            <div className="flex flex-wrap items-end gap-2 rounded-md border border-slate-200 p-3">
              <Field
                label="Nominate"
                hint={people.map((x) => x.name).join(', ') || undefined}
                className="min-w-56 flex-1"
              >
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
              <Button
                disabled={!people.length}
                loading={act.isPending}
                onClick={() =>
                  act.mutate({
                    path: 'nominate',
                    body: { employees: people.map((x) => x.public_id) },
                  })
                }
              >
                Nominate
              </Button>
            </div>
          )}
          {!s.enrollments?.length ? (
            <p className="text-slate-500">No one enrolled yet.</p>
          ) : (
            <ul className="divide-y divide-slate-100">
              {s.enrollments.map((e) => (
                <li key={e.id} className="flex items-center justify-between gap-2 py-1.5">
                  <label className="flex items-center gap-2">
                    {can('training.edit', 'company') &&
                      s.status !== 'cancelled' &&
                      new Date(s.starts_at) < new Date() &&
                      e.status !== 'cancelled' && (
                        <input
                          type="checkbox"
                          className="size-4"
                          checked={present.has(e.employee.public_id)}
                          onChange={(ev) => {
                            const next = new Set(present);
                            if (ev.target.checked) next.add(e.employee.public_id);
                            else next.delete(e.employee.public_id);
                            setAttended(next);
                          }}
                        />
                      )}
                    {e.employee.name}{' '}
                    <span className="text-xs text-slate-500">{e.employee.employee_code}</span>
                  </label>
                  <span className="text-xs">
                    {e.rating && `★ ${e.rating} `}
                    <Badge
                      tone={
                        e.status === 'attended'
                          ? 'green'
                          : e.status === 'absent' || e.status === 'cancelled'
                            ? 'red'
                            : 'blue'
                      }
                    >
                      {e.status}
                    </Badge>
                  </span>
                </li>
              ))}
            </ul>
          )}
          {can('training.edit', 'company') && s.status !== 'cancelled' && (
            <div className="flex gap-2">
              {new Date(s.starts_at) < new Date() && (
                <Button
                  size="sm"
                  onClick={() =>
                    act.mutate({ path: 'attendance', body: { attended: [...present] } })
                  }
                >
                  Save attendance
                </Button>
              )}
              {s.status === 'scheduled' && (
                <Button
                  size="sm"
                  variant="ghost"
                  onClick={() => act.mutate({ path: 'cancel', body: {} })}
                >
                  Cancel session
                </Button>
              )}
            </div>
          )}
        </div>
      )}
    </Dialog>
  );
}

export function MyTrainingPage() {
  const queryClient = useQueryClient();
  const [rate, setRate] = useState<string | null>(null);
  const { data, isLoading, error } = useQuery({
    queryKey: ['my-training'],
    queryFn: () =>
      api<{
        mine: { id: number; status: string; rating: number | null; session: Session }[];
        open: Session[];
      }>('/me/training/'),
  });
  const act = useMutation({
    mutationFn: ({ session, body }: { session: string; body: Record<string, unknown> }) =>
      api(`/me/training/${session}/`, { method: 'POST', body }),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['my-training'] });
      setRate(null);
    },
  });
  if (isLoading) return <Spinner />;
  if (!data) return <ErrorMessage error={error} />;
  return (
    <>
      <PageHeader title="My training" description="Sessions you are on, and ones you can join." />
      <ErrorMessage error={act.error} />
      <div className="grid gap-4 lg:grid-cols-2">
        <Card>
          <CardHeader title="My sessions" />
          {!data.mine.length ? (
            <EmptyState title="None yet" />
          ) : (
            <ul className="divide-y divide-slate-100 text-sm">
              {data.mine.map((e) => (
                <li
                  key={e.id}
                  className="flex flex-wrap items-center justify-between gap-2 px-4 py-2"
                >
                  <span>
                    {e.session.program.title}
                    <span className="block text-xs text-slate-500">
                      {formatDateTime(e.session.starts_at)} · {e.session.location}
                    </span>
                  </span>
                  <span className="flex items-center gap-2">
                    <Badge
                      tone={
                        e.status === 'attended'
                          ? 'green'
                          : e.status === 'absent' || e.status === 'cancelled'
                            ? 'red'
                            : 'blue'
                      }
                    >
                      {e.status}
                    </Badge>
                    {['enrolled', 'nominated'].includes(e.status) && (
                      <Button
                        size="sm"
                        variant="ghost"
                        onClick={() =>
                          act.mutate({ session: e.session.public_id, body: { action: 'cancel' } })
                        }
                      >
                        Drop out
                      </Button>
                    )}
                    {e.status === 'attended' && !e.rating && (
                      <Button
                        size="sm"
                        variant="secondary"
                        onClick={() => setRate(e.session.public_id)}
                      >
                        Give feedback
                      </Button>
                    )}
                    {e.rating && <span className="text-amber-600">{'★'.repeat(e.rating)}</span>}
                  </span>
                </li>
              ))}
            </ul>
          )}
        </Card>
        <Card>
          <CardHeader title="Open for sign-up" />
          {!data.open.length ? (
            <EmptyState title="Nothing open right now" />
          ) : (
            <ul className="divide-y divide-slate-100 text-sm">
              {data.open.map((s) => (
                <li
                  key={s.public_id}
                  className="flex flex-wrap items-center justify-between gap-2 px-4 py-2"
                >
                  <span>
                    {s.program.title}
                    <span className="block text-xs text-slate-500">
                      {formatDateTime(s.starts_at)} · {s.capacity - s.seats_taken} seats left
                    </span>
                  </span>
                  <Button
                    size="sm"
                    onClick={() => act.mutate({ session: s.public_id, body: { action: 'enrol' } })}
                  >
                    Sign up
                  </Button>
                </li>
              ))}
            </ul>
          )}
        </Card>
      </div>
      <Dialog open={rate !== null} onClose={() => setRate(null)} title="Session feedback">
        <form
          className="space-y-3"
          onSubmit={(e) => {
            e.preventDefault();
            const f = new FormData(e.currentTarget);
            act.mutate({
              session: rate!,
              body: {
                action: 'feedback',
                rating: Number(f.get('rating')),
                feedback: f.get('feedback'),
              },
            });
          }}
        >
          <fieldset className="flex gap-3">
            <legend className="mb-1 text-sm font-medium">Rating</legend>
            {[1, 2, 3, 4, 5].map((n) => (
              <label key={n} className="flex items-center gap-1 text-sm">
                <input type="radio" name="rating" value={n} required /> {n}
              </label>
            ))}
          </fieldset>
          <Field label="Comments">{(p) => <Textarea {...p} name="feedback" />}</Field>
          <div className="flex justify-end">
            <Button type="submit" loading={act.isPending}>
              Send
            </Button>
          </div>
        </form>
      </Dialog>
    </>
  );
}

// ---------------------------------------------------------------------------- travel
type Line = {
  public_id: string;
  kind: string;
  spent_on: string;
  description: string;
  amount: string;
  has_bill: boolean;
};
type Trip = {
  public_id: string;
  employee: { public_id: string; name: string; employee_code: string };
  purpose: string;
  from_city: string;
  to_city: string;
  depart_on: string;
  return_on: string;
  mode: string;
  estimated_cost: string;
  advance_requested: string;
  advance_paid: string;
  status: string;
  expense_status: string | null;
  expense?: {
    status: string;
    total: string;
    approved_amount: string | null;
    warnings: string[];
    lines: Line[];
  } | null;
};
const KIND: Record<string, string> = {
  fare: 'Travel fare',
  hotel: 'Hotel',
  meals: 'Meals',
  local: 'Local conveyance',
  other: 'Other',
};

function TripCard({
  trip,
  mine,
  onChange,
}: {
  trip: Trip;
  mine: boolean;
  onChange: (t: Trip) => void;
}) {
  const base = mine ? `/me/trips/${trip.public_id}` : `/travel/trips/${trip.public_id}`;
  const act = useMutation({
    mutationFn: ({
      path,
      body,
      form,
    }: {
      path: string;
      body?: Record<string, unknown>;
      form?: FormData;
    }) => api<Trip>(`${base}/${path}/`, { method: 'POST', body, form }),
    onSuccess: onChange,
  });
  const x = trip.expense;
  const editable =
    mine && trip.status === 'approved' && (!x || ['draft', 'rejected'].includes(x.status));
  return (
    <div className="space-y-3 text-sm">
      <ErrorMessage error={act.error} />
      <p>
        {trip.purpose} · {trip.mode} · {formatDate(trip.depart_on)} – {formatDate(trip.return_on)}{' '}
        <Badge tone={statusTone(trip.status === 'closed' ? 'completed' : trip.status)}>
          {trip.status === 'closed' ? 'settled' : trip.status}
        </Badge>
      </p>
      <p className="text-slate-600">
        Estimated {formatINR(trip.estimated_cost, { whole: true })} · advance requested{' '}
        {formatINR(trip.advance_requested, { whole: true })}
        {Number(trip.advance_paid) > 0 && `, paid ${formatINR(trip.advance_paid, { whole: true })}`}
      </p>
      {!mine &&
        trip.status === 'approved' &&
        Number(trip.advance_requested) > 0 &&
        Number(trip.advance_paid) === 0 && (
          <form
            className="flex flex-wrap items-end gap-2 rounded-md border border-slate-200 p-3"
            onSubmit={(e) => {
              e.preventDefault();
              act.mutate({
                path: 'advance',
                body: Object.fromEntries(new FormData(e.currentTarget).entries()),
              });
            }}
          >
            <Field label="Advance (₹)">
              {(p) => (
                <Input
                  {...p}
                  name="amount"
                  type="number"
                  min={1}
                  defaultValue={Number(trip.advance_requested)}
                  required
                />
              )}
            </Field>
            <Field label="Paid on">
              {(p) => (
                <Input {...p} name="paid_on" type="date" required defaultValue={todayIso()} />
              )}
            </Field>
            <Field label="Reference">{(p) => <Input {...p} name="reference" required />}</Field>
            <Button type="submit" loading={act.isPending}>
              Record advance
            </Button>
          </form>
        )}
      {x && (
        <div>
          <p className="font-medium">
            Expenses {formatINR(x.total)} <Badge>{x.status}</Badge>
          </p>
          {x.warnings.map((w) => (
            <p key={w} className="text-amber-800">
              {w}
            </p>
          ))}
          <ul className="divide-y divide-slate-100">
            {x.lines.map((l) => (
              <li key={l.public_id} className="flex items-center justify-between gap-2 py-1">
                <span>
                  {KIND[l.kind]} · {formatDate(l.spent_on)} {l.description && `· ${l.description}`}
                </span>
                <span className="flex items-center gap-2">
                  {formatINR(l.amount)}
                  {l.has_bill && !mine && (
                    <Button
                      size="sm"
                      variant="ghost"
                      onClick={() =>
                        void openUrl(`/travel/trips/${trip.public_id}/bill/?line=${l.public_id}`)
                      }
                    >
                      Bill
                    </Button>
                  )}
                  {editable && (
                    <Button
                      size="sm"
                      variant="ghost"
                      aria-label="Remove line"
                      onClick={() =>
                        act.mutate({ path: 'expense/remove', body: { line: l.public_id } })
                      }
                    >
                      <Trash2 className="size-4" aria-hidden />
                    </Button>
                  )}
                </span>
              </li>
            ))}
          </ul>
        </div>
      )}
      {editable && (
        <form
          className="grid gap-2 rounded-md border border-slate-200 p-3 sm:grid-cols-5"
          onSubmit={(e) => {
            e.preventDefault();
            const fd = new FormData(e.currentTarget);
            if (!(fd.get('bill') as File)?.size) fd.delete('bill');
            act.mutate({ path: 'expense/lines', form: fd });
            (e.target as HTMLFormElement).reset();
          }}
        >
          <Select aria-label="Type" name="kind">
            {Object.entries(KIND).map(([k, v]) => (
              <option key={k} value={k}>
                {v}
              </option>
            ))}
          </Select>
          <Input
            aria-label="Date"
            name="spent_on"
            type="date"
            required
            defaultValue={trip.depart_on}
          />
          <Input
            aria-label="Amount"
            name="amount"
            type="number"
            min="1"
            step="0.01"
            required
            placeholder="₹"
          />
          <Input aria-label="Description" name="description" placeholder="Description" />
          <Input aria-label="Bill" name="bill" type="file" accept=".pdf,image/*" className="py-1" />
          <div className="flex gap-2 sm:col-span-5">
            <Button size="sm" type="submit" variant="secondary" loading={act.isPending}>
              Add expense
            </Button>
            {x && x.lines.length > 0 && (
              <Button
                size="sm"
                type="button"
                onClick={() => act.mutate({ path: 'expense/submit' })}
              >
                Submit claim
              </Button>
            )}
          </div>
        </form>
      )}
      {mine &&
        ['pending', 'approved'].includes(trip.status) &&
        Number(trip.advance_paid) === 0 &&
        !x && (
          <Button size="sm" variant="ghost" onClick={() => act.mutate({ path: 'cancel' })}>
            Cancel trip
          </Button>
        )}
    </div>
  );
}

export function MyTravelPage() {
  const queryClient = useQueryClient();
  const [open, setOpen] = useState(false);
  const [selected, setSelected] = useState<string | null>(null);
  const { data, isLoading } = useQuery({
    queryKey: ['my-trips'],
    queryFn: () => api<Paginated<Trip>>('/me/trips/'),
  });
  const detail = useQuery({
    queryKey: ['my-trip', selected],
    queryFn: () => api<Trip>(`/me/trips/${selected}/`),
    enabled: selected !== null,
  });
  const create = useMutation({
    mutationFn: (b: Record<string, unknown>) =>
      api<Trip>('/me/trips/', { method: 'POST', body: b }),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['my-trips'] });
      setOpen(false);
    },
  });
  return (
    <>
      <PageHeader
        title="My travel"
        description="Request business travel and claim expenses. Claims are paid with your salary."
        actions={
          <Button onClick={() => setOpen(true)}>
            <Plus className="size-4" aria-hidden /> Request travel
          </Button>
        }
      />
      <Card>
        {isLoading ? (
          <Spinner />
        ) : !data?.results.length ? (
          <EmptyState title="No trips yet" />
        ) : (
          <ul className="divide-y divide-slate-100 text-sm">
            {data.results.map((t) => (
              <li
                key={t.public_id}
                className="flex flex-wrap items-center justify-between gap-2 px-4 py-3"
              >
                <button
                  type="button"
                  className="text-left font-medium text-indigo-700 hover:underline"
                  onClick={() => setSelected(t.public_id)}
                >
                  {t.from_city} → {t.to_city} · {formatDate(t.depart_on)}
                </button>
                <span className="flex gap-1">
                  <Badge tone={statusTone(t.status === 'closed' ? 'completed' : t.status)}>
                    {t.status === 'closed' ? 'settled' : t.status}
                  </Badge>
                  {t.expense_status && <Badge>claim {t.expense_status}</Badge>}
                </span>
              </li>
            ))}
          </ul>
        )}
      </Card>
      <Dialog open={open} onClose={() => setOpen(false)} title="Request travel">
        <form
          className="space-y-3"
          onSubmit={(e) => {
            e.preventDefault();
            create.mutate(Object.fromEntries(new FormData(e.currentTarget).entries()));
          }}
        >
          <ErrorMessage error={create.error} />
          <Field label="Purpose">{(p) => <Input {...p} name="purpose" required />}</Field>
          <div className="grid gap-3 sm:grid-cols-2">
            <Field label="From">{(p) => <Input {...p} name="from_city" required />}</Field>
            <Field label="To">{(p) => <Input {...p} name="to_city" required />}</Field>
            <Field label="Depart on">
              {(p) => <Input {...p} name="depart_on" type="date" required min={todayIso()} />}
            </Field>
            <Field label="Return on">
              {(p) => <Input {...p} name="return_on" type="date" required min={todayIso()} />}
            </Field>
            <Field label="Mode">
              {(p) => (
                <Select {...p} name="mode">
                  <option value="train">Train</option>
                  <option value="air">Air</option>
                  <option value="bus">Bus</option>
                  <option value="car">Car</option>
                  <option value="other">Other</option>
                </Select>
              )}
            </Field>
            <Field label="Estimated cost (₹)">
              {(p) => <Input {...p} name="estimated_cost" type="number" min={0} defaultValue={0} />}
            </Field>
            <Field label="Advance needed (₹)">
              {(p) => (
                <Input {...p} name="advance_requested" type="number" min={0} defaultValue={0} />
              )}
            </Field>
          </div>
          <div className="flex justify-end gap-2">
            <Button type="button" variant="secondary" onClick={() => setOpen(false)}>
              Cancel
            </Button>
            <Button type="submit" loading={create.isPending}>
              Send for approval
            </Button>
          </div>
        </form>
      </Dialog>
      <Dialog
        open={selected !== null}
        onClose={() => setSelected(null)}
        title={detail.data ? `${detail.data.from_city} → ${detail.data.to_city}` : 'Trip'}
        wide
      >
        {!detail.data ? (
          <Spinner />
        ) : (
          <TripCard
            trip={detail.data}
            mine
            onChange={(t) => {
              queryClient.setQueryData(['my-trip', selected], t);
              void queryClient.invalidateQueries({ queryKey: ['my-trips'] });
            }}
          />
        )}
      </Dialog>
    </>
  );
}

export function TravelAdminPage() {
  const queryClient = useQueryClient();
  const [filter, setFilter] = useState('advance_due');
  const [selected, setSelected] = useState<string | null>(null);
  const { data, isLoading } = useQuery({
    queryKey: ['trips', filter],
    queryFn: () =>
      api<Paginated<Trip>>('/travel/trips/', {
        query: filter === 'advance_due' ? { advance_due: 1 } : { status: filter },
      }),
  });
  const detail = useQuery({
    queryKey: ['trip', selected],
    queryFn: () => api<Trip>(`/travel/trips/${selected}/`),
    enabled: selected !== null,
  });
  return (
    <>
      <PageHeader
        title="Travel"
        description="Trips in your scope. Approve requests and claims in Approvals; record advances here."
      />
      <Card>
        <div className="border-b border-slate-200 p-4">
          <Select
            aria-label="Show"
            className="w-56"
            value={filter}
            onChange={(e) => setFilter(e.target.value)}
          >
            <option value="advance_due">Advances to pay</option>
            <option value="pending">Awaiting approval</option>
            <option value="approved">Approved</option>
            <option value="closed">Settled</option>
            <option value="">All</option>
          </Select>
        </div>
        {isLoading ? (
          <Spinner />
        ) : !data?.results.length ? (
          <EmptyState title="Nothing here" />
        ) : (
          <Table>
            <thead className="bg-slate-50">
              <tr>
                <Th>Employee</Th>
                <Th>Trip</Th>
                <Th className="text-right">Advance</Th>
                <Th>Status</Th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {data.results.map((t) => (
                <tr key={t.public_id} className="hover:bg-slate-50">
                  <Td>
                    {t.employee.name}
                    <span className="block text-xs text-slate-500">{t.employee.employee_code}</span>
                  </Td>
                  <Td>
                    <button
                      type="button"
                      className="text-left text-indigo-700 hover:underline"
                      onClick={() => setSelected(t.public_id)}
                    >
                      {t.from_city} → {t.to_city}
                    </button>
                    <span className="block text-xs text-slate-500">
                      {formatDate(t.depart_on)} · {t.purpose}
                    </span>
                  </Td>
                  <Td className="text-right">
                    {formatINR(t.advance_requested, { whole: true })}
                    {Number(t.advance_paid) > 0 && (
                      <span className="block text-xs text-emerald-700">paid</span>
                    )}
                  </Td>
                  <Td>
                    <Badge tone={statusTone(t.status === 'closed' ? 'completed' : t.status)}>
                      {t.status === 'closed' ? 'settled' : t.status}
                    </Badge>
                  </Td>
                </tr>
              ))}
            </tbody>
          </Table>
        )}
      </Card>
      <Dialog
        open={selected !== null}
        onClose={() => setSelected(null)}
        title={
          detail.data
            ? `${detail.data.employee.name} · ${detail.data.from_city} → ${detail.data.to_city}`
            : 'Trip'
        }
        wide
      >
        {!detail.data ? (
          <Spinner />
        ) : (
          <TripCard
            trip={detail.data}
            mine={false}
            onChange={(t) => {
              queryClient.setQueryData(['trip', selected], t);
              void queryClient.invalidateQueries({ queryKey: ['trips'] });
            }}
          />
        )}
      </Dialog>
    </>
  );
}
