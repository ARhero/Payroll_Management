import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { AlertTriangle, Plus, Trash2 } from 'lucide-react';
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
  Table,
  Tabs,
  Td,
  Textarea,
  Th,
} from '@/components/ui';
import { api } from '@/lib/api';
import { formatDate, formatINR } from '@/lib/format';

import { useDebounced } from '../employees/hooks';
import type { Breakup, Component, Structure, StructureRow } from './types';

type Tab = 'settings' | 'components' | 'structures' | 'categories' | 'rules';

export function SetupPage() {
  const [tab, setTab] = useState<Tab>('settings');
  return (
    <>
      <PageHeader
        title="Payroll setup"
        description="Company payroll settings, pay heads, salary structures and claim categories."
      />
      <Tabs<Tab>
        value={tab}
        onChange={setTab}
        tabs={[
          { value: 'settings', label: 'Settings' },
          { value: 'components', label: 'Pay heads' },
          { value: 'structures', label: 'Salary structures' },
          { value: 'categories', label: 'Claim categories' },
          { value: 'rules', label: 'Statutory rules' },
        ]}
      />
      {tab === 'settings' && <SettingsTab />}
      {tab === 'components' && <ComponentsTab />}
      {tab === 'structures' && <StructuresTab />}
      {tab === 'categories' && <CategoriesTab />}
      {tab === 'rules' && <RulesTab />}
    </>
  );
}

// ---------------------------------------------------------------------------- settings
type Settings = Record<string, unknown> & {
  debit_account_masked: string | null;
  bank_file_format: string | null;
};

const TOGGLES: [string, string][] = [
  ['pf_enabled', 'Deduct PF'],
  ['pf_employee_on_actual', 'Employee PF on actual PF wage (above the ceiling)'],
  ['pf_employer_on_actual', 'Employer PF on actual PF wage (above the ceiling)'],
  ['pf_include_admin_charges', 'Include PF admin charges in employer cost'],
  ['apply_labour_code_wage', 'Apply the Labour Code wage definition to PF/gratuity wages'],
  ['esi_enabled', 'Deduct ESI'],
  ['pt_enabled', 'Deduct professional tax'],
  ['lwf_enabled', 'Deduct labour welfare fund'],
  ['overtime_from_attendance', 'Pay overtime from attendance'],
  ['email_payslips', 'Email payslips when a run is locked'],
];

