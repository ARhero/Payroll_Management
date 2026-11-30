import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Upload } from 'lucide-react';
import { useEffect, useState } from 'react';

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
  Spinner,
  statusTone,
  Tabs,
} from '@/components/ui';
import { api } from '@/lib/api';
import { cn } from '@/lib/cn';
import { formatDate, formatINR, formatMonth } from '@/lib/format';

import { useDebounced } from '../employees/hooks';
import type { FBP, Head, MyDeclaration, Projection, Rules, TaxResult } from './types';

type Tab = 'declaration' | 'proofs' | 'calculator' | 'fbp' | 'form16';

export function MyTaxPage() {
  const [tab, setTab] = useState<Tab>('declaration');
  return (
    <>
      <PageHeader
        title="My income tax"
        description="Choose your regime, declare investments, upload proofs and see how much tax is deducted."
      />
      <Tabs<Tab>
        value={tab}
        onChange={setTab}
        tabs={[
          { value: 'declaration', label: 'Declaration' },
          { value: 'proofs', label: 'Proofs' },
          { value: 'calculator', label: 'Old vs new regime' },
          { value: 'fbp', label: 'Flexible benefits' },
          { value: 'form16', label: 'Form 16' },
        ]}
      />
      {tab === 'declaration' && <DeclarationTab />}
      {tab === 'proofs' && <ProofsTab />}
      {tab === 'calculator' && <CalculatorTab />}
      {tab === 'fbp' && <FBPTab />}
      {tab === 'form16' && <MyForm16 />}
    </>
  );
}

export function useMyDeclaration() {
  return useQuery({
    queryKey: ['my-tax-declaration'],
    queryFn: () => api<MyDeclaration>('/me/tax/declaration/'),
  });
}

export function useRules(fy: number | undefined) {
  return useQuery({
    queryKey: ['tax-rules', fy],
    queryFn: () => api<Rules>('/tax/rules/', { query: { fy } }),
    enabled: fy !== undefined,
  });
}

/** Limit text for a head, e.g. "up to ₹25,000 (₹50,000 for senior citizens)". */
export function limitText(h: Head) {
  const parts: string[] = [];
  if (h.max_amount) parts.push(`up to ${formatINR(h.max_amount, { whole: true })}`);
  if (h.senior_max_amount)
    parts.push(
      `${formatINR(h.senior_max_amount, { whole: true })} if ${h.senior_basis === 'parents' ? 'parents are' : 'you are a'} senior citizen${h.senior_basis === 'parents' ? 's' : ''}`,
    );
  if (h.group_limit)
    parts.push(`shares a ${formatINR(h.group_limit, { whole: true })} limit with PF`);
  return parts.join('; ');
}

