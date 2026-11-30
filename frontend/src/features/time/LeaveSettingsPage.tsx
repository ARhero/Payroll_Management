import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Plus } from 'lucide-react';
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
import { formatDate, formatDays } from '@/lib/format';
import type { Ref } from '@/lib/types';

import { EmployeePicker } from '../employees/EmployeePicker';
import { type BalanceRow, BalanceCards } from './MyLeavePage';
import { currentMonth, shiftMonth } from './shared';

type LeaveType = {
  public_id: string;
  code: string;
  name: string;
  is_paid: boolean;
  is_encashable: boolean;
  allow_half_day: boolean;
  color: string;
  is_active: boolean;
};

type Policy = {
  public_id: string;
  leave_type: string;
  leave_type_code: string;
  effective_from: string;
  effective_to: string | null;
  balance_mode: 'accrual' | 'unlimited';
  accrual_frequency: 'monthly' | 'quarterly' | 'yearly' | 'none';
  accrual_amount: string;
  prorate_first_period: boolean;
  max_balance: string | null;
  carry_forward_cap: string | null;
  encash_cap: string;
  sandwich_rule: boolean;
  allowed_in_probation: boolean;
  gender: 'any' | 'female' | 'male';
  employment_types: string[];
  min_days_per_request: string;
  max_days_per_request: string | null;
  max_days_per_year: string | null;
  notice_days: number;
  allow_negative_days: string;
  allow_backdated_days: number;
};

function errorText(error: unknown) {
  if (!(error instanceof ApiError)) return error;
  const fields = Object.entries(error.fields).map(
    ([k, v]) => `${k.replaceAll('_', ' ')}: ${Array.isArray(v) ? v.join(' ') : String(v)}`,
  );
  return new Error(fields.length ? fields.join(' · ') : error.message);
}

// ---------------------------------------------------------------------------- types & policies
const NUM_FIELDS: [keyof Policy, string, string, boolean][] = [
  ['accrual_amount', 'Days per period', '', false],
  ['max_balance', 'Max balance', 'Blank = no cap', true],
  ['carry_forward_cap', 'Carry forward up to', 'Blank = carry all', true],
  ['encash_cap', 'Encash at year end up to', 'Days above the carry cap', false],
  ['min_days_per_request', 'Min days per request', '', false],
  ['max_days_per_request', 'Max days per request', 'Blank = no limit', true],
  ['max_days_per_year', 'Max days per year', 'Blank = no limit', true],
  ['allow_negative_days', 'May go negative by', 'Days', false],
  ['notice_days', 'Notice (days)', 'For future dates', false],
  ['allow_backdated_days', 'Backdated up to (days)', '', false],
];

