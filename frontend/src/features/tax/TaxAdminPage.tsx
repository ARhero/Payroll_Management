import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { AlertTriangle, Plus } from 'lucide-react';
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
  statusTone,
  Table,
  Tabs,
  Td,
  Th,
} from '@/components/ui';
import { api, type Paginated } from '@/lib/api';
import { formatDate, formatINR } from '@/lib/format';

import { useDebounced } from '../employees/hooks';
import { todayIso } from '../time/shared';
import type { EmpRef } from '../payroll/types';
import { limitText, useRules } from './MyTaxPage';
import type { Declaration, Proof, TaxWindow } from './types';

type Tab = 'declarations' | 'settings' | 'fbp' | 'rules';

function currentFY() {
  const [year, month] = todayIso().split('-').map(Number) as [number, number];
  return month >= 4 ? year : year - 1;
}

export function TaxAdminPage() {
  const [tab, setTab] = useState<Tab>('declarations');
  const [fy, setFy] = useState(currentFY());
  return (
    <>
      <PageHeader
        title="Income tax"
        description="Employee declarations and proofs, declaration windows, flexible benefits and tax rules."
        actions={
          <Select
            aria-label="Financial year"
            className="h-9 w-36"
            value={fy}
            onChange={(e) => setFy(Number(e.target.value))}
          >
            {[currentFY() + 1, currentFY(), currentFY() - 1].map((y) => (
              <option key={y} value={y}>
                FY {y}-{String((y + 1) % 100).padStart(2, '0')}
              </option>
            ))}
          </Select>
        }
      />
      <Tabs<Tab>
        value={tab}
        onChange={setTab}
        tabs={[
          { value: 'declarations', label: 'Declarations & proofs' },
          { value: 'settings', label: 'Windows' },
          { value: 'fbp', label: 'Flexible benefits' },
          { value: 'rules', label: 'Tax rules' },
        ]}
      />
      {tab === 'declarations' && <DeclarationsTab fy={fy} />}
      {tab === 'settings' && <SettingsTab />}
      {tab === 'fbp' && <FBPTab fy={fy} />}
      {tab === 'rules' && <RulesTab fy={fy} />}
    </>
  );
}

// ---------------------------------------------------------------------------- declarations
type Row = {
  public_id: string;
  employee: EmpRef;
  regime: string;
  status: string;
  submitted_at: string | null;
  pending_proofs: number;
};

