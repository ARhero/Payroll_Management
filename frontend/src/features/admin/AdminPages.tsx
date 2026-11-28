import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useState } from 'react';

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
  Pagination,
  Select,
  Spinner,
  Table,
  Td,
  Th,
} from '@/components/ui';
import { api, type Paginated } from '@/lib/api';
import { formatDate, formatDateTime } from '@/lib/format';
import type { AuditEntry, Notification, Role, UserAccess } from '@/lib/types';

import { useDebounced, useMasters } from '../employees/hooks';

// ---------------------------------------------------------------------------- users & roles
export function AccessPage() {
  const { can } = useAuth();
  const queryClient = useQueryClient();
  const masters = useMasters();
  const [q, setQ] = useState('');
  const search = useDebounced(q);
  const [grantFor, setGrantFor] = useState<UserAccess | null>(null);
  const users = useQuery({
    queryKey: ['users', search],
    queryFn: () => api<Paginated<UserAccess>>('/users/', { query: { q: search } }),
  });
  const roles = useQuery({
    queryKey: ['roles'],
    queryFn: () => api<Paginated<Role>>('/roles/'),
    enabled: can('role.view'),
  });
  const grant = useMutation({
    mutationFn: (body: Record<string, unknown>) =>
      api('/role-assignments/', { method: 'POST', body }),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['users'] });
      setGrantFor(null);
    },
  });
  const revoke = useMutation({
    mutationFn: (id: string) => api(`/role-assignments/${id}/`, { method: 'DELETE' }),
    onSuccess: () => void queryClient.invalidateQueries({ queryKey: ['users'] }),
  });
  const [scope, setScope] = useState('company');

  return (
    <>
      <PageHeader
        title="Users & roles"
        description="Who can do what in this company. Employees get the Employee role automatically; managers get Reporting Manager when someone reports to them."
      />
      <Card>
        <div className="border-b border-slate-200 p-4">
          <Input
            aria-label="Search users"
            placeholder="Search email or name"
            value={q}
            onChange={(e) => setQ(e.target.value)}
            className="max-w-md"
          />
        </div>
        {users.isLoading ? (
          <Spinner />
        ) : !users.data?.results.length ? (
          <EmptyState title="No users found" />
        ) : (
          <Table>
            <thead className="bg-slate-50">
              <tr>
                <Th>User</Th>
                <Th>Roles</Th>
                <Th className="hidden md:table-cell">Last sign-in</Th>
                <Th />
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {users.data.results.map((u) => (
                <tr key={u.public_id}>
                  <Td>
                    <p className="font-medium">{u.full_name || u.email}</p>
                    <p className="text-xs text-slate-500">{u.email}</p>
                  </Td>
                  <Td className="whitespace-normal">
                    <div className="flex flex-wrap gap-1">
                      {u.roles.map((r) => (
                        <span
                          key={r.public_id}
                          className="inline-flex items-center gap-1 rounded-full bg-slate-100 px-2 py-0.5 text-xs"
                        >
                          {r.role_name} <span className="text-slate-500">({r.scope})</span>
                          {can('user.edit') && r.role !== 'employee' && (
                            <button
                              type="button"
                              className="ml-0.5 text-slate-500 hover:text-red-700"
                              aria-label={`Remove ${r.role_name}`}
                              onClick={() => revoke.mutate(r.public_id)}
                            >
                              ×
                            </button>
                          )}
                        </span>
                      ))}
                    </div>
                  </Td>
                  <Td className="hidden md:table-cell">
                    {u.last_login ? formatDate(u.last_login) : 'never'}
                  </Td>
                  <Td className="text-right">
                    {can('user.edit') && (
                      <Button size="sm" variant="secondary" onClick={() => setGrantFor(u)}>
                        Add role
                      </Button>
                    )}
                  </Td>
                </tr>
              ))}
            </tbody>
          </Table>
        )}
        <ErrorMessage error={revoke.error} />
      </Card>
      <Dialog
        open={grantFor !== null}
        onClose={() => setGrantFor(null)}
        title={`Add role — ${grantFor?.email ?? ''}`}
      >
        <form
          className="space-y-3"
          onSubmit={(e) => {
            e.preventDefault();
            const d = Object.fromEntries(new FormData(e.currentTarget).entries()) as Record<
              string,
              string
            >;
            grant.mutate({
              user: grantFor?.public_id,
              role: d.role,
              scope: d.scope,
              branch: d.scope === 'branch' ? d.branch : null,
              department: d.scope === 'department' ? d.department : null,
            });
          }}
        >
          <ErrorMessage error={grant.error} />
          <Field label="Role">
            {(p) => (
              <Select {...p} name="role" required>
                {roles.data?.results
                  .filter((r) => r.code !== 'employee')
                  .map((r) => (
                    <option key={r.code} value={r.code}>
                      {r.name}
                    </option>
                  ))}
              </Select>
            )}
          </Field>
          <Field label="Scope" hint="What part of the company the role applies to">
            {(p) => (
              <Select {...p} name="scope" value={scope} onChange={(e) => setScope(e.target.value)}>
                <option value="company">Whole company</option>
                <option value="branch">One branch</option>
                <option value="department">One department</option>
                <option value="team">Their team (reporting tree)</option>
              </Select>
            )}
          </Field>
          {scope === 'branch' && (
            <Field label="Branch">
              {(p) => (
                <Select {...p} name="branch" required>
                  {masters.branches.map((b) => (
                    <option key={b.public_id} value={b.public_id}>
                      {b.name}
                    </option>
                  ))}
                </Select>
              )}
            </Field>
          )}
          {scope === 'department' && (
            <Field label="Department">
              {(p) => (
                <Select {...p} name="department" required>
                  {masters.departments.map((d) => (
                    <option key={d.public_id} value={d.public_id}>
                      {d.name}
                    </option>
                  ))}
                </Select>
              )}
            </Field>
          )}
          <div className="flex justify-end gap-2">
            <Button type="button" variant="secondary" onClick={() => setGrantFor(null)}>
              Cancel
            </Button>
            <Button type="submit" loading={grant.isPending}>
              Add role
            </Button>
          </div>
        </form>
      </Dialog>
    </>
  );
}