function SettingsTab() {
  const { can } = useAuth();
  const queryClient = useQueryClient();
  const { data, isLoading, error } = useQuery({
    queryKey: ['payroll-settings'],
    queryFn: () => api<Settings>('/payroll/settings/'),
  });
  const formats = useQuery({
    queryKey: ['bank-formats'],
    queryFn: () => api<{ code: string; name: string }[]>('/payroll/runs/formats/'),
  });
  const save = useMutation({
    mutationFn: (body: Record<string, unknown>) =>
      api<Settings>('/payroll/settings/', { method: 'PATCH', body }),
    onSuccess: (d) => queryClient.setQueryData(['payroll-settings'], d),
  });
  if (isLoading) return <Spinner />;
  if (!data) return <ErrorMessage error={error} />;
  const editable = can('payroll.edit', 'company');
  return (
    <Card>
      <form
        className="space-y-6 p-4"
        onSubmit={(e) => {
          e.preventDefault();
          const f = new FormData(e.currentTarget);
          const body: Record<string, unknown> = {};
          for (const [key] of TOGGLES) if (key in data) body[key] = f.get(key) === 'on';
          for (const key of [
            'proration',
            'fixed_divisor_days',
            'net_pay_rounding',
            'overtime_multiplier',
            'overtime_divisor_days',
            'overtime_hours_per_day',
            'debit_ifsc',
            'payslip_note',
            'bank_file_format',
          ])
            if (f.has(key))
              body[key] = key === 'bank_file_format' ? f.get(key) || null : f.get(key);
          const account = String(f.get('debit_account_number') ?? '');
          if (account) body.debit_account_number = account;
          save.mutate(body);
        }}
      >
        <ErrorMessage error={save.error} />
        {save.isSuccess && (
          <p className="text-sm text-emerald-700" role="status">
            Saved.
          </p>
        )}
        <fieldset disabled={!editable} className="space-y-6">
          <div>
            <h3 className="mb-2 text-sm font-semibold">Statutory deductions</h3>
            <div className="grid gap-2 sm:grid-cols-2">
              {TOGGLES.filter(([k]) => k in data).map(([key, label]) => (
                <label key={key} className="flex items-center gap-2 text-sm">
                  <input
                    type="checkbox"
                    name={key}
                    defaultChecked={Boolean(data[key])}
                    className="size-4"
                  />{' '}
                  {label}
                </label>
              ))}
            </div>
          </div>
          <div className="grid gap-4 sm:grid-cols-3">
            <Field label="Pay-day proration">
              {(p) => (
                <Select {...p} name="proration" defaultValue={String(data.proration ?? 'calendar')}>
                  <option value="calendar">Calendar days of the month</option>
                  <option value="fixed">Fixed divisor</option>
                </Select>
              )}
            </Field>
            <Field label="Fixed divisor (days)" hint="Used only with a fixed divisor">
              {(p) => (
                <Input
                  {...p}
                  name="fixed_divisor_days"
                  type="number"
                  min={1}
                  max={31}
                  defaultValue={String(data.fixed_divisor_days ?? 30)}
                />
              )}
            </Field>
            <Field label="Round net pay">
              {(p) => (
                <Select
                  {...p}
                  name="net_pay_rounding"
                  defaultValue={String(data.net_pay_rounding ?? 'nearest_rupee')}
                >
                  <option value="paise">No rounding (paise)</option>
                  <option value="nearest_rupee">Nearest rupee</option>
                  <option value="up_rupee">Up to the rupee</option>
                  <option value="down_rupee">Down to the rupee</option>
                </Select>
              )}
            </Field>
            <Field label="Overtime multiplier">
              {(p) => (
                <Input
                  {...p}
                  name="overtime_multiplier"
                  type="number"
                  step="0.25"
                  min={1}
                  defaultValue={String(data.overtime_multiplier ?? '')}
                />
              )}
            </Field>
            <Field label="Overtime divisor (days)">
              {(p) => (
                <Input
                  {...p}
                  name="overtime_divisor_days"
                  type="number"
                  min={1}
                  defaultValue={String(data.overtime_divisor_days ?? '')}
                />
              )}
            </Field>
            <Field label="Overtime hours per day">
              {(p) => (
                <Input
                  {...p}
                  name="overtime_hours_per_day"
                  type="number"
                  step="0.5"
                  min={1}
                  defaultValue={String(data.overtime_hours_per_day ?? '')}
                />
              )}
            </Field>
          </div>
          <div className="grid gap-4 sm:grid-cols-3">
            <Field
              label="Salary debit account"
              hint={
                data.debit_account_masked
                  ? `Current: ${data.debit_account_masked}. Leave blank to keep.`
                  : 'Used in bank transfer files'
              }
            >
              {(p) => (
                <Input {...p} name="debit_account_number" autoComplete="off" inputMode="numeric" />
              )}
            </Field>
            <Field label="Debit account IFSC">
              {(p) => (
                <Input {...p} name="debit_ifsc" defaultValue={String(data.debit_ifsc ?? '')} />
              )}
            </Field>
            <Field label="Default bank file format">
              {(p) => (
                <Select {...p} name="bank_file_format" defaultValue={data.bank_file_format ?? ''}>
                  <option value="">—</option>
                  {formats.data?.map((f) => (
                    <option key={f.code} value={f.code}>
                      {f.name}
                    </option>
                  ))}
                </Select>
              )}
            </Field>
          </div>
          <Field label="Note printed on payslips">
            {(p) => (
              <Textarea {...p} name="payslip_note" defaultValue={String(data.payslip_note ?? '')} />
            )}
          </Field>
        </fieldset>
        {editable && (
          <div className="flex justify-end">
            <Button type="submit" loading={save.isPending}>
              Save settings
            </Button>
          </div>
        )}
      </form>
    </Card>
  );
}

// ---------------------------------------------------------------------------- components
const WAGE_FLAGS: [keyof Component, string][] = [
  ['in_pf_wage', 'PF'],
  ['in_esi_wage', 'ESI'],
  ['in_pt_wage', 'PT'],
  ['in_lwf_wage', 'LWF'],
  ['in_gratuity_wage', 'Gratuity'],
  ['in_bonus_wage', 'Bonus'],
  ['in_labour_code_wage', 'Labour Code wage'],
  ['in_overtime_wage', 'Overtime'],
];