// ---------------------------------------------------------------------------- declaration
function DeclarationTab() {
  const queryClient = useQueryClient();
  const decl = useMyDeclaration();
  const rules = useRules(decl.data?.fy);
  const [regime, setRegime] = useState<'old' | 'new'>('new');
  const [amounts, setAmounts] = useState<Record<string, string>>({});
  const [parentsSenior, setParentsSenior] = useState(false);
  const [metro, setMetro] = useState(false);
  const [landlord, setLandlord] = useState({ name: '', pan: '' });
  useEffect(() => {
    if (!decl.data) return;
    setRegime(decl.data.regime);
    setAmounts(
      Object.fromEntries(decl.data.items.map((i) => [i.head, String(Number(i.declared_amount))])),
    );
    setParentsSenior(
      Boolean(decl.data.items.find((i) => i.head === 'C80D_PARENTS')?.details.parents_senior),
    );
    setMetro(decl.data.rent_metro);
    setLandlord({ name: decl.data.landlord_name, pan: decl.data.landlord_pan ?? '' });
  }, [decl.data]);
  const save = useMutation({
    mutationFn: (submit: boolean) =>
      api<MyDeclaration>('/me/tax/declaration/', {
        method: 'PUT',
        body: {
          fy: decl.data?.fy,
          regime,
          rent_metro: metro,
          landlord_name: landlord.name,
          landlord_pan: landlord.pan.toUpperCase(),
          items: Object.entries(amounts).map(([head, v]) => ({
            head,
            declared_amount: v || '0',
            details: head === 'C80D_PARENTS' ? { parents_senior: parentsSenior } : {},
          })),
          submit,
        },
      }),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['my-tax-declaration'] });
      void queryClient.invalidateQueries({ queryKey: ['my-tax-projection'] });
    },
  });
  if (decl.isLoading || rules.isLoading) return <Spinner />;
  if (!decl.data || !rules.data) return <ErrorMessage error={decl.error ?? rules.error} />;
  const d = decl.data;
  const locked = d.status === 'verified' || !d.window.declarations_open;
  const heads = rules.data.heads.filter((h) => h.kind !== 'auto' && !h.system);
  const oldOnly = regime === 'new';
  return (
    <div className="space-y-4">
      <Card className="p-4">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <p className="text-sm text-slate-600">
            Financial year {d.fy_label} ·{' '}
            <Badge
              tone={statusTone(
                d.status === 'verified'
                  ? 'verified'
                  : d.status === 'submitted'
                    ? 'pending'
                    : 'draft',
              )}
            >
              {d.status}
            </Badge>
            {d.window.declaration_deadline &&
              ` · declare by ${formatDate(d.window.declaration_deadline)}`}
          </p>
          {!d.window.declarations_open && <Badge tone="amber">declaration window closed</Badge>}
        </div>
        <fieldset disabled={locked} className="mt-4">
          <legend className="mb-2 text-sm font-medium">Tax regime</legend>
          <div className="grid gap-2 sm:grid-cols-2">
            {d.regimes.map((r) => (
              <label
                key={r.code}
                className={cn(
                  'flex cursor-pointer items-start gap-3 rounded-md border p-3 text-sm',
                  regime === r.code ? 'border-indigo-500 bg-indigo-50' : 'border-slate-200',
                )}
              >
                <input
                  type="radio"
                  name="regime"
                  className="mt-1"
                  checked={regime === r.code}
                  onChange={() => setRegime(r.code)}
                />
                <span>
                  <span className="font-medium">{r.label}</span>
                  {r.code === d.default_regime && (
                    <span className="ml-1 text-xs text-slate-500">(default)</span>
                  )}
                  <span className="block text-xs text-slate-500">
                    {r.code === 'new'
                      ? 'Lower rates, standard deduction only.'
                      : 'Higher rates, but investments, HRA and home loan interest reduce tax.'}
                  </span>
                </span>
              </label>
            ))}
          </div>
        </fieldset>
      </Card>
      <Card>
        <CardHeader title="Investments and exemptions" />
        {oldOnly && (
          <p className="px-4 pt-3 text-sm text-amber-800">
            These only count under the old regime. You can still fill them in to compare.
          </p>
        )}
        <fieldset disabled={locked} className="divide-y divide-slate-100">
          {heads.map((h) => (
            <div key={h.code} className="grid items-start gap-2 px-4 py-3 sm:grid-cols-3">
              <div className="sm:col-span-2">
                <p className="text-sm font-medium">
                  {h.name}{' '}
                  <span className="font-mono text-xs text-slate-500">{h.section_label}</span>
                </p>
                <p className="text-xs text-slate-500">
                  {[limitText(h), h.help_text].filter(Boolean).join(' · ')}
                </p>
                {h.code === 'HRA' && (
                  <div className="mt-2 grid gap-2 sm:grid-cols-3">
                    <label className="flex items-center gap-2 text-sm">
                      <input
                        type="checkbox"
                        checked={metro}
                        onChange={(e) => setMetro(e.target.checked)}
                        className="size-4"
                      />{' '}
                      Metro city
                    </label>
                    <Input
                      aria-label="Landlord name"
                      placeholder="Landlord name"
                      value={landlord.name}
                      onChange={(e) => setLandlord({ ...landlord, name: e.target.value })}
                    />
                    <Input
                      aria-label="Landlord PAN"
                      placeholder="Landlord PAN"
                      maxLength={10}
                      value={landlord.pan}
                      onChange={(e) => setLandlord({ ...landlord, pan: e.target.value })}
                    />
                  </div>
                )}
                {h.code === 'C80D_PARENTS' && (
                  <label className="mt-2 flex items-center gap-2 text-sm">
                    <input
                      type="checkbox"
                      checked={parentsSenior}
                      onChange={(e) => setParentsSenior(e.target.checked)}
                      className="size-4"
                    />{' '}
                    Parents are senior citizens
                  </label>
                )}
              </div>
              <Input
                aria-label={`${h.name} (annual ₹)`}
                type="number"
                min={0}
                step="1"
                placeholder={h.code === 'HRA' ? 'Annual rent ₹' : 'Annual ₹'}
                value={amounts[h.code] ?? ''}
                onChange={(e) => setAmounts({ ...amounts, [h.code]: e.target.value })}
              />
            </div>
          ))}
        </fieldset>
      </Card>
      <PreviousEmployment decl={d} disabled={locked} />
      <ErrorMessage error={save.error} />
      {save.isSuccess && (
        <p role="status" className="text-sm text-emerald-700">
          Saved.
        </p>
      )}
      {!locked && (
        <div className="flex justify-end gap-2">
          <Button
            variant="secondary"
            onClick={() => save.mutate(false)}
            loading={save.isPending && save.variables === false}
          >
            Save draft
          </Button>
          <Button
            onClick={() => save.mutate(true)}
            loading={save.isPending && save.variables === true}
          >
            {d.status === 'draft' ? 'Submit declaration' : 'Save changes'}
          </Button>
        </div>
      )}
    </div>
  );
}