// ---------------------------------------------------------------------------- audit log
export function AuditPage() {
  const [page, setPage] = useState(1);
  const [filters, setFilters] = useState({ object_type: '', action: '', actor: '' });
  const debounced = useDebounced(filters);
  const [open, setOpen] = useState<AuditEntry | null>(null);
  const { data, isLoading, error } = useQuery({
    queryKey: ['audit', debounced, page],
    queryFn: () => api<Paginated<AuditEntry>>('/audit-logs/', { query: { ...debounced, page } }),
    placeholderData: (prev) => prev,
  });
  const set = (k: keyof typeof filters) => (e: React.ChangeEvent<HTMLInputElement>) => {
    setFilters({ ...filters, [k]: e.target.value });
    setPage(1);
  };
  return (
    <>
      <PageHeader
        title="Audit log"
        description="Every change to HR data, sign-ins and views of unmasked personal data. Entries cannot be edited or deleted."
      />
      <Card>
        <div className="grid gap-3 border-b border-slate-200 p-4 sm:grid-cols-3">
          <Input
            aria-label="Object type"
            placeholder="Object type, e.g. employees.employee"
            value={filters.object_type}
            onChange={set('object_type')}
          />
          <Input
            aria-label="Action"
            placeholder="Action, e.g. update"
            value={filters.action}
            onChange={set('action')}
          />
          <Input
            aria-label="Actor email"
            placeholder="Actor email"
            value={filters.actor}
            onChange={set('actor')}
          />
        </div>
        {isLoading ? (
          <Spinner />
        ) : error ? (
          <ErrorMessage error={error} />
        ) : !data?.results.length ? (
          <EmptyState title="No entries" />
        ) : (
          <>
            <Table>
              <thead className="bg-slate-50">
                <tr>
                  <Th>When</Th>
                  <Th>Who</Th>
                  <Th>Action</Th>
                  <Th>Record</Th>
                  <Th className="hidden md:table-cell">IP</Th>
                  <Th />
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {data.results.map((a) => (
                  <tr key={a.id}>
                    <Td>{formatDateTime(a.at)}</Td>
                    <Td>{a.actor_email ?? 'system'}</Td>
                    <Td>
                      <Badge tone={a.action === 'view_sensitive' ? 'amber' : 'gray'}>
                        {a.action}
                      </Badge>
                    </Td>
                    <Td className="max-w-64 truncate">
                      <span className="text-slate-500">{a.object_type}</span> {a.object_repr}
                    </Td>
                    <Td className="hidden md:table-cell">{a.ip ?? '—'}</Td>
                    <Td>
                      {(a.before != null || a.after != null) && (
                        <Button size="sm" variant="ghost" onClick={() => setOpen(a)}>
                          Details
                        </Button>
                      )}
                    </Td>
                  </tr>
                ))}
              </tbody>
            </Table>
            <Pagination page={page} pageSize={50} count={data.count} onPage={setPage} />
          </>
        )}
      </Card>
      <Dialog open={open !== null} onClose={() => setOpen(null)} title="Change details" wide>
        <div className="grid gap-4 sm:grid-cols-2">
          <div>
            <p className="mb-1 text-xs font-semibold uppercase text-slate-500">Before</p>
            <pre className="overflow-x-auto rounded bg-slate-50 p-2 text-xs">
              {JSON.stringify(open?.before ?? {}, null, 2)}
            </pre>
          </div>
          <div>
            <p className="mb-1 text-xs font-semibold uppercase text-slate-500">After</p>
            <pre className="overflow-x-auto rounded bg-slate-50 p-2 text-xs">
              {JSON.stringify(open?.after ?? {}, null, 2)}
            </pre>
          </div>
        </div>
      </Dialog>
    </>
  );
}