function PolicyDialog({
  type,
  policy,
  onClose,
}: {
  type: LeaveType;
  policy: Policy | null;
  onClose: () => void;
}) {
  const queryClient = useQueryClient();
  const save = useMutation({
    mutationFn: (body: Record<string, unknown>) =>
      policy
        ? api(`/leave/policies/${policy.public_id}/`, { method: 'PATCH', body })
        : api('/leave/policies/', { method: 'POST', body }),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['leave-policies'] });
      onClose();
    },
  });
  return (
    <Dialog open onClose={onClose} title={`${policy ? 'Edit' : 'New'} policy — ${type.name}`} wide>
      <form
        className="grid gap-3 sm:grid-cols-3"
        onSubmit={(e) => {
          e.preventDefault();
          const d = Object.fromEntries(new FormData(e.currentTarget).entries()) as Record<
            string,
            string
          >;
          const body: Record<string, unknown> = {
            leave_type: type.public_id,
            effective_from: d.effective_from,
            effective_to: d.effective_to || null,
            balance_mode: d.balance_mode,
            accrual_frequency: d.accrual_frequency,
            gender: d.gender,
            prorate_first_period: d.prorate_first_period === 'on',
            sandwich_rule: d.sandwich_rule === 'on',
            allowed_in_probation: d.allowed_in_probation === 'on',
          };
          for (const [key, , , nullable] of NUM_FIELDS) {
            const v = d[key] ?? '';
            body[key] = v === '' ? (nullable ? null : '0') : v;
          }
          save.mutate(body);
        }}
      >
        <div className="sm:col-span-3">
          <ErrorMessage error={errorText(save.error)} />
        </div>
        <Field label="Effective from">
          {(p) => (
            <Input
              {...p}
              name="effective_from"
              type="date"
              required
              defaultValue={policy?.effective_from}
            />
          )}
        </Field>
        <Field label="Effective to" hint="Blank = open-ended">
          {(p) => (
            <Input
              {...p}
              name="effective_to"
              type="date"
              defaultValue={policy?.effective_to ?? ''}
            />
          )}
        </Field>
        <Field label="Balance">
          {(p) => (
            <Select {...p} name="balance_mode" defaultValue={policy?.balance_mode ?? 'accrual'}>
              <option value="accrual">Tracked (accrues)</option>
              <option value="unlimited">Not tracked (on request)</option>
            </Select>
          )}
        </Field>
        <Field label="Accrual">
          {(p) => (
            <Select
              {...p}
              name="accrual_frequency"
              defaultValue={policy?.accrual_frequency ?? 'monthly'}
            >
              <option value="monthly">Monthly (at month end)</option>
              <option value="quarterly">Quarterly (at quarter end)</option>
              <option value="yearly">Yearly (at year start)</option>
              <option value="none">None</option>
            </Select>
          )}
        </Field>
        <Field label="Available to">
          {(p) => (
            <Select {...p} name="gender" defaultValue={policy?.gender ?? 'any'}>
              <option value="any">Everyone</option>
              <option value="female">Women</option>
              <option value="male">Men</option>
            </Select>
          )}
        </Field>
        <div />
        {NUM_FIELDS.map(([key, label, hint]) => (
          <Field key={key} label={label} hint={hint}>
            {(p) => (
              <Input
                {...p}
                name={key}
                type="number"
                step="0.25"
                defaultValue={
                  policy
                    ? String(policy[key] ?? '')
                    : key === 'min_days_per_request'
                      ? '0.5'
                      : key === 'allow_backdated_days'
                        ? '30'
                        : ''
                }
              />
            )}
          </Field>
        ))}
        <label className="flex items-center gap-2 text-sm">
          <input
            type="checkbox"
            name="prorate_first_period"
            defaultChecked={policy?.prorate_first_period ?? true}
            className="size-4"
          />{' '}
          Prorate for joiners
        </label>
        <label className="flex items-center gap-2 text-sm">
          <input
            type="checkbox"
            name="sandwich_rule"
            defaultChecked={policy?.sandwich_rule}
            className="size-4"
          />{' '}
          Sandwich rule
        </label>
        <label className="flex items-center gap-2 text-sm">
          <input
            type="checkbox"
            name="allowed_in_probation"
            defaultChecked={policy?.allowed_in_probation ?? true}
            className="size-4"
          />{' '}
          Allowed in probation
        </label>
        <div className="flex justify-end gap-2 sm:col-span-3">
          <Button type="button" variant="secondary" onClick={onClose}>
            Cancel
          </Button>
          <Button type="submit" loading={save.isPending}>
            Save policy
          </Button>
        </div>
      </form>
    </Dialog>
  );
}

