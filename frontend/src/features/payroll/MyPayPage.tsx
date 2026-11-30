import { zodResolver } from '@hookform/resolvers/zod';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Download, Plus } from 'lucide-react';
import { useState } from 'react';
import { useForm } from 'react-hook-form';
import { z } from 'zod';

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
  Tabs,
  Td,
  Th,
} from '@/components/ui';
import { api, type Paginated } from '@/lib/api';
import { formatDate, formatINR, formatMonth } from '@/lib/format';

import { todayIso } from '../time/shared';
import { LoanSchedule } from './InputsPage';
import type { Claim, Loan, Salary } from './types';

type Tab = 'payslips' | 'salary' | 'claims' | 'loans';

export function MyPayPage() {
  const [tab, setTab] = useState<Tab>('payslips');
  return (
    <>
      <PageHeader
        title="My pay"
        description="Payslips, salary breakup, reimbursement claims and loans."
      />
      <Tabs<Tab>
        value={tab}
        onChange={setTab}
        tabs={[
          { value: 'payslips', label: 'Payslips' },
          { value: 'salary', label: 'Salary' },
          { value: 'claims', label: 'Claims' },
          { value: 'loans', label: 'Loans & advances' },
        ]}
      />
      {tab === 'payslips' && <Payslips />}
      {tab === 'salary' && <MySalary />}
      {tab === 'claims' && <MyClaims />}
      {tab === 'loans' && <MyLoans />}
    </>
  );
}

type Slip = {
  public_id: string;
  month: string;
  gross_earnings: string;
  total_deductions: string;
  net_pay: string;
  available: boolean;
};

function Payslips() {
  const { data, isLoading, error } = useQuery({
    queryKey: ['my-payslips'],
    queryFn: () => api<Slip[]>('/me/payslips/'),
  });
  const open = useMutation({
    mutationFn: (id: string) => api<{ url: string }>(`/me/payslips/${id}/`),
    onSuccess: ({ url }) => window.open(url, '_blank', 'noopener'),
  });
  if (isLoading) return <Spinner />;
  if (error) return <ErrorMessage error={error} />;
  return (
    <Card>
      <ErrorMessage error={open.error} />
      {!data?.length ? (
        <EmptyState title="No payslips yet">
          Payslips appear here once a month’s payroll is locked.
        </EmptyState>
      ) : (
        <Table>
          <thead className="bg-slate-50">
            <tr>
              <Th>Month</Th>
              <Th className="text-right">Gross</Th>
              <Th className="text-right">Deductions</Th>
              <Th className="text-right">Net pay</Th>
              <Th />
            </tr>
          </thead>
          <tbody className="divide-y divide-slate-100">
            {data.map((s) => (
              <tr key={s.public_id}>
                <Td className="font-medium">{formatMonth(s.month)}</Td>
                <Td className="text-right tabular-nums">{formatINR(s.gross_earnings)}</Td>
                <Td className="text-right tabular-nums">{formatINR(s.total_deductions)}</Td>
                <Td className="text-right font-semibold tabular-nums">{formatINR(s.net_pay)}</Td>
                <Td className="text-right">
                  {s.available ? (
                    <Button
                      size="sm"
                      variant="secondary"
                      onClick={() => open.mutate(s.public_id)}
                      aria-label={`Download payslip for ${formatMonth(s.month)}`}
                    >
                      <Download className="size-4" aria-hidden /> Payslip
                    </Button>
                  ) : (
                    <span className="text-xs text-slate-500">Being generated</span>
                  )}
                </Td>
              </tr>
            ))}
          </tbody>
        </Table>
      )}
    </Card>
  );
}

type MySalaryData = {
  current: Salary | null;
  employer: { code: string; name: string; monthly: string; annual: string }[];
  history: { effective_from: string; annual_ctc: string; reason: string }[];
};