// ---------------------------------------------------------------------------- notifications
export function NotificationsPage() {
  const queryClient = useQueryClient();
  const { data, isLoading } = useQuery({
    queryKey: ['notifications', 'list'],
    queryFn: () => api<Paginated<Notification>>('/notifications/'),
  });
  const readAll = useMutation({
    mutationFn: () => api('/notifications/read-all/', { method: 'POST' }),
    onSuccess: () => void queryClient.invalidateQueries({ queryKey: ['notifications'] }),
  });
  const read = useMutation({
    mutationFn: (id: string) => api(`/notifications/${id}/read/`, { method: 'POST' }),
    onSuccess: () => void queryClient.invalidateQueries({ queryKey: ['notifications'] }),
  });
  return (
    <>
      <PageHeader
        title="Notifications"
        actions={
          <Button variant="secondary" onClick={() => readAll.mutate()} loading={readAll.isPending}>
            Mark all read
          </Button>
        }
      />
      <Card>
        {isLoading ? (
          <Spinner />
        ) : !data?.results.length ? (
          <EmptyState title="You're all caught up" />
        ) : (
          <ul className="divide-y divide-slate-100">
            {data.results.map((n) => (
              <li
                key={n.public_id}
                className={n.read_at ? 'px-4 py-3' : 'bg-indigo-50/50 px-4 py-3'}
              >
                <div className="flex items-start justify-between gap-3">
                  <div>
                    <p className="text-sm font-medium">{n.title}</p>
                    <p className="text-sm text-slate-600">{n.body}</p>
                    <p className="mt-1 text-xs text-slate-500">{formatDate(n.created_at)}</p>
                  </div>
                  {!n.read_at && (
                    <Button size="sm" variant="ghost" onClick={() => read.mutate(n.public_id)}>
                      Mark read
                    </Button>
                  )}
                </div>
              </li>
            ))}
          </ul>
        )}
      </Card>
    </>
  );
}