function TypesTab() {
  const queryClient = useQueryClient();
  const types = useQuery({
    queryKey: ['leave-types'],
    queryFn: () => api<LeaveType[]>('/leave/types/'),
  });
  const policies = useQuery({
    queryKey: ['leave-policies'],
    queryFn: () => api<Policy[]>('/leave/policies/'),
  });
  const [editType, setEditType] = useState<LeaveType | 'new' | null>(null);
  const [editPolicy, setEditPolicy] = useState<{ type: LeaveType; policy: Policy | null } | null>(
    null,
  );
  const saveType = useMutation({
    mutationFn: (body: Record<string, unknown>) =>
      editType && editType !== 'new'
        ? api(`/leave/types/${editType.public_id}/`, { method: 'PATCH', body })
        : api('/leave/types/', { method: 'POST', body }),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['leave-types'] });
      setEditType(null);
    },
  });
  const current = editType && editType !== 'new' ? editType : null;
  if (types.isLoading) return <Spinner />;
  return (
    <div className="space-y-4">
      <div className="flex justify-end">
        <Button onClick={() => setEditType('new')}>
          <Plus className="size-4" aria-hidden /> Add leave type
        </Button>
      </div>
      {types.data?.map((t) => {
        const rows = policies.data?.filter((p) => p.leave_type === t.public_id) ?? [];
        return (
          <Card key={t.public_id}>
            <CardHeader
              title={
                <span className="flex items-center gap-2">
                  <span
                    className="size-3 rounded-full"
                    style={{ background: t.color }}
                    aria-hidden
                  />
                  {t.name} <span className="font-mono text-sm text-slate-500">{t.code}</span>
                  {!t.is_paid && <Badge tone="amber">unpaid</Badge>}
                  {t.is_encashable && <Badge tone="green">encashable</Badge>}
                  {!t.is_active && <Badge>inactive</Badge>}
                </span>
              }
              actions={
                <>
                  <Button size="sm" variant="ghost" onClick={() => setEditType(t)}>
                    Edit
                  </Button>
                  <Button
                    size="sm"
                    variant="secondary"
                    onClick={() => setEditPolicy({ type: t, policy: null })}
                  >
                    Add policy
                  </Button>
                </>
              }
            />
            {!rows.length ? (
              <p className="p-4 text-sm text-amber-800">
                No policy yet: employees cannot apply for this type.
              </p>
            ) : (
              <Table>
                <thead className="bg-slate-50">
                  <tr>
                    <Th>From</Th>
                    <Th>To</Th>
                    <Th>Balance</Th>
                    <Th>Accrual</Th>
                    <Th className="hidden md:table-cell">Carry / encash</Th>
                    <Th className="hidden md:table-cell">Rules</Th>
                    <Th />
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-100">
                  {rows.map((p) => (
                    <tr key={p.public_id}>
                      <Td>{formatDate(p.effective_from)}</Td>
                      <Td>{p.effective_to ? formatDate(p.effective_to) : 'open'}</Td>
                      <Td>{p.balance_mode === 'accrual' ? 'Tracked' : 'On request'}</Td>
                      <Td>
                        {p.accrual_frequency === 'none'
                          ? '—'
                          : `${formatDays(p.accrual_amount)} ${p.accrual_frequency}`}
                      </Td>
                      <Td className="hidden md:table-cell">
                        {p.carry_forward_cap === null ? 'all' : formatDays(p.carry_forward_cap)} /{' '}
                        {formatDays(p.encash_cap)}
                      </Td>
                      <Td className="hidden whitespace-normal text-xs md:table-cell">
                        {[
                          p.sandwich_rule && 'sandwich',
                          !p.allowed_in_probation && 'not in probation',
                          p.gender !== 'any' && `${p.gender} only`,
                          p.notice_days && `${p.notice_days}d notice`,
                          p.max_days_per_request &&
                            `max ${formatDays(p.max_days_per_request)}/request`,
                        ]
                          .filter(Boolean)
                          .join(', ') || '—'}
                      </Td>
                      <Td className="text-right">
                        <Button
                          size="sm"
                          variant="ghost"
                          onClick={() => setEditPolicy({ type: t, policy: p })}
                        >
                          Edit
                        </Button>
                      </Td>
                    </tr>
                  ))}
                </tbody>
              </Table>
            )}
          </Card>
        );
      })}
      <Dialog
        open={editType !== null}
        onClose={() => setEditType(null)}
        title={current ? `Edit ${current.name}` : 'Add leave type'}
      >
        <form
          className="space-y-3"
          onSubmit={(e) => {
            e.preventDefault();
            const d = Object.fromEntries(new FormData(e.currentTarget).entries()) as Record<
              string,
              string
            >;
            saveType.mutate({
              code: d.code,
              name: d.name,
              color: d.color,
              is_paid: d.is_paid === 'on',
              is_encashable: d.is_encashable === 'on',
              allow_half_day: d.allow_half_day === 'on',
              is_active: d.is_active === 'on',
            });
          }}
        >
          <ErrorMessage error={errorText(saveType.error)} />
          <div className="grid grid-cols-3 gap-3">
            <Field label="Code">
              {(p) => (
                <Input {...p} name="code" required maxLength={10} defaultValue={current?.code} />
              )}
            </Field>
            <Field label="Name" className="col-span-2">
              {(p) => <Input {...p} name="name" required defaultValue={current?.name} />}
            </Field>
          </div>
          <Field label="Colour">
            {(p) => (
              <Input
                {...p}
                name="color"
                type="color"
                className="h-10 w-20 p-1"
                defaultValue={current?.color ?? '#6366f1'}
              />
            )}
          </Field>
          {(
            [
              ['is_paid', 'Paid', current?.is_paid ?? true],
              ['is_encashable', 'Encashable', current?.is_encashable ?? false],
              ['allow_half_day', 'Half days allowed', current?.allow_half_day ?? true],
              ['is_active', 'Active', current?.is_active ?? true],
            ] as const
          ).map(([name, label, checked]) => (
            <label key={name} className="flex items-center gap-2 text-sm">
              <input type="checkbox" name={name} defaultChecked={checked} className="size-4" />{' '}
              {label}
            </label>
          ))}
          <div className="flex justify-end gap-2">
            <Button type="button" variant="secondary" onClick={() => setEditType(null)}>
              Cancel
            </Button>
            <Button type="submit" loading={saveType.isPending}>
              Save
            </Button>
          </div>
        </form>
      </Dialog>
      {editPolicy && (
        <PolicyDialog
          type={editPolicy.type}
          policy={editPolicy.policy}
          onClose={() => setEditPolicy(null)}
        />
      )}
    </div>
  );
}

