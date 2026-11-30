import { zodResolver } from '@hookform/resolvers/zod';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useState } from 'react';
import { useForm, useWatch } from 'react-hook-form';
import { z } from 'zod';

import { useAuth } from '@/app/auth';
import {
  Badge,
  Button,
  Card,
  CardHeader,
  EmptyState,
  ErrorMessage,
  Field,
  Input,
  Select,
  Spinner,
  Textarea,
} from '@/components/ui';
import { api, ApiError } from '@/lib/api';
import { formatDate, formatINR } from '@/lib/format';

import { todayIso } from '../time/shared';
import { BreakupTable, useBreakup, useStructures } from './SetupPage';
import type { Salary } from './types';

const schema = z.object({
  structure: z.string().min(1, 'Choose a structure'),
  annual_ctc: z.string().refine((v) => Number(v) > 0, 'Enter the annual CTC'),
  effective_from: z.string().min(1, 'Choose a date'),
  reason: z.enum(['join', 'revision', 'promotion', 'correction']),
  remarks: z.string(),
});
type Values = z.infer<typeof schema>;

function ReviseForm({
  employeeId,
  current,
  onDone,
}: {
  employeeId: string;
  current: Salary | undefined;
  onDone: () => void;
}) {
  const queryClient = useQueryClient();
  const structures = useStructures();
  const form = useForm<Values>({
    resolver: zodResolver(schema),
    defaultValues: {
      structure:
        structures.data?.find((s) => s.name === current?.structure)?.public_id ??
        structures.data?.[0]?.public_id ??
        '',
      annual_ctc: current ? String(Number(current.annual_ctc)) : '',
      effective_from: todayIso(),
      reason: current ? 'revision' : 'join',
      remarks: '',
    },
  });
  const values = useWatch({ control: form.control });
  const preview = useBreakup(values.structure, values.annual_ctc ?? '', {
    employee: employeeId,
    effective_from: values.effective_from || undefined,
  });
  const save = useMutation({
    mutationFn: (v: Values) =>
      api<Salary>('/payroll/salaries/', { method: 'POST', body: { ...v, employee: employeeId } }),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['employee-salaries', employeeId] });
      onDone();
    },
    onError: (err) => {
      if (err instanceof ApiError)
        for (const k of ['annual_ctc', 'effective_from', 'structure'] as const)
          if (err.field(k)) form.setError(k, { message: err.field(k) });
    },
  });
  const e = form.formState.errors;
  return (
    <div className="grid gap-4 p-4 lg:grid-cols-2">
      <form className="space-y-3" onSubmit={form.handleSubmit((v) => save.mutate(v))}>
        <ErrorMessage error={save.error} />
        <Field label="Salary structure" error={e.structure?.message}>
          {(p) => (
            <Select {...p} {...form.register('structure')}>
              {structures.data
                ?.filter((s) => s.is_active)
                .map((s) => (
                  <option key={s.public_id} value={s.public_id}>
                    {s.name}
                  </option>
                ))}
            </Select>
          )}
        </Field>
        <Field label="Annual CTC (₹)" error={e.annual_ctc?.message}>
          {(p) => <Input {...p} type="number" min={1} step="1" {...form.register('annual_ctc')} />}
        </Field>
        <Field
          label="Effective from"
          error={e.effective_from?.message}
          hint="A past date pays arrears in the next run"
        >
          {(p) => <Input {...p} type="date" {...form.register('effective_from')} />}
        </Field>
        <Field label="Reason">
          {(p) => (
            <Select {...p} {...form.register('reason')}>
              <option value="join">Joining</option>
              <option value="revision">Revision</option>
              <option value="promotion">Promotion</option>
              <option value="correction">Correction</option>
            </Select>
          )}
        </Field>
        <Field label="Remarks">{(p) => <Textarea {...p} {...form.register('remarks')} />}</Field>
        <div className="flex justify-end gap-2">
          <Button type="button" variant="secondary" onClick={onDone}>
            Cancel
          </Button>
          <Button type="submit" loading={save.isPending}>
            Save salary
          </Button>
        </div>
      </form>
      <div>
        <h3 className="mb-2 text-sm font-semibold">Breakup preview</h3>
        {preview.isFetching && !preview.data ? (
          <Spinner />
        ) : preview.error ? (
          <ErrorMessage error={preview.error} />
        ) : preview.data ? (
          <BreakupTable breakup={preview.data} />
        ) : (
          <p className="text-sm text-slate-500">Enter a CTC to see the breakup.</p>
        )}
      </div>
    </div>
  );
}

export function SalaryTab({ employeeId }: { employeeId: string }) {
  const { can } = useAuth();
  const [revising, setRevising] = useState(false);
  const structures = useStructures();
  const { data, isLoading, error } = useQuery({
    queryKey: ['employee-salaries', employeeId],
    queryFn: () => api<Salary[]>('/payroll/salaries/', { query: { employee: employeeId } }),
  });
  if (isLoading) return <Spinner />;
  if (error) return <ErrorMessage error={error} />;
  const history = [...(data ?? [])].sort((a, b) =>
    b.effective_from.localeCompare(a.effective_from),
  );
  const current = history[0];
  return (
    <div className="space-y-4">
      <Card>
        <CardHeader
          title={
            current
              ? `Current salary · ${formatINR(current.annual_ctc, { whole: true })} a year`
              : 'Salary'
          }
          actions={
            can('payroll.edit', 'company') &&
            !revising && (
              <Button size="sm" onClick={() => setRevising(true)}>
                {current ? 'Revise salary' : 'Assign salary'}
              </Button>
            )
          }
        />
        {revising && !structures.data ? (
          <Spinner />
        ) : revising ? (
          <ReviseForm employeeId={employeeId} current={current} onDone={() => setRevising(false)} />
        ) : !current ? (
          <EmptyState title="No salary assigned yet" />
        ) : (
          <div className="p-4">
            <p className="mb-3 text-sm text-slate-600">
              {current.structure} structure · from {formatDate(current.effective_from)} · monthly
              gross {formatINR(current.monthly_gross)}
            </p>
            <table className="w-full max-w-xl text-sm">
              <tbody>
                {current.lines.map((l) => (
                  <tr key={l.code} className="border-t border-slate-100">
                    <td className="py-1.5">{l.name}</td>
                    <td className="py-1.5 text-right tabular-nums">{formatINR(l.monthly)}</td>
                    <td className="py-1.5 text-right tabular-nums text-slate-500">
                      {formatINR(l.annual)} / yr
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
            {current.warnings.length > 0 && (
              <p className="mt-3 text-sm text-amber-800">{current.warnings.join(' ')}</p>
            )}
          </div>
        )}
      </Card>
      {history.length > 0 && (
        <Card>
          <CardHeader title="Salary history" />
          <ul className="divide-y divide-slate-100 text-sm">
            {history.map((s) => (
              <li key={s.public_id} className="flex flex-wrap justify-between gap-2 px-4 py-2">
                <span>
                  {formatDate(s.effective_from)} –{' '}
                  {s.effective_to ? formatDate(s.effective_to) : 'present'} ·{' '}
                  <Badge>{s.reason}</Badge> {s.remarks}
                </span>
                <span className="font-medium tabular-nums">
                  {formatINR(s.annual_ctc, { whole: true })}
                </span>
              </li>
            ))}
          </ul>
        </Card>
      )}
    </div>
  );
}