function DeclarationsTab({ fy }: { fy: number }) {
  const [q, setQ] = useState('');
  const [status, setStatus] = useState('');
  const [pending, setPending] = useState(false);
  const [page, setPage] = useState(1);
  const [selected, setSelected] = useState<string | null>(null);
  const search = useDebounced(q);
  const { data, isLoading, error } = useQuery({
    queryKey: ['tax-declarations', fy, search, status, pending, page],
    queryFn: () =>
      api<Paginated<Row>>('/tax/declarations/', {
        query: { fy, q: search, status, pending_proofs: pending ? 1 : undefined, page },
      }),
    placeholderData: (prev) => prev,
  });
  return (
    <Card>
      <div className="grid gap-3 border-b border-slate-200 p-4 sm:grid-cols-3">
        <Input
          aria-label="Search employees"
          placeholder="Search name or code"
          value={q}
          onChange={(e) => {
            setQ(e.target.value);
            setPage(1);
          }}
        />
        <Select
          aria-label="Status"
          value={status}
          onChange={(e) => {
            setStatus(e.target.value);
            setPage(1);
          }}
        >
          <option value="">Any status</option>
          <option value="draft">Draft</option>
          <option value="submitted">Submitted</option>
          <option value="verified">Verified</option>
        </Select>
        <label className="flex items-center gap-2 text-sm">
          <input
            type="checkbox"
            className="size-4"
            checked={pending}
            onChange={(e) => {
              setPending(e.target.checked);
              setPage(1);
            }}
          />{' '}
          Proofs waiting for review
        </label>
      </div>
      {isLoading ? (
        <Spinner />
      ) : error ? (
        <ErrorMessage error={error} />
      ) : !data?.results.length ? (
        <EmptyState title="No declarations" />
      ) : (
        <>
          <Table>
            <thead className="bg-slate-50">
              <tr>
                <Th>Employee</Th>
                <Th>Regime</Th>
                <Th>Status</Th>
                <Th className="hidden md:table-cell">Submitted</Th>
                <Th className="text-right">Proofs to review</Th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {data.results.map((r) => (
                <tr key={r.public_id} className="hover:bg-slate-50">
                  <Td>
                    <button
                      type="button"
                      className="text-left font-medium text-indigo-700 hover:underline"
                      onClick={() => setSelected(r.public_id)}
                    >
                      {r.employee.name}
                    </button>
                    <span className="block text-xs text-slate-500">{r.employee.employee_code}</span>
                  </Td>
                  <Td className="capitalize">{r.regime}</Td>
                  <Td>
                    <Badge
                      tone={
                        r.status === 'verified'
                          ? 'green'
                          : r.status === 'submitted'
                            ? 'blue'
                            : 'gray'
                      }
                    >
                      {r.status}
                    </Badge>
                  </Td>
                  <Td className="hidden md:table-cell">
                    {r.submitted_at ? formatDate(r.submitted_at) : '—'}
                  </Td>
                  <Td className="text-right">
                    {r.pending_proofs ? <Badge tone="amber">{r.pending_proofs}</Badge> : '—'}
                  </Td>
                </tr>
              ))}
            </tbody>
          </Table>
          <Pagination page={page} pageSize={50} count={data.count} onPage={setPage} />
        </>
      )}
      <DeclarationDialog id={selected} fy={fy} onClose={() => setSelected(null)} />
    </Card>
  );
}

function ProofRow({
  proof,
  onReview,
  canReview,
  onOpen,
}: {
  proof: Proof;
  canReview: boolean;
  onReview: (body: Record<string, unknown>) => void;
  onOpen: () => void;
}) {
  const [amount, setAmount] = useState(String(Number(proof.amount)));
  const [remarks, setRemarks] = useState('');
  return (
    <div className="flex flex-wrap items-center gap-2 text-xs">
      <Button size="sm" variant="ghost" onClick={onOpen}>
        View proof
      </Button>
      <span>{formatINR(proof.amount, { whole: true })}</span>
      <Badge
        tone={proof.status === 'accepted' ? 'green' : proof.status === 'rejected' ? 'red' : 'amber'}
      >
        {proof.status}
      </Badge>
      {proof.remarks && <span className="text-slate-500">{proof.remarks}</span>}
      {canReview && proof.status === 'pending' && (
        <>
          <Input
            aria-label="Accepted amount"
            type="number"
            min={0}
            className="h-8 w-28"
            value={amount}
            onChange={(e) => setAmount(e.target.value)}
          />
          <Button
            size="sm"
            onClick={() =>
              onReview({ proof: proof.public_id, status: 'accepted', accepted_amount: amount })
            }
          >
            Accept
          </Button>
          <Input
            aria-label="Reason for rejection"
            placeholder="Reason"
            className="h-8 w-40"
            value={remarks}
            onChange={(e) => setRemarks(e.target.value)}
          />
          <Button
            size="sm"
            variant="danger"
            onClick={() => onReview({ proof: proof.public_id, status: 'rejected', remarks })}
          >
            Reject
          </Button>
        </>
      )}
    </div>
  );
}