// ---------------------------------------------------------------------------- balances
type Ledger = { leave_type: string; kind: string; days: string; txn_date: string; remarks: string };

function BalancesTab() {
  const queryClient = useQueryClient();
  const [employee, setEmployee] = useState<Ref | null>(null);
  const [year, setYear] = useState(new Date().getFullYear());
  const [adjusting, setAdjusting] = useState(false);
  const data = useQuery({
    queryKey: ['leave-balances', employee?.public_id, year],
    queryFn: () =>
      api<{ balances: BalanceRow[]; ledger: Ledger[] }>('/leave/balances/', {
        query: { employee: employee?.public_id, year },
      }),
    enabled: Boolean(employee),
  });
  const adjust = useMutation({
    mutationFn: (body: Record<string, unknown>) =>
      api('/leave/balances/', {
        method: 'POST',
        body: { ...body, employee: employee?.public_id, leave_year: year },
      }),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['leave-balances'] });
      setAdjusting(false);
    },
  });
  return (
    <div className="space-y-4">
      <Card className="grid gap-3 p-4 sm:grid-cols-[1fr_8rem_auto] sm:items-end">
        <Field label="Employee">
          {(p) => <EmployeePicker {...p} value={employee} onChange={setEmployee} />}
        </Field>
        <Field label="Leave year">
          {(p) => (
            <Input
              {...p}
              type="number"
              value={year}
              onChange={(e) => setYear(Number(e.target.value))}
            />
          )}
        </Field>
        <Button variant="secondary" disabled={!employee} onClick={() => setAdjusting(true)}>
          Adjust balance
        </Button>
      </Card>
      {!employee ? (
        <Card>
          <EmptyState title="Choose an employee to see balances" />
        </Card>
      ) : data.isLoading ? (
        <Spinner />
      ) : data.error ? (
        <ErrorMessage error={data.error} />
      ) : (
        <>
          <BalanceCards rows={data.data?.balances ?? []} />
          <Card>
            <CardHeader title="Ledger" />
            {!data.data?.ledger.length ? (
              <EmptyState title="No movements this year" />
            ) : (
              <Table>
                <thead className="bg-slate-50">
                  <tr>
                    <Th>Date</Th>
                    <Th>Type</Th>
                    <Th>Movement</Th>
                    <Th>Days</Th>
                    <Th className="hidden md:table-cell">Note</Th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-100">
                  {data.data.ledger.map((l, i) => (
                    <tr key={i}>
                      <Td>{formatDate(l.txn_date)}</Td>
                      <Td className="font-mono">{l.leave_type}</Td>
                      <Td className="capitalize">{l.kind.replace('_', ' ')}</Td>
                      <Td className={Number(l.days) < 0 ? 'text-red-700' : 'text-emerald-700'}>
                        {Number(l.days) > 0 ? '+' : ''}
                        {formatDays(l.days)}
                      </Td>
                      <Td className="hidden md:table-cell">{l.remarks || '—'}</Td>
                    </tr>
                  ))}
                </tbody>
              </Table>
            )}
          </Card>
        </>
      )}
      <Dialog
        open={adjusting}
        onClose={() => setAdjusting(false)}
        title={`Adjust ${employee?.name ?? ''} (${year})`}
      >
        <form
          className="space-y-3"
          onSubmit={(e) => {
            e.preventDefault();
            adjust.mutate(Object.fromEntries(new FormData(e.currentTarget).entries()));
          }}
        >
          <ErrorMessage error={errorText(adjust.error)} />
          <Field label="Leave type">
            {(p) => (
              <Select {...p} name="leave_type" required>
                {data.data?.balances
                  .filter((b) => b.balance_tracked)
                  .map((b) => (
                    <option key={b.leave_type.public_id} value={b.leave_type.public_id}>
                      {b.leave_type.name}
                    </option>
                  ))}
              </Select>
            )}
          </Field>
          <Field label="Days" hint="Negative to deduct">
            {(p) => <Input {...p} name="days" type="number" step="0.5" required />}
          </Field>
          <Field label="Reason" hint="Recorded in the ledger and audit log">
            {(p) => <Input {...p} name="remarks" required />}
          </Field>
          <div className="flex justify-end gap-2">
            <Button type="button" variant="secondary" onClick={() => setAdjusting(false)}>
              Cancel
            </Button>
            <Button type="submit" loading={adjust.isPending}>
              Save adjustment
            </Button>
          </div>
        </form>
      </Dialog>
    </div>
  );
}