export function useComponents() {
  return useQuery({
    queryKey: ['payroll-components'],
    queryFn: () => api<Component[]>('/payroll/components/'),
  });
}

function ComponentsTab() {
  const { can } = useAuth();
  const queryClient = useQueryClient();
  const { data, isLoading, error } = useComponents();
  const [editing, setEditing] = useState<Component | 'new' | null>(null);
  const save = useMutation({
    mutationFn: (body: Record<string, unknown>) =>
      editing === 'new' || editing === null
        ? api<Component>('/payroll/components/', { method: 'POST', body })
        : api<Component>(`/payroll/components/${editing.public_id}/`, { method: 'PATCH', body }),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['payroll-components'] });
      setEditing(null);
    },
  });
  const current = editing === 'new' ? null : editing;
  return (
    <Card>
      <CardHeader
        title="Pay heads"
        actions={
          can('payroll.edit', 'company') && (
            <Button size="sm" onClick={() => setEditing('new')}>
              <Plus className="size-4" aria-hidden /> Add pay head
            </Button>
          )
        }
      />
      {isLoading ? (
        <Spinner />
      ) : error ? (
        <ErrorMessage error={error} />
      ) : (
        <Table>
          <thead className="bg-slate-50">
            <tr>
              <Th>Code</Th>
              <Th>Name</Th>
              <Th>Kind</Th>
              <Th className="hidden md:table-cell">Counts towards</Th>
              <Th>Prorated</Th>
              <Th />
            </tr>
          </thead>
          <tbody className="divide-y divide-slate-100">
            {data?.map((c) => (
              <tr key={c.public_id}>
                <Td className="font-mono text-xs">{c.code}</Td>
                <Td>
                  {c.name} {c.is_system && <Badge>system</Badge>}{' '}
                  {!c.is_active && <Badge tone="red">inactive</Badge>}
                </Td>
                <Td className="capitalize">{c.kind.replace('_', ' ')}</Td>
                <Td className="hidden whitespace-normal text-xs text-slate-600 md:table-cell">
                  {WAGE_FLAGS.filter(([k]) => c[k])
                    .map(([, l]) => l)
                    .join(', ') || '—'}
                </Td>
                <Td>{c.is_prorated ? 'Yes' : 'No'}</Td>
                <Td className="text-right">
                  {can('payroll.edit', 'company') && !c.is_system && (
                    <Button size="sm" variant="ghost" onClick={() => setEditing(c)}>
                      Edit
                    </Button>
                  )}
                </Td>
              </tr>
            ))}
          </tbody>
        </Table>
      )}
      <Dialog
        open={editing !== null}
        onClose={() => setEditing(null)}
        title={current ? `Edit ${current.name}` : 'New pay head'}
        wide
      >
        <form
          className="space-y-4"
          onSubmit={(e) => {
            e.preventDefault();
            const f = new FormData(e.currentTarget);
            const body: Record<string, unknown> = {
              name: f.get('name'),
              kind: f.get('kind'),
              rounding: f.get('rounding'),
              payslip_order: Number(f.get('payslip_order') || 0),
              is_taxable: f.get('is_taxable') === 'on',
              is_prorated: f.get('is_prorated') === 'on',
              show_on_payslip: f.get('show_on_payslip') === 'on',
              is_active: f.get('is_active') === 'on',
            };
            if (!current) body.code = String(f.get('code')).toUpperCase();
            for (const [k] of WAGE_FLAGS) body[k] = f.get(k) === 'on';
            save.mutate(body);
          }}
        >
          <ErrorMessage error={save.error} />
          <div className="grid gap-4 sm:grid-cols-3">
            <Field label="Code" hint="Letters, digits and _ only">
              {(p) => (
                <Input
                  {...p}
                  name="code"
                  required
                  defaultValue={current?.code}
                  disabled={Boolean(current)}
                  pattern="[A-Za-z0-9_]+"
                />
              )}
            </Field>
            <Field label="Name">
              {(p) => <Input {...p} name="name" required defaultValue={current?.name} />}
            </Field>
            <Field label="Kind">
              {(p) => (
                <Select {...p} name="kind" defaultValue={current?.kind ?? 'earning'}>
                  <option value="earning">Earning</option>
                  <option value="deduction">Deduction</option>
                  <option value="reimbursement">Reimbursement</option>
                </Select>
              )}
            </Field>
            <Field label="Rounding">
              {(p) => (
                <Select {...p} name="rounding" defaultValue={current?.rounding ?? 'nearest_rupee'}>
                  <option value="paise">None (paise)</option>
                  <option value="nearest_rupee">Nearest rupee</option>
                  <option value="up_rupee">Up to the rupee</option>
                  <option value="down_rupee">Down to the rupee</option>
                </Select>
              )}
            </Field>
            <Field label="Payslip order">
              {(p) => (
                <Input
                  {...p}
                  name="payslip_order"
                  type="number"
                  defaultValue={current?.payslip_order ?? 100}
                />
              )}
            </Field>
          </div>
          <fieldset>
            <legend className="mb-2 text-sm font-medium">Counts towards these wages</legend>
            <div className="grid gap-2 sm:grid-cols-4">
              {WAGE_FLAGS.map(([k, l]) => (
                <label key={k} className="flex items-center gap-2 text-sm">
                  <input
                    type="checkbox"
                    name={k}
                    defaultChecked={Boolean(current?.[k])}
                    className="size-4"
                  />{' '}
                  {l}
                </label>
              ))}
            </div>
          </fieldset>
          <div className="grid gap-2 sm:grid-cols-4">
            {(
              [
                ['is_taxable', 'Taxable', current?.is_taxable ?? true],
                ['is_prorated', 'Prorate by paid days', current?.is_prorated ?? true],
                ['show_on_payslip', 'Show on payslip', current?.show_on_payslip ?? true],
                ['is_active', 'Active', current?.is_active ?? true],
              ] as const
            ).map(([k, l, v]) => (
              <label key={k} className="flex items-center gap-2 text-sm">
                <input type="checkbox" name={k} defaultChecked={v} className="size-4" /> {l}
              </label>
            ))}
          </div>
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

// ---------------------------------------------------------------------------- structures
export function BreakupTable({ breakup }: { breakup: Breakup }) {
  return (
    <div className="space-y-3">
      <table className="w-full text-sm">
        <thead>
          <tr className="text-left text-xs uppercase tracking-wide text-slate-500">
            <th className="py-1">Pay head</th>
            <th className="py-1 text-right">Monthly</th>
            <th className="py-1 text-right">Annual</th>
          </tr>
        </thead>
        <tbody>
          {breakup.lines.map((l) => (
            <tr key={l.code} className="border-t border-slate-100">
              <td className="py-1.5">
                {l.name}
                {l.kind === 'reimbursement' && (
                  <span className="ml-1 text-xs text-slate-500">(via claims)</span>
                )}
              </td>
              <td className="py-1.5 text-right tabular-nums">{formatINR(l.monthly)}</td>
              <td className="py-1.5 text-right tabular-nums">{formatINR(l.annual)}</td>
            </tr>
          ))}
          <tr className="border-t border-slate-300 font-semibold">
            <td className="py-1.5">Monthly gross</td>
            <td className="py-1.5 text-right tabular-nums">{formatINR(breakup.monthly_gross)}</td>
            <td />
          </tr>
          {breakup.employer.map((l) => (
            <tr key={l.code} className="border-t border-slate-100 text-slate-600">
              <td className="py-1.5">{l.name} (employer)</td>
              <td className="py-1.5 text-right tabular-nums">{formatINR(l.monthly)}</td>
              <td className="py-1.5 text-right tabular-nums">{formatINR(l.annual)}</td>
            </tr>
          ))}
          <tr className="border-t border-slate-300 font-semibold">
            <td className="py-1.5">Cost to company</td>
            <td className="py-1.5 text-right tabular-nums">{formatINR(breakup.monthly_ctc)}</td>
            <td />
          </tr>
        </tbody>
      </table>
      {breakup.warnings.length > 0 && (
        <ul className="rounded-md bg-amber-50 p-3 text-sm text-amber-900">
          {breakup.warnings.map((w) => (
            <li key={w} className="flex gap-2">
              <AlertTriangle className="mt-0.5 size-4 shrink-0" aria-hidden /> {w}
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

export function useBreakup(
  structure: string | undefined,
  annualCtc: string,
  extra: Record<string, unknown> = {},
) {
  const ctc = useDebounced(annualCtc, 400);
  const key = JSON.stringify(extra);
  return useQuery({
    queryKey: ['structure-preview', structure, ctc, key],
    queryFn: () =>
      api<Breakup>(`/payroll/structures/${structure}/preview/`, {
        method: 'POST',
        body: { annual_ctc: ctc, ...extra },
      }),
    enabled: Boolean(structure) && Number(ctc) > 0,
    retry: false,
  });
}

const blankRow = (): StructureRow => ({
  component: '',
  calc_type: 'fixed',
  value: '0',
  base_component: null,
  formula: '',
});

function StructureEditor({
  structure,
  onDone,
}: {
  structure: Structure | null;
  onDone: () => void;
}) {
  const queryClient = useQueryClient();
  const components = useComponents();
  const [name, setName] = useState(structure?.name ?? '');
  const [description, setDescription] = useState(structure?.description ?? '');
  const [rows, setRows] = useState<StructureRow[]>(structure?.lines ?? [blankRow()]);
  const [ctc, setCtc] = useState('600000');
  const heads = (components.data ?? []).filter(
    (c) => !c.is_system && c.is_active && c.kind !== 'deduction',
  );
  const save = useMutation({
    mutationFn: () => {
      const body = {
        name,
        description,
        components: rows.map(({ component, calc_type, value, base_component, formula }) => ({
          component,
          calc_type,
          value: value || '0',
          base_component,
          formula,
        })),
      };
      return structure
        ? api<Structure>(`/payroll/structures/${structure.public_id}/`, { method: 'PATCH', body })
        : api<Structure>('/payroll/structures/', { method: 'POST', body });
    },
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['payroll-structures'] });
      void queryClient.invalidateQueries({ queryKey: ['structure-preview'] });
      onDone();
    },
  });
  const preview = useBreakup(structure?.public_id, ctc);
  const update = (i: number, patch: Partial<StructureRow>) =>
    setRows((rs) => rs.map((r, j) => (j === i ? { ...r, ...patch } : r)));
  return (
    <div className="grid gap-4 xl:grid-cols-5">
      <form
        className="space-y-3 xl:col-span-3"
        onSubmit={(e) => {
          e.preventDefault();
          save.mutate();
        }}
      >
        <ErrorMessage error={save.error} />
        <div className="grid gap-3 sm:grid-cols-2">
          <Field label="Name">
            {(p) => (
              <Input {...p} required value={name} onChange={(e) => setName(e.target.value)} />
            )}
          </Field>
          <Field label="Description">
            {(p) => (
              <Input {...p} value={description} onChange={(e) => setDescription(e.target.value)} />
            )}
          </Field>
        </div>
        <p className="text-xs text-slate-500">
          Formulas can use CTC (monthly CTC) and pay head codes, e.g.{' '}
          <code>max(BASIC * 0.4, 5000)</code> or <code>1600 if CTC &gt;= 20000 else 800</code>.
          Exactly one balancing head takes what is left of CTC after employer PF/ESI.
        </p>
        <div className="space-y-2">
          {rows.map((r, i) => (
            <div
              key={i}
              className="grid grid-cols-12 items-start gap-2 rounded-md border border-slate-200 p-2"
            >
              <Select
                aria-label="Pay head"
                className="col-span-12 sm:col-span-3"
                required
                value={r.component}
                onChange={(e) => update(i, { component: e.target.value })}
              >
                <option value="">Pay head…</option>
                {heads.map((c) => (
                  <option key={c.code} value={c.code}>
                    {c.name}
                  </option>
                ))}
              </Select>
              <Select
                aria-label="Calculation"
                className="col-span-6 sm:col-span-3"
                value={r.calc_type}
                onChange={(e) =>
                  update(i, { calc_type: e.target.value as StructureRow['calc_type'] })
                }
              >
                <option value="fixed">Fixed ₹/month</option>
                <option value="percent_of_ctc">% of CTC</option>
                <option value="percent_of_component">% of pay head</option>
                <option value="formula">Formula</option>
                <option value="balancing">Balancing</option>
              </Select>
              {r.calc_type === 'formula' ? (
                <Input
                  aria-label="Formula"
                  className="col-span-6 font-mono text-xs sm:col-span-5"
                  required
                  value={r.formula}
                  onChange={(e) => update(i, { formula: e.target.value })}
                />
              ) : r.calc_type === 'balancing' ? (
                <span className="col-span-6 self-center text-sm text-slate-500 sm:col-span-5">
                  Remainder of CTC
                </span>
              ) : (
                <>
                  <Input
                    aria-label="Value"
                    className="col-span-3 sm:col-span-2"
                    type="number"
                    step="0.01"
                    min={0}
                    value={r.value}
                    onChange={(e) => update(i, { value: e.target.value })}
                  />
                  {r.calc_type === 'percent_of_component' ? (
                    <Select
                      aria-label="Of pay head"
                      className="col-span-3"
                      required
                      value={r.base_component ?? ''}
                      onChange={(e) => update(i, { base_component: e.target.value || null })}
                    >
                      <option value="">of…</option>
                      {rows
                        .filter((x, j) => j !== i && x.component)
                        .map((x) => (
                          <option key={x.component} value={x.component}>
                            {x.component}
                          </option>
                        ))}
                    </Select>
                  ) : (
                    <span className="col-span-3" />
                  )}
                </>
              )}
              <Button
                type="button"
                variant="ghost"
                size="sm"
                className="col-span-12 justify-self-end sm:col-span-1"
                aria-label="Remove row"
                onClick={() => setRows((rs) => rs.filter((_, j) => j !== i))}
              >
                <Trash2 className="size-4" aria-hidden />
              </Button>
            </div>
          ))}
        </div>
        <div className="flex justify-between gap-2">
          <Button
            type="button"
            variant="secondary"
            size="sm"
            onClick={() => setRows((rs) => [...rs, blankRow()])}
          >
            <Plus className="size-4" aria-hidden /> Add row
          </Button>
          <div className="flex gap-2">
            <Button type="button" variant="secondary" onClick={onDone}>
              Cancel
            </Button>
            <Button type="submit" loading={save.isPending}>
              Save structure
            </Button>
          </div>
        </div>
      </form>
      <div className="xl:col-span-2">
        <Field
          label="Preview for annual CTC (₹)"
          hint={structure ? 'Shows the saved structure' : 'Save the structure to preview it'}
        >
          {(p) => (
            <Input
              {...p}
              type="number"
              min={1}
              value={ctc}
              onChange={(e) => setCtc(e.target.value)}
            />
          )}
        </Field>
        <div className="mt-3">
          {preview.isFetching && !preview.data ? (
            <Spinner />
          ) : preview.error ? (
            <ErrorMessage error={preview.error} />
          ) : preview.data ? (
            <BreakupTable breakup={preview.data} />
          ) : null}
        </div>
      </div>
    </div>
  );
}

export function useStructures() {
  return useQuery({
    queryKey: ['payroll-structures'],
    queryFn: () => api<Structure[]>('/payroll/structures/'),
  });
}

function StructuresTab() {
  const { can } = useAuth();
  const { data, isLoading, error } = useStructures();
  const [editing, setEditing] = useState<Structure | 'new' | null>(null);
  if (editing !== null) {
    return (
      <Card className="p-4">
        <h2 className="mb-3 font-semibold">
          {editing === 'new' ? 'New salary structure' : `Edit ${editing.name}`}
        </h2>
        <StructureEditor
          structure={editing === 'new' ? null : editing}
          onDone={() => setEditing(null)}
        />
      </Card>
    );
  }
  return (
    <Card>
      <CardHeader
        title="Salary structures"
        actions={
          can('payroll.edit', 'company') && (
            <Button size="sm" onClick={() => setEditing('new')}>
              <Plus className="size-4" aria-hidden /> New structure
            </Button>
          )
        }
      />
      {isLoading ? (
        <Spinner />
      ) : error ? (
        <ErrorMessage error={error} />
      ) : !data?.length ? (
        <EmptyState title="No structures yet" />
      ) : (
        <ul className="divide-y divide-slate-100">
          {data.map((s) => (
            <li
              key={s.public_id}
              className="flex flex-wrap items-center justify-between gap-2 px-4 py-3"
            >
              <div>
                <p className="font-medium">
                  {s.name} {!s.is_active && <Badge tone="red">inactive</Badge>}
                </p>
                <p className="text-xs text-slate-500">
                  {s.lines.map((l) => l.name ?? l.component).join(' · ')}
                </p>
              </div>
              {can('payroll.edit', 'company') && (
                <Button size="sm" variant="secondary" onClick={() => setEditing(s)}>
                  Edit
                </Button>
              )}
            </li>
          ))}
        </ul>
      )}
    </Card>
  );
}

// ---------------------------------------------------------------------------- claim categories
type Category = {
  public_id: string;
  code: string;
  name: string;
  monthly_limit: string | null;
  is_taxable: boolean;
  requires_bill: boolean;
  is_active: boolean;
};

function CategoriesTab() {
  const { can } = useAuth();
  const queryClient = useQueryClient();
  const [editing, setEditing] = useState<Category | 'new' | null>(null);
  const { data, isLoading } = useQuery({
    queryKey: ['claim-categories'],
    queryFn: () => api<Category[]>('/payroll/reimbursement-categories/'),
  });
  const current = editing === 'new' ? null : editing;
  const save = useMutation({
    mutationFn: (body: Record<string, unknown>) =>
      current
        ? api(`/payroll/reimbursement-categories/${current.public_id}/`, { method: 'PATCH', body })
        : api('/payroll/reimbursement-categories/', { method: 'POST', body }),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['claim-categories'] });
      setEditing(null);
    },
  });
  const editable = can('reimbursement.edit', 'company');
  return (
    <Card>
      <CardHeader
        title="Claim categories"
        actions={
          editable && (
            <Button size="sm" onClick={() => setEditing('new')}>
              <Plus className="size-4" aria-hidden /> Add category
            </Button>
          )
        }
      />
      {isLoading ? (
        <Spinner />
      ) : (
        <Table>
          <thead className="bg-slate-50">
            <tr>
              <Th>Category</Th>
              <Th className="text-right">Monthly limit</Th>
              <Th>Bill needed</Th>
              <Th>Taxable</Th>
              <Th />
            </tr>
          </thead>
          <tbody className="divide-y divide-slate-100">
            {data?.map((c) => (
              <tr key={c.public_id}>
                <Td>
                  {c.name} <span className="font-mono text-xs text-slate-500">{c.code}</span>{' '}
                  {!c.is_active && <Badge tone="red">inactive</Badge>}
                </Td>
                <Td className="text-right">
                  {c.monthly_limit ? formatINR(c.monthly_limit) : 'No limit'}
                </Td>
                <Td>{c.requires_bill ? 'Yes' : 'No'}</Td>
                <Td>{c.is_taxable ? 'Yes' : 'No'}</Td>
                <Td className="text-right">
                  {editable && (
                    <Button size="sm" variant="ghost" onClick={() => setEditing(c)}>
                      Edit
                    </Button>
                  )}
                </Td>
              </tr>
            ))}
          </tbody>
        </Table>
      )}
      <Dialog
        open={editing !== null}
        onClose={() => setEditing(null)}
        title={current ? `Edit ${current.name}` : 'New claim category'}
      >
        <form
          className="space-y-3"
          onSubmit={(e) => {
            e.preventDefault();
            const f = new FormData(e.currentTarget);
            save.mutate({
              ...(current ? {} : { code: String(f.get('code')).toUpperCase() }),
              name: f.get('name'),
              monthly_limit: f.get('monthly_limit') || null,
              requires_bill: f.get('requires_bill') === 'on',
              is_taxable: f.get('is_taxable') === 'on',
              is_active: f.get('is_active') === 'on',
            });
          }}
        >
          <ErrorMessage error={save.error} />
          <div className="grid gap-3 sm:grid-cols-2">
            <Field label="Code">
              {(p) => (
                <Input
                  {...p}
                  name="code"
                  required
                  defaultValue={current?.code}
                  disabled={Boolean(current)}
                />
              )}
            </Field>
            <Field label="Name">
              {(p) => <Input {...p} name="name" required defaultValue={current?.name} />}
            </Field>
            <Field label="Monthly limit (₹)" hint="Blank for no limit">
              {(p) => (
                <Input
                  {...p}
                  name="monthly_limit"
                  type="number"
                  min={0}
                  step="0.01"
                  defaultValue={current?.monthly_limit ?? ''}
                />
              )}
            </Field>
          </div>
          {(
            [
              ['requires_bill', 'Bill required', current?.requires_bill ?? true],
              ['is_taxable', 'Taxable when paid', current?.is_taxable ?? false],
              ['is_active', 'Active', current?.is_active ?? true],
            ] as const
          ).map(([k, l, v]) => (
            <label key={k} className="flex items-center gap-2 text-sm">
              <input type="checkbox" name={k} defaultChecked={v} className="size-4" /> {l}
            </label>
          ))}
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

// ---------------------------------------------------------------------------- statutory rules
type RuleRow = Record<string, unknown> & {
  version: number;
  verified_on: string | null;
  effective_from: string;
  effective_to: string | null;
  source_note: string;
};
type Rules = {
  unverified: Record<string, number>;
  pf: RuleRow[];
  esi: RuleRow[];
  pt: RuleRow[];
  lwf: RuleRow[];
};

const RULE_COLUMNS: Record<'pf' | 'esi' | 'pt' | 'lwf', [string, string][]> = {
  pf: [
    ['employee_rate', 'Employee %'],
    ['employer_epf_rate', 'EPF %'],
    ['employer_eps_rate', 'EPS %'],
    ['edli_rate', 'EDLI %'],
    ['admin_charge_rate', 'Admin %'],
    ['wage_ceiling', 'Ceiling ₹'],
  ],
  esi: [
    ['employee_rate', 'Employee %'],
    ['employer_rate', 'Employer %'],
    ['wage_ceiling', 'Ceiling ₹'],
    ['employee_exempt_daily_wage', 'Exempt ₹/day'],
  ],
  pt: [
    ['state', 'State'],
    ['gender', 'Gender'],
    ['basis', 'Basis'],
    ['wage_from', 'From ₹'],
    ['wage_to', 'To ₹'],
    ['amount', 'Amount ₹'],
  ],
  lwf: [
    ['state', 'State'],
    ['basis', 'Basis'],
    ['employee_value', 'Employee'],
    ['employer_value', 'Employer'],
    ['deduction_months', 'Months'],
  ],
};

function RulesTab() {
  const { data, isLoading, error } = useQuery({
    queryKey: ['statutory-rules'],
    queryFn: () => api<Rules>('/payroll/statutory-rules/'),
  });
  if (isLoading) return <Spinner />;
  if (!data) return <ErrorMessage error={error} />;
  const unverified = Object.values(data.unverified).reduce((a, b) => a + b, 0);
  return (
    <div className="space-y-4">
      {unverified > 0 && (
        <div
          role="alert"
          className="flex gap-2 rounded-md border border-amber-300 bg-amber-50 p-3 text-sm text-amber-900"
        >
          <AlertTriangle className="mt-0.5 size-4 shrink-0" aria-hidden />
          {unverified} rule row(s) have not been verified against the official notification yet. A
          platform admin verifies them in the admin console.
        </div>
      )}
      {(['pf', 'esi', 'pt', 'lwf'] as const).map((key) => (
        <Card key={key}>
          <CardHeader
            title={
              {
                pf: 'Provident fund',
                esi: 'ESI',
                pt: 'Professional tax',
                lwf: 'Labour welfare fund',
              }[key]
            }
          />
          <Table>
            <thead className="bg-slate-50">
              <tr>
                {RULE_COLUMNS[key].map(([, l]) => (
                  <Th key={l}>{l}</Th>
                ))}
                <Th>Effective</Th>
                <Th>Version</Th>
                <Th>Verified</Th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {data[key].map((r, i) => (
                <tr key={i}>
                  {RULE_COLUMNS[key].map(([k]) => (
                    <Td key={k} className="tabular-nums">
                      {r[k] === null || r[k] === undefined ? '—' : String(r[k])}
                    </Td>
                  ))}
                  <Td>
                    {formatDate(r.effective_from)}
                    {r.effective_to ? ` – ${formatDate(r.effective_to)}` : ' onwards'}
                  </Td>
                  <Td>v{r.version}</Td>
                  <Td>
                    {r.verified_on ? (
                      formatDate(r.verified_on)
                    ) : (
                      <Badge tone="amber">unverified</Badge>
                    )}
                  </Td>
                </tr>
              ))}
            </tbody>
          </Table>
        </Card>
      ))}
    </div>
  );
}