function MySalary() {
  const { data, isLoading, error } = useQuery({
    queryKey: ['my-salary'],
    queryFn: () => api<MySalaryData>('/me/salary/'),
  });
  if (isLoading) return <Spinner />;
  if (error) return <ErrorMessage error={error} />;
  if (!data?.current)
    return (
      <Card>
        <EmptyState title="No salary on record yet" />
      </Card>
    );
  const c = data.current;
  return (
    <div className="grid gap-4 lg:grid-cols-3">
      <Card className="lg:col-span-2">
        <CardHeader title={`Annual CTC ${formatINR(c.annual_ctc, { whole: true })}`} />
        <table className="w-full text-sm">
          <thead>
            <tr className="text-left text-xs uppercase tracking-wide text-slate-500">
              <th className="px-4 py-2">Pay head</th>
              <th className="px-4 py-2 text-right">Monthly</th>
              <th className="px-4 py-2 text-right">Annual</th>
            </tr>
          </thead>
          <tbody>
            {c.lines.map((l) => (
              <tr key={l.code} className="border-t border-slate-100">
                <td className="px-4 py-1.5">{l.name}</td>
                <td className="px-4 py-1.5 text-right tabular-nums">{formatINR(l.monthly)}</td>
                <td className="px-4 py-1.5 text-right tabular-nums">{formatINR(l.annual)}</td>
              </tr>
            ))}
            <tr className="border-t border-slate-300 font-semibold">
              <td className="px-4 py-1.5">Monthly gross</td>
              <td className="px-4 py-1.5 text-right tabular-nums">{formatINR(c.monthly_gross)}</td>
              <td />
            </tr>
            {data.employer.map((l) => (
              <tr key={l.code} className="border-t border-slate-100 text-slate-600">
                <td className="px-4 py-1.5">{l.name} (paid by employer)</td>
                <td className="px-4 py-1.5 text-right tabular-nums">{formatINR(l.monthly)}</td>
                <td className="px-4 py-1.5 text-right tabular-nums">{formatINR(l.annual)}</td>
              </tr>
            ))}
          </tbody>
        </table>
        <p className="p-4 text-xs text-slate-500">
          Effective {formatDate(c.effective_from)}. Monthly pay depends on paid days; PF, ESI,
          professional tax and income tax are deducted as applicable.
        </p>
      </Card>
      <Card>
        <CardHeader title="History" />
        <ul className="divide-y divide-slate-100 text-sm">
          {data.history.map((h) => (
            <li key={h.effective_from} className="flex justify-between px-4 py-2">
              <span>
                {formatDate(h.effective_from)} <span className="text-slate-500">· {h.reason}</span>
              </span>
              <span className="tabular-nums">{formatINR(h.annual_ctc, { whole: true })}</span>
            </li>
          ))}
        </ul>
      </Card>
    </div>
  );
}

type Category = {
  code: string;
  name: string;
  monthly_limit: string | null;
  requires_bill: boolean;
};

const claimSchema = z.object({
  category: z.string().min(1, 'Choose a category'),
  bill_date: z.string().min(1, 'Choose the bill date'),
  amount: z.string().refine((v) => Number(v) > 0, 'Enter the amount'),
  description: z.string().min(1, 'Describe the expense'),
});
type ClaimValues = z.infer<typeof claimSchema>;