function PreviousEmployment({ decl, disabled }: { decl: MyDeclaration; disabled: boolean }) {
  const queryClient = useQueryClient();
  const [open, setOpen] = useState(Boolean(decl.previous_employment));
  const save = useMutation({
    mutationFn: (body: Record<string, unknown>) =>
      api('/me/tax/previous-employment/', { method: 'PUT', body }),
    onSuccess: () => void queryClient.invalidateQueries({ queryKey: ['my-tax-declaration'] }),
  });
  const p = decl.previous_employment;
  return (
    <Card>
      <CardHeader
        title="Previous employer this year"
        actions={
          !open &&
          !disabled && (
            <Button size="sm" variant="secondary" onClick={() => setOpen(true)}>
              Add
            </Button>
          )
        }
      />
      {open ? (
        <form
          className="grid gap-3 p-4 sm:grid-cols-3"
          onSubmit={(e) => {
            e.preventDefault();
            const f = Object.fromEntries(new FormData(e.currentTarget).entries());
            save.mutate({ ...f, fy: decl.fy });
          }}
        >
          <fieldset disabled={disabled} className="contents">
            <Field label="Employer">
              {(a) => (
                <Input {...a} name="employer_name" required defaultValue={p?.employer_name} />
              )}
            </Field>
            <Field label="Taxable salary (₹)">
              {(a) => (
                <Input
                  {...a}
                  name="taxable_salary"
                  type="number"
                  min={0}
                  required
                  defaultValue={p?.taxable_salary}
                />
              )}
            </Field>
            <Field label="Tax deducted (₹)">
              {(a) => (
                <Input {...a} name="tds" type="number" min={0} defaultValue={p?.tds ?? '0'} />
              )}
            </Field>
            <Field label="Provident fund (₹)">
              {(a) => (
                <Input
                  {...a}
                  name="provident_fund"
                  type="number"
                  min={0}
                  defaultValue={p?.provident_fund ?? '0'}
                />
              )}
            </Field>
            <Field label="Professional tax (₹)">
              {(a) => (
                <Input
                  {...a}
                  name="professional_tax"
                  type="number"
                  min={0}
                  defaultValue={p?.professional_tax ?? '0'}
                />
              )}
            </Field>
            <div className="flex items-end">
              {!disabled && (
                <Button type="submit" loading={save.isPending}>
                  Save
                </Button>
              )}
            </div>
          </fieldset>
          <div className="sm:col-span-3">
            <ErrorMessage error={save.error} />
          </div>
        </form>
      ) : (
        <p className="p-4 text-sm text-slate-500">
          Joined mid-year? Add what your previous employer paid and deducted so your TDS is right.
        </p>
      )}
    </Card>
  );
}

