import { useQuery } from '@tanstack/react-query';
import { Plus } from 'lucide-react';
import { useState } from 'react';
import { Link, useSearchParams } from 'react-router-dom';

import { useAuth } from '@/app/auth';
import {
  Badge,
  Button,
  Card,
  EmptyState,
  ErrorMessage,
  Input,
  PageHeader,
  Pagination,
  Select,
  Spinner,
  statusTone,
  Table,
  Td,
  Th,
} from '@/components/ui';
import { api, type Paginated } from '@/lib/api';
import { formatDate } from '@/lib/format';
import type { EmployeeListItem } from '@/lib/types';

import { useDebounced, useMasters } from './hooks';

const PAGE_SIZE = 25;
const STATUSES = ['active', 'probation', 'notice', 'separated', 'inactive'];

export function EmployeeListPage() {
  const { can } = useAuth();
  const [params, setParams] = useSearchParams();
  const [q, setQ] = useState(params.get('q') ?? '');
  const search = useDebounced(q);
  const page = Number(params.get('page') ?? 1);
  const status = params.get('status') ?? 'active,probation,notice';
  const branch = params.get('branch') ?? '';
  const department = params.get('department') ?? '';
  const masters = useMasters();

  const set = (key: string, value: string) => {
    const next = new URLSearchParams(params);
    if (value) next.set(key, value);
    else next.delete(key);
    if (key !== 'page') next.delete('page');
    setParams(next, { replace: true });
  };

  const { data, isLoading, error } = useQuery({
    queryKey: ['employees', { search, page, status, branch, department }],
    queryFn: () =>
      api<Paginated<EmployeeListItem>>('/employees/', {
        query: { q: search, page, page_size: PAGE_SIZE, status, branch, department },
      }),
    placeholderData: (prev) => prev,
  });

  return (
    <>
      <PageHeader
        title="Employees"
        description="Everyone you have access to in this company."
        actions={
          can('employee.create') && (
            <Link to="/admin/employees/new">
              <Button>
                <Plus className="size-4" aria-hidden /> Add employee
              </Button>
            </Link>
          )
        }
      />
      <Card>
        <div className="grid gap-3 border-b border-slate-200 p-4 sm:grid-cols-2 lg:grid-cols-4">
          <Input
            aria-label="Search employees"
            placeholder="Search name, code or email"
            value={q}
            onChange={(e) => setQ(e.target.value)}
          />
          <Select
            aria-label="Status"
            value={status}
            onChange={(e) => set('status', e.target.value)}
          >
            <option value="active,probation,notice">Current employees</option>
            <option value={STATUSES.join(',')}>All</option>
            {STATUSES.map((s) => (
              <option key={s} value={s}>
                {s[0]!.toUpperCase() + s.slice(1)}
              </option>
            ))}
          </Select>
          <Select
            aria-label="Branch"
            value={branch}
            onChange={(e) => set('branch', e.target.value)}
          >
            <option value="">All branches</option>
            {masters.branches.map((b) => (
              <option key={b.public_id} value={b.public_id}>
                {b.name}
              </option>
            ))}
          </Select>
          <Select
            aria-label="Department"
            value={department}
            onChange={(e) => set('department', e.target.value)}
          >
            <option value="">All departments</option>
            {masters.departments.map((d) => (
              <option key={d.public_id} value={d.public_id}>
                {d.name}
              </option>
            ))}
          </Select>
        </div>
        {error ? (
          <div className="p-4">
            <ErrorMessage error={error} />
          </div>
        ) : isLoading ? (
          <Spinner />
        ) : !data?.results.length ? (
          <EmptyState title="No employees found">Try a different search or filter.</EmptyState>
        ) : (
          <>
            <Table>
              <thead className="bg-slate-50">
                <tr>
                  <Th>Code</Th>
                  <Th>Name</Th>
                  <Th>Designation</Th>
                  <Th className="hidden md:table-cell">Department</Th>
                  <Th className="hidden lg:table-cell">Branch</Th>
                  <Th className="hidden lg:table-cell">Manager</Th>
                  <Th className="hidden sm:table-cell">Joined</Th>
                  <Th>Status</Th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100 bg-white">
                {data.results.map((e) => (
                  <tr key={e.public_id} className="hover:bg-slate-50">
                    <Td className="font-mono text-xs">{e.employee_code}</Td>
                    <Td>
                      <Link
                        to={`/admin/employees/${e.public_id}`}
                        className="font-medium text-indigo-700 hover:underline"
                      >
                        {e.full_name}
                      </Link>
                    </Td>
                    <Td>{e.designation?.name}</Td>
                    <Td className="hidden md:table-cell">{e.department?.name}</Td>
                    <Td className="hidden lg:table-cell">{e.branch?.name}</Td>
                    <Td className="hidden lg:table-cell">{e.reporting_manager?.name ?? '—'}</Td>
                    <Td className="hidden sm:table-cell">{formatDate(e.date_of_joining)}</Td>
                    <Td>
                      <Badge tone={statusTone(e.status)}>{e.status}</Badge>
                    </Td>
                  </tr>
                ))}
              </tbody>
            </Table>
            <Pagination
              page={page}
              pageSize={PAGE_SIZE}
              count={data.count}
              onPage={(p) => set('page', String(p))}
            />
          </>
        )}
      </Card>
    </>
  );
}