function ClaimForm({ onDone }: { onDone: () => void }) {
  const queryClient = useQueryClient();
  const categories = useQuery({
    queryKey: ['my-claim-categories'],
    queryFn: () => api<Category[]>('/me/reimbursements/categories/'),
  });
  const [bill, setBill] = useState<File | null>(null);
  const form = useForm<ClaimValues>({
    resolver: zodResolver(claimSchema),
    defaultValues: { category: '', bill_date: todayIso(), amount: '', description: '' },
  });
  const category = categories.data?.find((c) => c.code === form.watch('category'));
  const submit = useMutation({
    mutationFn: (v: ClaimValues) => {
      const fd = new FormData();
      Object.entries(v).forEach(([k, val]) => fd.append(k, val));
      if (bill) fd.append('bill', bill);
      return api<Claim>('/me/reimbursements/', { method: 'POST', form: fd });
    },
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['my-claims'] });
      onDone();
    },
  });
  const e = form.formState.errors;
  return (
    <form className="space-y-3" onSubmit={form.handleSubmit((v) => submit.mutate(v))}>
      <ErrorMessage error={submit.error} />
      <Field
        label="Category"
        error={e.category?.message}
        hint={
          category?.monthly_limit ? `Limit ${formatINR(category.monthly_limit)} a month` : undefined
        }
      >
        {(p) => (
          <Select {...p} {...form.register('category')}>
            <option value="">Choose…</option>
            {categories.data?.map((c) => (
              <option key={c.code} value={c.code}>
                {c.name}
              </option>
            ))}
          </Select>
        )}
      </Field>
      <div className="grid gap-3 sm:grid-cols-2">
        <Field label="Bill date" error={e.bill_date?.message}>
          {(p) => <Input {...p} type="date" max={todayIso()} {...form.register('bill_date')} />}
        </Field>
        <Field label="Amount (₹)" error={e.amount?.message}>
          {(p) => <Input {...p} type="number" min="1" step="0.01" {...form.register('amount')} />}
        </Field>
      </div>
      <Field label="Description" error={e.description?.message}>
        {(p) => <Input {...p} {...form.register('description')} />}
      </Field>
      <Field
        label={category?.requires_bill ? 'Bill (required)' : 'Bill'}
        hint="PDF or image, up to 5 MB"
      >
        {(p) => (
          <Input
            {...p}
            type="file"
            accept=".pdf,image/*"
            className="py-2"
            onChange={(ev) => setBill(ev.target.files?.[0] ?? null)}
          />
        )}
      </Field>
      <div className="flex justify-end gap-2">
        <Button type="button" variant="secondary" onClick={onDone}>
          Cancel
        </Button>
        <Button type="submit" loading={submit.isPending}>
          Submit claim
        </Button>
      </div>
    </form>
  );
}

function MyClaims() {
  const { can } = useAuth();
  const queryClient = useQueryClient();
  const [open, setOpen] = useState(false);
  const { data, isLoading, error } = useQuery({
    queryKey: ['my-claims'],
    queryFn: () => api<Paginated<Claim>>('/me/reimbursements/'),
  });
  const cancel = useMutation({
    mutationFn: (id: string) => api(`/me/reimbursements/${id}/cancel/`, { method: 'POST' }),
    onSuccess: () => void queryClient.invalidateQueries({ queryKey: ['my-claims'] }),
  });
  return (
    <Card>
      <CardHeader
        title="My claims"
        actions={
          can('reimbursement.create') && (
            <Button size="sm" onClick={() => setOpen(true)}>
              <Plus className="size-4" aria-hidden /> New claim
            </Button>
          )
        }
      />
      <ErrorMessage error={cancel.error} />
      {isLoading ? (
        <Spinner />
      ) : error ? (
        <ErrorMessage error={error} />
      ) : !data?.results.length ? (
        <EmptyState title="No claims yet">
          Approved claims are paid with your next salary.
        </EmptyState>
      ) : (
        <Table>
          <thead className="bg-slate-50">
            <tr>
              <Th>Category</Th>
              <Th>Bill date</Th>
              <Th className="text-right">Amount</Th>
              <Th>Status</Th>
              <Th />
            </tr>
          </thead>
          <tbody className="divide-y divide-slate-100">
            {data.results.map((c) => (
              <tr key={c.public_id}>
                <Td>
                  {c.category}
                  <span className="block text-xs text-slate-500">{c.description}</span>
                </Td>
                <Td>{formatDate(c.bill_date)}</Td>
                <Td className="text-right tabular-nums">
                  {formatINR(c.amount)}
                  {c.approved_amount && c.approved_amount !== c.amount && (
                    <span className="block text-xs text-slate-500">
                      approved {formatINR(c.approved_amount)}
                    </span>
                  )}
                </Td>
                <Td>
                  <Badge tone={c.status === 'paid' ? 'green' : statusTone(c.status)}>
                    {c.status}
                  </Badge>
                </Td>
                <Td className="text-right">
                  {c.status === 'pending' && (
                    <Button size="sm" variant="ghost" onClick={() => cancel.mutate(c.public_id)}>
                      Cancel
                    </Button>
                  )}
                </Td>
              </tr>
            ))}
          </tbody>
        </Table>
      )}
      <Dialog open={open} onClose={() => setOpen(false)} title="New reimbursement claim">
        {open && <ClaimForm onDone={() => setOpen(false)} />}
      </Dialog>
    </Card>
  );
}