function DeclarationDialog({
  id,
  fy,
  onClose,
}: {
  id: string | null;
  fy: number;
  onClose: () => void;
}) {
  const { can } = useAuth();
  const queryClient = useQueryClient();
  const rules = useRules(fy);
  const { data, isLoading } = useQuery({
    queryKey: ['tax-declaration', id],
    queryFn: () => api<Declaration>(`/tax/declarations/${id}/`),
    enabled: id !== null,
  });
  const act = useMutation({
    mutationFn: ({ path, body }: { path: string; body?: Record<string, unknown> }) =>
      api<Declaration>(`/tax/declarations/${id}/${path}/`, { method: 'POST', body }),
    onSuccess: (d) => {
      queryClient.setQueryData(['tax-declaration', id], d);
      void queryClient.invalidateQueries({ queryKey: ['tax-declarations'] });
    },
  });
  const openProof = async (proof: string) => {
    const { url } = await api<{ url: string }>(`/tax/declarations/${id}/proof/`, {
      query: { proof },
    });
    window.open(url, '_blank', 'noopener');
  };
  const names = Object.fromEntries((rules.data?.heads ?? []).map((h) => [h.code, h.name]));
  const canReview = can('tax.approve', 'company');
  return (
    <Dialog
      open={id !== null}
      onClose={onClose}
      title={data ? `${data.employee.name} · FY ${data.fy_label}` : 'Declaration'}
      wide
    >
      {isLoading || !data ? (
        <Spinner />
      ) : (
        <div className="space-y-4">
          <ErrorMessage error={act.error} />
          <p className="text-sm text-slate-600">
            {data.regime === 'old' ? 'Old regime' : 'New regime'} ·{' '}
            <Badge tone={statusTone(data.status === 'verified' ? 'verified' : 'pending')}>
              {data.status}
            </Badge>
            {data.rent_metro && ' · metro'}{' '}
            {data.landlord_name &&
              ` · landlord ${data.landlord_name} (${data.landlord_pan ?? 'no PAN'})`}
          </p>
          {!data.items.length ? (
            <p className="text-sm text-slate-500">No investments declared.</p>
          ) : (
            <ul className="divide-y divide-slate-100 rounded-md border border-slate-200">
              {data.items.map((i) => (
                <li key={i.head} className="space-y-1 p-3">
                  <p className="text-sm font-medium">
                    {names[i.head] ?? i.head}: declared{' '}
                    {formatINR(i.declared_amount, { whole: true })}
                    {i.verified_amount !== null && (
                      <span className="text-emerald-700">
                        {' '}
                        · verified {formatINR(i.verified_amount, { whole: true })}
                      </span>
                    )}
                  </p>
                  {i.proofs.map((p) => (
                    <ProofRow
                      key={p.public_id}
                      proof={p}
                      canReview={canReview}
                      onOpen={() => void openProof(p.public_id)}
                      onReview={(body) => act.mutate({ path: 'review', body })}
                    />
                  ))}
                  {!i.proofs.length && <p className="text-xs text-slate-500">No proof uploaded.</p>}
                </li>
              ))}
            </ul>
          )}
          {data.previous_employment && (
            <p className="text-sm text-slate-600">
              Previous employer {data.previous_employment.employer_name}: salary{' '}
              {formatINR(data.previous_employment.taxable_salary, { whole: true })}, TDS{' '}
              {formatINR(data.previous_employment.tds, { whole: true })}
            </p>
          )}
          {canReview && data.status !== 'verified' && (
            <div className="flex items-center justify-end gap-2">
              <p className="text-xs text-slate-500">
                Verifying counts items without accepted proofs as zero for TDS.
              </p>
              <Button onClick={() => act.mutate({ path: 'verify' })} loading={act.isPending}>
                Mark verified
              </Button>
            </div>
          )}
        </div>
      )}
    </Dialog>
  );
}

// ---------------------------------------------------------------------------- settings
const MONTHS = [
  'January',
  'February',
  'March',
  'April',
  'May',
  'June',
  'July',
  'August',
  'September',
  'October',
  'November',
  'December',
];