// ---------------------------------------------------------------------------- proofs
function ProofsTab() {
  const queryClient = useQueryClient();
  const decl = useMyDeclaration();
  const rules = useRules(decl.data?.fy);
  const upload = useMutation({
    mutationFn: (fd: FormData) => api('/me/tax/proofs/', { method: 'POST', form: fd }),
    onSuccess: () => void queryClient.invalidateQueries({ queryKey: ['my-tax-declaration'] }),
  });
  if (decl.isLoading || rules.isLoading) return <Spinner />;
  if (!decl.data || !rules.data) return <ErrorMessage error={decl.error ?? rules.error} />;
  const d = decl.data;
  const names = Object.fromEntries(rules.data.heads.map((h) => [h.code, h]));
  const items = d.items.filter((i) => Number(i.declared_amount) > 0);
  return (
    <Card>
      <CardHeader title={`Proofs for FY ${d.fy_label}`} />
      {!d.window.proofs_open && (
        <p className="px-4 pt-3 text-sm text-amber-800">
          Proof submission is not open yet. Payroll will tell you when it opens.
        </p>
      )}
      <ErrorMessage error={upload.error} />
      {!items.length ? (
        <EmptyState title="Nothing declared yet">
          Declare investments first, then upload proofs here.
        </EmptyState>
      ) : (
        <ul className="divide-y divide-slate-100">
          {items.map((i) => (
            <li key={i.head} className="space-y-2 px-4 py-3">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <p className="text-sm font-medium">
                  {names[i.head]?.name ?? i.head} · declared{' '}
                  {formatINR(i.declared_amount, { whole: true })}
                  {i.verified_amount !== null && (
                    <span className="text-emerald-700">
                      {' '}
                      · verified {formatINR(i.verified_amount, { whole: true })}
                    </span>
                  )}
                </p>
                {d.window.proofs_open && names[i.head]?.requires_proof !== false && (
                  <form
                    className="flex flex-wrap items-center gap-2"
                    onSubmit={(e) => {
                      e.preventDefault();
                      const fd = new FormData(e.currentTarget);
                      fd.append('head', i.head);
                      fd.append('fy', String(d.fy));
                      upload.mutate(fd, { onSuccess: () => (e.target as HTMLFormElement).reset() });
                    }}
                  >
                    <Input
                      aria-label={`Proof amount for ${i.head}`}
                      name="amount"
                      type="number"
                      min={1}
                      required
                      className="h-8 w-32"
                      defaultValue={Number(i.declared_amount)}
                    />
                    <Input
                      aria-label={`Proof file for ${i.head}`}
                      name="file"
                      type="file"
                      accept=".pdf,image/*"
                      required
                      className="h-8 w-56 py-1"
                    />
                    <Button size="sm" type="submit" loading={upload.isPending}>
                      <Upload className="size-4" aria-hidden /> Upload
                    </Button>
                  </form>
                )}
              </div>
              {i.proofs.map((p) => (
                <p key={p.public_id} className="text-xs text-slate-600">
                  Proof of {formatINR(p.amount, { whole: true })} ·{' '}
                  <Badge
                    tone={
                      p.status === 'accepted' ? 'green' : p.status === 'rejected' ? 'red' : 'amber'
                    }
                  >
                    {p.status}
                  </Badge>
                  {p.accepted_amount &&
                    p.status === 'accepted' &&
                    p.accepted_amount !== p.amount &&
                    ` accepted ${formatINR(p.accepted_amount, { whole: true })}`}
                  {p.remarks && ` · ${p.remarks}`}
                </p>
              ))}
            </li>
          ))}
        </ul>
      )}
    </Card>
  );
}

// ---------------------------------------------------------------------------- calculator
const ROWS: [keyof TaxResult, string][] = [
  ['gross_salary', 'Gross salary'],
  ['exemptions', 'Exemptions (HRA, LTA)'],
  ['standard_deduction', 'Standard deduction'],
  ['deductions', 'Deductions (80C, 80D, …)'],
  ['taxable_income', 'Taxable income'],
  ['tax_on_income', 'Tax on income'],
  ['rebate', 'Rebate'],
  ['surcharge', 'Surcharge'],
  ['cess', 'Cess'],
  ['total_tax', 'Tax for the year'],
  ['tds_till_date', 'Already deducted'],
  ['monthly_tds', 'Monthly TDS from now'],
];