// ---------------------------------------------------------------------------- jobs
function JobsTab() {
  const [month, setMonth] = useState(shiftMonth(currentMonth(), -1));
  const [leaveYear, setLeaveYear] = useState(new Date().getFullYear() - 1);
  const run = useMutation({
    mutationFn: (body: Record<string, unknown>) =>
      api<Record<string, number>>('/leave/jobs/', { method: 'POST', body }),
  });
  return (
    <div className="grid gap-4 md:grid-cols-2">
      <Card className="p-4">
        <h2 className="font-semibold">Accruals</h2>
        <p className="mt-1 text-sm text-slate-600">
          Runs automatically on the 1st of each month. Running it again for the same month adds
          nothing.
        </p>
        <div className="mt-3 flex items-end gap-2">
          <Field label="Month">
            {(p) => (
              <Input {...p} type="month" value={month} onChange={(e) => setMonth(e.target.value)} />
            )}
          </Field>
          <Button
            onClick={() => run.mutate({ job: 'accrual', month })}
            loading={run.isPending && run.variables?.job === 'accrual'}
          >
            Run accrual
          </Button>
        </div>
      </Card>
      <Card className="p-4">
        <h2 className="font-semibold">Year end</h2>
        <p className="mt-1 text-sm text-slate-600">
          Carries forward up to each policy's cap, records encashment, lapses the rest. Safe to
          repeat.
        </p>
        <div className="mt-3 flex items-end gap-2">
          <Field label="Leave year">
            {(p) => (
              <Input
                {...p}
                type="number"
                value={leaveYear}
                onChange={(e) => setLeaveYear(Number(e.target.value))}
              />
            )}
          </Field>
          <Button
            onClick={() => run.mutate({ job: 'year_end', leave_year: leaveYear })}
            loading={run.isPending && run.variables?.job === 'year_end'}
          >
            Run year end
          </Button>
        </div>
      </Card>
      <div className="md:col-span-2" aria-live="polite">
        <ErrorMessage error={run.error} />
        {run.data && (
          <p className="text-sm text-emerald-700">
            Done:{' '}
            {Object.entries(run.data)
              .map(([k, v]) => `${v} ${k.replace('_', ' ')}`)
              .join(', ')}
            .
          </p>
        )}
      </div>
    </div>
  );
}

type Tab = 'types' | 'balances' | 'jobs';

export function LeaveSettingsPage() {
  const [tab, setTab] = useState<Tab>('types');
  return (
    <>
      <PageHeader
        title="Leave settings"
        description="Leave types, their policies, employee balances and the accrual / year-end jobs."
      />
      <Tabs<Tab>
        value={tab}
        onChange={setTab}
        tabs={[
          { value: 'types', label: 'Types & policies' },
          { value: 'balances', label: 'Balances' },
          { value: 'jobs', label: 'Jobs' },
        ]}
      />
      {tab === 'types' && <TypesTab />}
      {tab === 'balances' && <BalancesTab />}
      {tab === 'jobs' && <JobsTab />}
    </>
  );
}
