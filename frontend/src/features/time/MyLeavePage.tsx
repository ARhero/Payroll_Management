import { zodResolver } from '@hookform/resolvers/zod';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useEffect, useState } from 'react';
import { useForm, useWatch } from 'react-hook-form';
import { z } from 'zod';

import {
  Badge,
  Button,
  Card,
  CardHeader,
  EmptyState,
  ErrorMessage,
  Field,
  Input,
  PageHeader,
  Select,
  Spinner,
  statusTone,
  Table,
  Tabs,
  Td,
  Textarea,
  Th,
} from '@/components/ui';
import { api, ApiError, type Paginated } from '@/lib/api';
import { formatDate, formatDays } from '@/lib/format';

import { useDebounced } from '../employees/hooks';

export type BalanceRow = {
  leave_type: {
    public_id: string;
    code: string;
    name: string;
    color: string;
    is_paid: boolean;
    allow_half_day: boolean;
  };
  balance_tracked: boolean;
  opening: string;
  accrued: string;
  adjusted: string;
  availed: string;
  encashed: string;
  lapsed: string;
  closing: string;
  pending: string;
  available: string | null;
  used: string;
};

export type LeaveRequestRow = {
  public_id: string;
  employee: { public_id: string; name: string; employee_code: string };
  leave_type: { code: string; name: string; color: string };
  from_date: string;
  to_date: string;
  from_session: string;
  to_session: string;
  days: string;
  reason: string;
  status: string;
  created_at: string;
};

type Preview = {
  days: string;
  available: string | null;
  balance_tracked: boolean;
  errors: string[];
};

const schema = z
  .object({
    leave_type: z.string().min(1, 'Choose a leave type'),
    from_date: z.string().min(1, 'Required'),
    to_date: z.string().min(1, 'Required'),
    from_session: z.enum(['full', 'first_half', 'second_half']),
    to_session: z.enum(['full', 'first_half', 'second_half']),
    reason: z.string().max(500).optional(),
  })
  .refine((v) => !v.to_date || !v.from_date || v.to_date >= v.from_date, {
    path: ['to_date'],
    message: 'Must be on or after the start date',
  });
type Values = z.infer<typeof schema>;

export function BalanceCards({ rows }: { rows: BalanceRow[] }) {
  return (
    <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
      {rows.map((b) => (
        <Card key={b.leave_type.code} className="p-4">
          <div className="flex items-center gap-2">
            <span
              className="size-2.5 rounded-full"
              style={{ background: b.leave_type.color }}
              aria-hidden
            />
            <p className="text-sm font-medium text-slate-700">{b.leave_type.name}</p>
          </div>
          {b.balance_tracked ? (
            <>
              <p className="mt-2 text-2xl font-semibold text-slate-900">
                {formatDays(b.available)}
              </p>
              <p className="text-xs text-slate-500">
                available · {formatDays(b.used)} used
                {Number(b.pending) ? ` · ${formatDays(b.pending)} pending` : ''}
              </p>
            </>
          ) : (
            <>
              <p className="mt-2 text-lg font-semibold text-slate-900">On request</p>
              <p className="text-xs text-slate-500">{formatDays(b.used)} used this year</p>
            </>
          )}
        </Card>
      ))}
    </div>
  );
}