function SettingsTab() {
  const { can } = useAuth();
  const queryClient = useQueryClient();
  const { data, isLoading } = useQuery({
    queryKey: ['tax-settings'],
    queryFn: () => api<TaxWindow>('/tax/settings/'),
  });
  const save = useMutation({
    mutationFn: (body: Record<string, unknown>) =>
      api<TaxWindow>('/tax/settings/', { method: 'PATCH', body }),
    onSuccess: (d) => queryClient.setQueryData(['tax-settings'], d),
  });
  if (isLoading || !data) return <Spinner />;
  const editable = can('tax.edit', 'company');
  return (
    <Card>
      <form
        className="space-y-4 p-4"
        onSubmit={(e) => {
          e.preventDefault();
          const f = new FormData(e.currentTarget);
          save.mutate({
            declarations_open: f.get('declarations_open') === 'on',
            declaration_deadline: f.get('declaration_deadline') || null,
            proofs_open: f.get('proofs_open') === 'on',
            proof_deadline: f.get('proof_deadline') || null,
            verified_only_from_month: Number(f.get('verified_only_from_month')),
            fbp_enabled: f.get('fbp_enabled') === 'on',
            fbp_window_open: f.get('fbp_window_open') === 'on',
          });
        }}
      >
        <ErrorMessage error={save.error} />
        {save.isSuccess && (
          <p role="status" className="text-sm text-emerald-700">
            Saved.
          </p>
        )}
        <fieldset disabled={!editable} className="grid gap-4 sm:grid-cols-2">
          <label className="flex items-center gap-2 text-sm">
            <input
              type="checkbox"
              name="declarations_open"
              defaultChecked={data.declarations_open}
              className="size-4"
            />{' '}
            Employees can change declarations
          </label>
          <Field label="Declaration deadline">
            {(p) => (
              <Input
                {...p}
                name="declaration_deadline"
                type="date"
                defaultValue={data.declaration_deadline ?? ''}
              />
            )}
          </Field>
          <label className="flex items-center gap-2 text-sm">
            <input
              type="checkbox"
              name="proofs_open"
              defaultChecked={data.proofs_open}
              className="size-4"
            />{' '}
            Employees can upload proofs
          </label>
          <Field label="Proof deadline">
            {(p) => (
              <Input
                {...p}
                name="proof_deadline"
                type="date"
                defaultValue={data.proof_deadline ?? ''}
              />
            )}
          </Field>
          <Field
            label="Use only verified amounts from"
            hint="Before this month declared amounts count for TDS"
          >
            {(p) => (
              <Select
                {...p}
                name="verified_only_from_month"
                defaultValue={data.verified_only_from_month}
              >
                {MONTHS.map((m, i) => (
                  <option key={m} value={i + 1}>
                    {m}
                  </option>
                ))}
              </Select>
            )}
          </Field>
          <div />
          <label className="flex items-center gap-2 text-sm">
            <input
              type="checkbox"
              name="fbp_enabled"
              defaultChecked={data.fbp_enabled}
              className="size-4"
            />{' '}
            Offer flexible benefits
          </label>
          <label className="flex items-center gap-2 text-sm">
            <input
              type="checkbox"
              name="fbp_window_open"
              defaultChecked={data.fbp_window_open}
              className="size-4"
            />{' '}
            Flexible benefit allocation window open
          </label>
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

// ---------------------------------------------------------------------------- FBP
type FBPHead = {
  public_id: string;
  category: string;
  category_name: string;
  annual_limit: string;
  is_active: boolean;
};

function FBPTab({ fy }: { fy: number }) {
  const { can } = useAuth();
  const queryClient = useQueryClient();
  const [open, setOpen] = useState(false);
  const heads = useQuery({
    queryKey: ['fbp-heads'],
    queryFn: () => api<FBPHead[]>('/tax/fbp-heads/'),
  });
  const categories = useQuery({
    queryKey: ['claim-categories'],
    queryFn: () =>
      api<{ code: string; name: string; is_taxable: boolean }[]>(
        '/payroll/reimbursement-categories/',
      ),
  });
  const add = useMutation({
    mutationFn: (body: Record<string, unknown>) => api('/tax/fbp-heads/', { method: 'POST', body }),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['fbp-heads'] });
      setOpen(false);
    },
  });
  const settle = useMutation({
    mutationFn: () =>
      api<{ settled: { employee: string; head: string; amount: string }[] }>(
        '/tax/fbp-heads/settle/',
        { method: 'POST', body: { fy } },
      ),
  });
  const editable = can('tax.edit', 'company');
  return (
    <Card>
      <CardHeader
        title="Flexible benefit heads"
        actions={
          <div className="flex gap-2">
            {can('tax.approve', 'company') && (
              <Button
                size="sm"
                variant="secondary"
                onClick={() => settle.mutate()}
                loading={settle.isPending}
              >
                Year-end settlement
              </Button>
            )}
            {editable && (
              <Button size="sm" onClick={() => setOpen(true)}>
                <Plus className="size-4" aria-hidden /> Add head
              </Button>
            )}
          </div>
        }
      />
      <p className="px-4 pt-3 text-xs text-slate-500">
        Each head is a non-taxable claim category with a yearly limit. Settlement adds unclaimed
        amounts as a taxable earning in March of FY {fy}-{String((fy + 1) % 100).padStart(2, '0')}.
      </p>
      <ErrorMessage error={settle.error} />
      {settle.data && (
        <p role="status" className="px-4 pt-2 text-sm text-emerald-700">
          {settle.data.settled.length} unclaimed allocation(s) added to March payroll.
        </p>
      )}
      {heads.isLoading ? (
        <Spinner />
      ) : !heads.data?.length ? (
        <EmptyState title="No flexible benefit heads" />
      ) : (
        <Table>
          <thead className="bg-slate-50">
            <tr>
              <Th>Category</Th>
              <Th className="text-right">Yearly limit</Th>
              <Th>Status</Th>
            </tr>
          </thead>
          <tbody className="divide-y divide-slate-100">
            {heads.data.map((h) => (
              <tr key={h.public_id}>
                <Td>{h.category_name}</Td>
                <Td className="text-right tabular-nums">
                  {formatINR(h.annual_limit, { whole: true })}
                </Td>
                <Td>
                  {h.is_active ? <Badge tone="green">active</Badge> : <Badge>inactive</Badge>}
                </Td>
              </tr>
            ))}
          </tbody>
        </Table>
      )}
      <Dialog open={open} onClose={() => setOpen(false)} title="New flexible benefit head">
        <form
          className="space-y-3"
          onSubmit={(e) => {
            e.preventDefault();
            const f = new FormData(e.currentTarget);
            add.mutate({ category: f.get('category'), annual_limit: f.get('annual_limit') });
          }}
        >
          <ErrorMessage error={add.error} />
          <Field label="Claim category" hint="Only non-taxable categories">
            {(p) => (
              <Select {...p} name="category" required>
                {categories.data
                  ?.filter((c) => !c.is_taxable)
                  .map((c) => (
                    <option key={c.code} value={c.code}>
                      {c.name}
                    </option>
                  ))}
              </Select>
            )}
          </Field>
          <Field label="Yearly limit (₹)">
            {(p) => <Input {...p} name="annual_limit" type="number" min={1} required />}
          </Field>
          <div className="flex justify-end gap-2">
            <Button type="button" variant="secondary" onClick={() => setOpen(false)}>
              Cancel
            </Button>
            <Button type="submit" loading={add.isPending}>
              Add
            </Button>
          </div>
        </form>
      </Dialog>
    </Card>
  );
}