const loanSchema = z.object({
  loan_type: z.enum(['loan', 'salary_advance']),
  principal: z.string().refine((v) => Number(v) > 0, 'Enter the amount'),
  tenure_months: z
    .string()
    .refine((v) => Number.isInteger(Number(v)) && Number(v) >= 1, 'Enter the months'),
  purpose: z.string().min(1, 'Give the purpose'),
});
type LoanValues = z.infer<typeof loanSchema>;

function MyLoans() {
  const { can } = useAuth();
  const queryClient = useQueryClient();
  const [open, setOpen] = useState(false);
  const { data, isLoading, error } = useQuery({
    queryKey: ['my-loans'],
    queryFn: () => api<Paginated<Loan>>('/me/loans/'),
  });
  const form = useForm<LoanValues>({
    resolver: zodResolver(loanSchema),
    defaultValues: { loan_type: 'salary_advance', principal: '', tenure_months: '3', purpose: '' },
  });
  const apply = useMutation({
    mutationFn: (v: LoanValues) =>
      api<Loan>('/me/loans/', {
        method: 'POST',
        body: { ...v, tenure_months: Number(v.tenure_months) },
      }),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['my-loans'] });
      form.reset();
      setOpen(false);
    },
  });
  const e = form.formState.errors;
  return (
    <div className="space-y-4">
      <Card>
        <CardHeader
          title="Loans & advances"
          actions={
            can('loan.create') && (
              <Button size="sm" onClick={() => setOpen(true)}>
                <Plus className="size-4" aria-hidden /> Apply
              </Button>
            )
          }
        />
        {isLoading ? (
          <Spinner />
        ) : error ? (
          <ErrorMessage error={error} />
        ) : !data?.results.length ? (
          <EmptyState title="No loans or advances" />
        ) : null}
      </Card>
      {data?.results.map((l) => (
        <Card key={l.public_id}>
          <CardHeader
            title={
              <span>
                {l.loan_type === 'loan' ? 'Loan' : 'Salary advance'} ·{' '}
                {formatINR(l.principal, { whole: true })}{' '}
                <Badge tone={l.status === 'closed' ? 'gray' : statusTone(l.status)}>
                  {l.status}
                </Badge>
              </span>
            }
          />
          <p className="px-4 pt-3 text-sm text-slate-600">
            {l.purpose} · EMI {formatINR(l.emi_amount)} × {l.tenure_months} · outstanding{' '}
            {formatINR(l.outstanding_principal)}
          </p>
          {l.schedule.length > 0 && <LoanSchedule loan={l} />}
        </Card>
      ))}
      <Dialog open={open} onClose={() => setOpen(false)} title="Apply for a loan or advance">
        <form className="space-y-3" onSubmit={form.handleSubmit((v) => apply.mutate(v))}>
          <ErrorMessage error={apply.error} />
          <Field label="Type">
            {(p) => (
              <Select {...p} {...form.register('loan_type')}>
                <option value="salary_advance">Salary advance</option>
                <option value="loan">Loan</option>
              </Select>
            )}
          </Field>
          <div className="grid gap-3 sm:grid-cols-2">
            <Field label="Amount (₹)" error={e.principal?.message}>
              {(p) => <Input {...p} type="number" min="1" {...form.register('principal')} />}
            </Field>
            <Field label="Repay over (months)" error={e.tenure_months?.message}>
              {(p) => <Input {...p} type="number" min="1" {...form.register('tenure_months')} />}
            </Field>
          </div>
          <Field label="Purpose" error={e.purpose?.message}>
            {(p) => <Input {...p} {...form.register('purpose')} />}
          </Field>
          <p className="text-xs text-slate-500">
            Your manager and finance approve the request; finance sets the interest rate and first
            EMI month when disbursing.
          </p>
          <div className="flex justify-end gap-2">
            <Button type="button" variant="secondary" onClick={() => setOpen(false)}>
              Cancel
            </Button>
            <Button type="submit" loading={apply.isPending}>
              Apply
            </Button>
          </div>
        </form>
      </Dialog>
    </div>
  );
}