function ApplyForm({ balances, onDone }: { balances: BalanceRow[]; onDone: () => void }) {
  const form = useForm<Values>({
    resolver: zodResolver(schema),
    defaultValues: {
      leave_type: '',
      from_date: '',
      to_date: '',
      from_session: 'full',
      to_session: 'full',
      reason: '',
    },
  });
  const values = useWatch({ control: form.control });
  const debounced = useDebounced(values, 400);
  const single = values.from_date && values.from_date === values.to_date;
  const type = balances.find((b) => b.leave_type.public_id === values.leave_type)?.leave_type;

  useEffect(() => {
    if (single && values.from_session !== values.to_session)
      form.setValue('to_session', values.from_session ?? 'full');
  }, [single, values.from_session, values.to_session, form]);

  const ready = Boolean(
    debounced.leave_type &&
    debounced.from_date &&
    debounced.to_date &&
    debounced.to_date >= debounced.from_date,
  );
  const preview = useQuery({
    queryKey: ['me', 'leave-preview', debounced],
    queryFn: () => api<Preview>('/me/leave/preview/', { method: 'POST', body: debounced }),
    enabled: ready,
    retry: false,
  });
  const apply = useMutation({
    mutationFn: (v: Values) => api('/me/leave/requests/', { method: 'POST', body: v }),
    onSuccess: () => {
      form.reset();
      onDone();
    },
  });
  const applyError =
    apply.error instanceof ApiError
      ? Array.isArray(apply.error.fields)
        ? (apply.error.fields as string[]).join(' ')
        : (apply.error.field('non_field_errors') ?? apply.error.message)
      : null;
  const { errors } = form.formState;

  return (
    <Card>
      <CardHeader title="Apply for leave" />
      <form
        onSubmit={form.handleSubmit((v) => apply.mutate(v))}
        className="grid gap-4 p-4 sm:grid-cols-2"
        noValidate
      >
        <Field label="Leave type" error={errors.leave_type?.message} className="sm:col-span-2">
          {(p) => (
            <Select {...p} {...form.register('leave_type')}>
              <option value="">Choose…</option>
              {balances.map((b) => (
                <option key={b.leave_type.public_id} value={b.leave_type.public_id}>
                  {b.leave_type.name}
                  {b.balance_tracked ? ` (${formatDays(b.available)} available)` : ''}
                </option>
              ))}
            </Select>
          )}
        </Field>
        <Field label="From" error={errors.from_date?.message}>
          {(p) => <Input {...p} type="date" {...form.register('from_date')} />}
        </Field>
        <Field label="To" error={errors.to_date?.message}>
          {(p) => <Input {...p} type="date" {...form.register('to_date')} />}
        </Field>
        {type?.allow_half_day !== false && (
          <>
            <Field label={single ? 'Session' : 'First day'}>
              {(p) => (
                <Select {...p} {...form.register('from_session')}>
                  <option value="full">Full day</option>
                  {single && <option value="first_half">First half</option>}
                  <option value="second_half">Second half</option>
                </Select>
              )}
            </Field>
            {!single && (
              <Field label="Last day">
                {(p) => (
                  <Select {...p} {...form.register('to_session')}>
                    <option value="full">Full day</option>
                    <option value="first_half">First half</option>
                  </Select>
                )}
              </Field>
            )}
          </>
        )}
        <Field label="Reason" className="sm:col-span-2">
          {(p) => <Textarea {...p} rows={2} {...form.register('reason')} />}
        </Field>
        <div className="sm:col-span-2" aria-live="polite">
          {preview.isFetching && <p className="text-sm text-slate-500">Checking…</p>}
          {preview.error && <ErrorMessage error={preview.error} />}
          {preview.data && !preview.isFetching && (
            <div className="rounded-md bg-slate-50 p-3 text-sm">
              <p>
                <strong>{formatDays(preview.data.days)}</strong> day(s) will be charged
                {preview.data.balance_tracked && preview.data.available !== null && (
                  <> · {formatDays(preview.data.available)} available</>
                )}
                . Holidays and weekly offs are not counted unless the policy applies the sandwich
                rule.
              </p>
              {preview.data.errors.length > 0 && (
                <ul className="mt-2 list-disc pl-5 text-red-700">
                  {preview.data.errors.map((e) => (
                    <li key={e}>{e}</li>
                  ))}
                </ul>
              )}
            </div>
          )}
          {applyError && <ErrorMessage error={new Error(applyError)} />}
        </div>
        <div className="sm:col-span-2">
          <Button
            type="submit"
            loading={apply.isPending}
            disabled={Boolean(preview.data?.errors.length)}
          >
            Submit request
          </Button>
        </div>
      </form>
    </Card>
  );
}