// ---------------------------------------------------------------------------- rules
function RulesTab({ fy }: { fy: number }) {
  const { data, isLoading, error } = useRules(fy);
  if (isLoading) return <Spinner />;
  if (!data) return <ErrorMessage error={error} />;
  const unverified = Object.values(data.unverified ?? {}).reduce((a, b) => a + b, 0);
  if (!data.regimes.length)
    return (
      <Card>
        <EmptyState title={`No tax rules for FY ${data.label}`}>
          A platform admin adds them before payroll for that year.
        </EmptyState>
      </Card>
    );
  return (
    <div className="space-y-4">
      {unverified > 0 && (
        <div
          role="alert"
          className="flex gap-2 rounded-md border border-amber-300 bg-amber-50 p-3 text-sm text-amber-900"
        >
          <AlertTriangle className="mt-0.5 size-4 shrink-0" aria-hidden />
          Verify rates before production use: {unverified} tax rule row(s) have not been checked
          against the Finance Act and notifications.
        </div>
      )}
      <div className="grid gap-4 lg:grid-cols-2">
        {data.regimes.map((r) => (
          <Card key={r.code}>
            <CardHeader title={`${r.label}${r.is_default ? ' (default)' : ''} · v${r.version}`} />
            <div className="space-y-2 p-4 text-sm">
              <p className="text-slate-600">
                {r.act_label} · standard deduction{' '}
                {formatINR(r.standard_deduction, { whole: true })} · cess {Number(r.cess_rate)}% ·
                rebate ({r.rebate_section_label}) up to {formatINR(r.rebate_max, { whole: true })}{' '}
                if income ≤ {formatINR(r.rebate_income_ceiling, { whole: true })}
              </p>
              <table className="w-full">
                <thead>
                  <tr className="text-left text-xs uppercase text-slate-500">
                    <th>Age band</th>
                    <th>Income</th>
                    <th className="text-right">Rate</th>
                  </tr>
                </thead>
                <tbody>
                  {r.slabs.map((s, i) => (
                    <tr key={i} className="border-t border-slate-100">
                      <td className="py-1 text-xs text-slate-500">
                        {s.age_band.replace(/_/g, ' ')}
                      </td>
                      <td className="py-1 tabular-nums">
                        {formatINR(s.income_from, { whole: true })} –{' '}
                        {s.income_to ? formatINR(s.income_to, { whole: true }) : 'above'}
                      </td>
                      <td className="py-1 text-right">{Number(s.rate)}%</td>
                    </tr>
                  ))}
                </tbody>
              </table>
              <p className="text-xs text-slate-500">
                Surcharge:{' '}
                {r.surcharges
                  .map(
                    (s) => `${Number(s.rate)}% above ${formatINR(s.income_from, { whole: true })}`,
                  )
                  .join(', ')}
              </p>
              {!r.verified_on && <Badge tone="amber">unverified</Badge>}
            </div>
          </Card>
        ))}
      </div>
      <Card>
        <CardHeader title="Deductions and exemptions" />
        <Table>
          <thead className="bg-slate-50">
            <tr>
              <Th>Head</Th>
              <Th>Section</Th>
              <Th>Regimes</Th>
              <Th className="hidden md:table-cell">Limit</Th>
              <Th>Verified</Th>
            </tr>
          </thead>
          <tbody className="divide-y divide-slate-100">
            {data.heads.map((h) => (
              <tr key={h.code}>
                <Td className="whitespace-normal">{h.name}</Td>
                <Td className="font-mono text-xs">{h.section_label}</Td>
                <Td>{h.allowed_regimes}</Td>
                <Td className="hidden whitespace-normal text-xs md:table-cell">
                  {limitText(h) || '—'}
                </Td>
                <Td>
                  {h.verified_on ? (
                    formatDate(h.verified_on)
                  ) : (
                    <Badge tone="amber">unverified</Badge>
                  )}
                </Td>
              </tr>
            ))}
          </tbody>
        </Table>
      </Card>
    </div>
  );
}