export function RegimeComparison({ data }: { data: Projection }) {
  const old = data.results.old;
  const neu = data.results.new;
  const better =
    Number(old.total_tax) < Number(neu.total_tax)
      ? 'old'
      : Number(neu.total_tax) < Number(old.total_tax)
        ? 'new'
        : null;
  return (
    <div>
      <table className="w-full text-sm">
        <thead>
          <tr className="text-left text-xs uppercase tracking-wide text-slate-500">
            <th className="px-4 py-2" />
            {(['old', 'new'] as const).map((r) => (
              <th key={r} className="px-4 py-2 text-right">
                {r === 'old' ? 'Old regime' : 'New regime'}
                {data.chosen === r && <Badge tone="blue">your choice</Badge>}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {ROWS.map(([key, label]) => (
            <tr
              key={key}
              className={cn('border-t border-slate-100', key === 'total_tax' && 'font-semibold')}
            >
              <td className="px-4 py-1.5">{label}</td>
              <td className="px-4 py-1.5 text-right tabular-nums">
                {formatINR(String(old[key]), { whole: true })}
              </td>
              <td className="px-4 py-1.5 text-right tabular-nums">
                {formatINR(String(neu[key]), { whole: true })}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
      {better && (
        <p className="m-4 rounded-md bg-emerald-50 p-3 text-sm text-emerald-900" role="status">
          The {better} regime saves{' '}
          {formatINR(Math.abs(Number(old.total_tax) - Number(neu.total_tax)), { whole: true })} this
          year on these figures.
        </p>
      )}
    </div>
  );
}

function CalculatorTab() {
  const decl = useMyDeclaration();
  const rules = useRules(decl.data?.fy);
  const [what, setWhat] = useState<Record<string, string>>({});
  const [rent, setRent] = useState('');
  const debounced = useDebounced({ what, rent }, 400);
  const changed = Object.keys(debounced.what).length > 0 || debounced.rent !== '';
  const saved = useQuery({
    queryKey: ['my-tax-projection'],
    queryFn: () => api<Projection>('/me/tax/projection/'),
  });
  const whatIf = useQuery({
    queryKey: ['my-tax-whatif', debounced],
    queryFn: () =>
      api<Projection>('/me/tax/projection/', {
        method: 'POST',
        body: {
          claims: debounced.what,
          ...(debounced.rent !== '' ? { rent_paid: debounced.rent } : {}),
        },
      }),
    enabled: changed,
    placeholderData: (prev) => prev,
  });
  const data = changed && whatIf.data ? whatIf.data : saved.data;
  if (saved.isLoading) return <Spinner />;
  if (!data) return <ErrorMessage error={saved.error} />;
  const amounts = Object.fromEntries(
    (decl.data?.items ?? []).map((i) => [i.head, i.declared_amount]),
  );
  const heads = (rules.data?.heads ?? []).filter((h) => h.kind === 'deduction');
  return (
    <div className="grid gap-4 lg:grid-cols-5">
      <Card className="lg:col-span-3">
        <CardHeader title={`FY ${data.fy_label} estimate`} />
        <p className="px-4 pt-3 text-xs text-slate-500">
          Salary paid so far plus your current salary for the remaining {data.months_remaining}{' '}
          month(s). Actual TDS is worked out each payroll month.
        </p>
        <RegimeComparison data={data} />
        {saved.data?.latest_run && (
          <p className="px-4 pb-4 text-xs text-slate-500">
            {formatMonth(saved.data.latest_run.month)} payroll:{' '}
            {formatINR(saved.data.latest_run.monthly_tds)} deducted under the{' '}
            {saved.data.latest_run.regime} regime;{' '}
            {formatINR(saved.data.latest_run.tds_till_date, { whole: true })} deducted before that.
          </p>
        )}
      </Card>
      <Card className="lg:col-span-2">
        <CardHeader title="Try other amounts" />
        <div className="space-y-3 p-4">
          <p className="text-xs text-slate-500">
            Nothing here is saved. Change the declaration tab to make it count.
          </p>
          <Field label="Annual rent (₹)">
            {(p) => (
              <Input
                {...p}
                type="number"
                min={0}
                placeholder={amounts.HRA ? String(Number(amounts.HRA)) : '0'}
                value={rent}
                onChange={(e) => setRent(e.target.value)}
              />
            )}
          </Field>
          {heads.map((h) => (
            <Field key={h.code} label={`${h.name} (₹)`} hint={limitText(h)}>
              {(p) => (
                <Input
                  {...p}
                  type="number"
                  min={0}
                  placeholder={amounts[h.code] ? String(Number(amounts[h.code])) : '0'}
                  value={what[h.code] ?? ''}
                  onChange={(e) => {
                    const next = { ...what };
                    if (e.target.value === '') delete next[h.code];
                    else next[h.code] = e.target.value;
                    setWhat(next);
                  }}
                />
              )}
            </Field>
          ))}
          {changed && (
            <Button
              variant="secondary"
              size="sm"
              onClick={() => {
                setWhat({});
                setRent('');
              }}
            >
              Back to my declaration
            </Button>
          )}
          <ErrorMessage error={whatIf.error} />
        </div>
      </Card>
    </div>
  );
}

// ---------------------------------------------------------------------------- FBP
function FBPTab() {
  const queryClient = useQueryClient();
  const { data, isLoading, error } = useQuery({
    queryKey: ['my-fbp'],
    queryFn: () => api<FBP>('/me/tax/fbp/'),
  });
  const [amounts, setAmounts] = useState<Record<string, string>>({});
  const save = useMutation({
    mutationFn: () => api<FBP>('/me/tax/fbp/', { method: 'PUT', body: { amounts } }),
    onSuccess: (d) => {
      queryClient.setQueryData(['my-fbp'], d);
      setAmounts({});
    },
  });
  if (isLoading) return <Spinner />;
  if (!data) return <ErrorMessage error={error} />;
  if (!data.enabled || !data.heads.length)
    return (
      <Card>
        <EmptyState title="Flexible benefits are not offered by your company" />
      </Card>
    );
  return (
    <Card>
      <CardHeader title={`Flexible benefits · FY ${data.fy_label}`} />
      <p className="px-4 pt-3 text-sm text-slate-600">
        Move part of your special allowance into these benefits. You are paid them tax-free when you
        claim with bills; anything unclaimed by March is paid with tax.
        {!data.window_open && ' The allocation window is closed.'}
      </p>
      <ErrorMessage error={save.error} />
      <ul className="divide-y divide-slate-100">
        {data.heads.map((h) => (
          <li key={h.code} className="grid items-center gap-2 px-4 py-3 sm:grid-cols-3">
            <div className="sm:col-span-2">
              <p className="text-sm font-medium">{h.name}</p>
              <p className="text-xs text-slate-500">
                Up to {formatINR(h.annual_limit, { whole: true })} a year · allocated{' '}
                {formatINR(h.allocated, { whole: true })}
                {h.effective_from && ` from ${formatMonth(h.effective_from.slice(0, 7))}`} · claimed{' '}
                {formatINR(h.claimed, { whole: true })}
              </p>
            </div>
            {data.window_open && (
              <Input
                aria-label={`${h.name} allocation (₹ for the rest of the year)`}
                type="number"
                min={0}
                max={Number(h.annual_limit)}
                placeholder={String(Number(h.allocated))}
                value={amounts[h.code] ?? ''}
                onChange={(e) => setAmounts({ ...amounts, [h.code]: e.target.value })}
              />
            )}
          </li>
        ))}
      </ul>
      {data.window_open && (
        <div className="flex justify-end p-4">
          <Button
            onClick={() => save.mutate()}
            disabled={!Object.keys(amounts).length}
            loading={save.isPending}
          >
            Save allocation
          </Button>
        </div>
      )}
    </Card>
  );
}

// ---------------------------------------------------------------------------- Form 16
type MyF16 = {
  public_id: string;
  fy: number;
  has_part_a: boolean;
  has_part_b: boolean;
  summary: { total_tax?: string; tds?: string };
};

function MyForm16() {
  const { data, isLoading, error } = useQuery({
    queryKey: ['my-form16'],
    queryFn: () => api<MyF16[]>('/me/form16/'),
  });
  const open = useMutation({
    mutationFn: ({ id, part }: { id: string; part: 'a' | 'b' }) =>
      api<{ url: string }>(`/me/form16/${id}/`, { query: { part } }),
    onSuccess: ({ url }) => window.open(url, '_blank', 'noopener'),
  });
  if (isLoading) return <Spinner />;
  if (error) return <ErrorMessage error={error} />;
  return (
    <Card>
      <CardHeader title="Form 16" />
      <ErrorMessage error={open.error} />
      {!data?.length ? (
        <EmptyState title="No Form 16 yet">
          Your employer issues Form 16 after the financial year ends.
        </EmptyState>
      ) : (
        <ul className="divide-y divide-slate-100">
          {data.map((f) => (
            <li
              key={f.public_id}
              className="flex flex-wrap items-center justify-between gap-2 px-4 py-3 text-sm"
            >
              <span>
                FY {f.fy}-{String((f.fy + 1) % 100).padStart(2, '0')}
                {f.summary.tds && (
                  <span className="text-slate-500">
                    {' '}
                    · tax deducted {formatINR(f.summary.tds, { whole: true })}
                  </span>
                )}
              </span>
              <span className="flex gap-2">
                {f.has_part_a && (
                  <Button
                    size="sm"
                    variant="secondary"
                    onClick={() => open.mutate({ id: f.public_id, part: 'a' })}
                  >
                    Part A
                  </Button>
                )}
                {f.has_part_b && (
                  <Button
                    size="sm"
                    variant="secondary"
                    onClick={() => open.mutate({ id: f.public_id, part: 'b' })}
                  >
                    Part B
                  </Button>
                )}
              </span>
            </li>
          ))}
        </ul>
      )}
    </Card>
  );
}