function MyRequests() {
  const queryClient = useQueryClient();
  const { data, isLoading } = useQuery({
    queryKey: ['me', 'leave-requests'],
    queryFn: () => api<Paginated<LeaveRequestRow>>('/me/leave/requests/'),
  });
  const cancel = useMutation({
    mutationFn: (id: string) => api(`/me/leave/requests/${id}/cancel/`, { method: 'POST' }),
    onSuccess: () => void queryClient.invalidateQueries({ queryKey: ['me'] }),
  });
  if (isLoading) return <Spinner />;
  if (!data?.results.length)
    return (
      <Card>
        <EmptyState title="No leave requests yet" />
      </Card>
    );
  const today = new Intl.DateTimeFormat('en-CA', { timeZone: 'Asia/Kolkata' }).format(new Date());
  return (
    <Card>
      <ErrorMessage error={cancel.error} />
      <Table>
        <thead className="bg-slate-50">
          <tr>
            <Th>Type</Th>
            <Th>Dates</Th>
            <Th>Days</Th>
            <Th className="hidden md:table-cell">Reason</Th>
            <Th>Status</Th>
            <Th />
          </tr>
        </thead>
        <tbody className="divide-y divide-slate-100">
          {data.results.map((r) => (
            <tr key={r.public_id}>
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
              <Td className="hidden max-w-56 truncate md:table-cell">{r.reason || '—'}</Td>
              <Td>
                <Badge tone={statusTone(r.status)}>{r.status}</Badge>
              </Td>
              <Td className="text-right">
                {(r.status === 'pending' || (r.status === 'approved' && r.from_date > today)) && (
                  <Button size="sm" variant="ghost" onClick={() => cancel.mutate(r.public_id)}>
                    Cancel
                  </Button>
                )}
              </Td>
            </tr>
          ))}
        </tbody>
      </Table>
    </Card>
  );
}

function Holidays() {
  const year = Number(
    new Intl.DateTimeFormat('en-CA', { timeZone: 'Asia/Kolkata', year: 'numeric' }).format(
      new Date(),
    ),
  );
  const { data, isLoading } = useQuery({
    queryKey: ['me', 'holidays', year],
    queryFn: () =>
      api<{ date: string; name: string; is_optional: boolean }[]>('/me/holidays/', {
        query: { year },
      }),
  });
  if (isLoading) return <Spinner />;
  return (
    <Card>
      <CardHeader title={`Holidays ${year}`} />
      {!data?.length ? (
        <EmptyState title="No holidays published yet" />
      ) : (
        <ul className="divide-y divide-slate-100">
          {data.map((h) => (
            <li key={h.date} className="flex items-center justify-between px-4 py-2 text-sm">
              <span>{h.name}</span>
              <span className="text-slate-600">
                {formatDate(h.date)}
                {h.is_optional && <Badge tone="amber">optional</Badge>}
              </span>
            </li>
          ))}
        </ul>
      )}
    </Card>
  );
}

type Tab = 'apply' | 'requests' | 'holidays';

export function MyLeavePage() {
  const queryClient = useQueryClient();
  const [tab, setTab] = useState<Tab>('apply');
  const balances = useQuery({
    queryKey: ['me', 'leave-balances'],
    queryFn: () =>
      api<{ leave_year: number; year_start: string; year_end: string; balances: BalanceRow[] }>(
        '/me/leave/balances/',
      ),
  });
  return (
    <>
      <PageHeader
        title="My leave"
        description={
          balances.data
            ? `Leave year ${formatDate(balances.data.year_start)} to ${formatDate(balances.data.year_end)}`
            : undefined
        }
      />
      {balances.isLoading ? (
        <Spinner />
      ) : balances.error ? (
        <ErrorMessage error={balances.error} />
      ) : (
        <BalanceCards rows={balances.data?.balances ?? []} />
      )}
      <div className="mt-6">
        <Tabs<Tab>
          value={tab}
          onChange={setTab}
          tabs={[
            { value: 'apply', label: 'Apply' },
            { value: 'requests', label: 'My requests' },
            { value: 'holidays', label: 'Holidays' },
          ]}
        />
        {tab === 'apply' && balances.data && (
          <ApplyForm
            balances={balances.data.balances}
            onDone={() => {
              void queryClient.invalidateQueries({ queryKey: ['me'] });
              setTab('requests');
            }}
          />
        )}
        {tab === 'requests' && <MyRequests />}
        {tab === 'holidays' && <Holidays />}
      </div>
    </>
  );
}
