import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Plus } from 'lucide-react';
import { useState } from 'react';
import { Link, useNavigate } from 'react-router-dom';

import { useAuth } from '@/app/auth';
import {
  Badge,
  Button,
  Card,
  Dialog,
  EmptyState,
  ErrorMessage,
  Field,
  Input,
  PageHeader,
  Spinner,
  Table,
  Td,
  Th,
} from '@/components/ui';
import { api, type Paginated } from '@/lib/api';
import { formatINR, formatMonth } from '@/lib/format';

import { currentMonth, shiftMonth } from '../time/shared';
import type { Run } from './types';

export function runTone(status: Run['status']) {
  return (
    {
      draft: 'gray',
      processing: 'amber',
      processed: 'blue',
      reviewed: 'blue',
      locked: 'green',
      paid: 'green',
      reversed: 'red',
      failed: 'red',
    } as const
  )[status];
}

export function RunsPage() {
  const { can } = useAuth();
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const [open, setOpen] = useState(false);
  const [month, setMonth] = useState(shiftMonth(currentMonth(), -1));
  const { data, isLoading, error } = useQuery({
    queryKey: ['payroll-runs'],
    queryFn: () => api<Paginated<Run>>('/payroll/runs/'),
  });
  const create = useMutation({
    mutationFn: () => api<Run>('/payroll/runs/', { method: 'POST', body: { month } }),
    onSuccess: (run) => {
      void queryClient.invalidateQueries({ queryKey: ['payroll-runs'] });
      navigate(`/payroll/runs/${run.public_id}`);
    },
  });
  return (
    <>
      <PageHeader
        title="Payroll runs"
        description="One regular run per month. Attendance must be locked before processing."
        actions={
          can('payroll.edit', 'company') && (
            <Button onClick={() => setOpen(true)}>
              <Plus className="size-4" aria-hidden /> New run
            </Button>
          )
        }
      />
      <Card>
        {isLoading ? (
          <Spinner />
        ) : error ? (
          <ErrorMessage error={error} />
        ) : !data?.results.length ? (
          <EmptyState title="No payroll runs yet" />
        ) : (
          <Table>
            <thead className="bg-slate-50">
              <tr>
                <Th>Month</Th>
                <Th>Type</Th>
                <Th>Status</Th>
                <Th className="text-right">Employees</Th>
                <Th className="text-right">Gross</Th>
                <Th className="text-right">Net pay</Th>
                <Th className="hidden text-right md:table-cell">Employer cost</Th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {data.results.map((r) => (
                <tr key={r.public_id} className="hover:bg-slate-50">
                  <Td>
                    <Link
                      to={`/payroll/runs/${r.public_id}`}
                      className="font-medium text-indigo-700 hover:underline"
                    >
                      {formatMonth(r.month)}
                    </Link>
                  </Td>
                  <Td className="capitalize">{r.run_type}</Td>
                  <Td>
                    <Badge tone={runTone(r.status)}>{r.status}</Badge>
                  </Td>
                  <Td className="text-right">{r.processed_employees}</Td>
                  <Td className="text-right">{formatINR(r.total_gross, { whole: true })}</Td>
                  <Td className="text-right font-medium">
                    {formatINR(r.total_net, { whole: true })}
                  </Td>
                  <Td className="hidden text-right md:table-cell">
                    {formatINR(r.total_employer, { whole: true })}
                  </Td>
                </tr>
              ))}
            </tbody>
          </Table>
        )}
      </Card>
      <Dialog open={open} onClose={() => setOpen(false)} title="New payroll run">
        <form
          className="space-y-3"
          onSubmit={(e) => {
            e.preventDefault();
            create.mutate();
          }}
        >
          <ErrorMessage error={create.error} />
          <Field label="Month">
            {(p) => (
              <Input
                {...p}
                type="month"
                required
                value={month}
                onChange={(e) => setMonth(e.target.value)}
              />
            )}
          </Field>
          <div className="flex justify-end gap-2">
            <Button type="button" variant="secondary" onClick={() => setOpen(false)}>
              Cancel
            </Button>
            <Button type="submit" loading={create.isPending}>
              Create
            </Button>
          </div>
        </form>
      </Dialog>
    </>
  );
}
