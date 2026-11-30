import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Cake, FileSpreadsheet, Gift, Plus } from 'lucide-react';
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
  Table,
  Td,
  Textarea,
  Th,
} from '@/components/ui';
import { api, downloadFile, type Paginated } from '@/lib/api';
import { formatDate, formatINR } from '@/lib/format';
import type { Ref } from '@/lib/types';

import { EmployeePicker } from '../employees/EmployeePicker';
import { useDebounced } from '../employees/hooks';
import { todayIso } from '../time/shared';

export async function openUrl(path: string) {
  const { url } = await api<{ url: string }>(path);
  window.open(url, '_blank', 'noopener');
}

// ---------------------------------------------------------------------------- assets
type Assignment = {
  id: number;
  employee: { public_id: string; name: string; employee_code: string };
  issued_on: string;
  returned_on: string | null;
  condition_in: string;
  recovery_amount: string;
  remarks: string;
};
type Asset = {
  public_id: string;
  asset_tag: string;
  name: string;
  category: Ref;
  make: string;
  model: string;
  serial_no: string;
  purchase_date: string | null;
  cost: string | null;
  status: string;
  notes: string;
  holder: Assignment | null;
  history?: Assignment[];
};

const ASSET_STATUS: Record<string, 'green' | 'blue' | 'amber' | 'red' | 'gray'> = {
  in_stock: 'green',
  assigned: 'blue',
  in_repair: 'amber',
  lost: 'red',
  retired: 'gray',
};

export function AssetsPage() {
  const { can } = useAuth();
  const queryClient = useQueryClient();
  const [q, setQ] = useState('');
  const [status, setStatus] = useState('');
  const [page, setPage] = useState(1);
  const [adding, setAdding] = useState(false);
  const [selected, setSelected] = useState<string | null>(null);
  const search = useDebounced(q);
  const categories = useQuery({
    queryKey: ['asset-categories'],
    queryFn: () => api<{ public_id: string; code: string; name: string }[]>('/assets/categories/'),
  });
  const { data, isLoading, error } = useQuery({
    queryKey: ['assets', search, status, page],
    queryFn: () => api<Paginated<Asset>>('/assets/', { query: { q: search, status, page } }),
    placeholderData: (p) => p,
  });
  const create = useMutation({
    mutationFn: (body: Record<string, unknown>) => api('/assets/', { method: 'POST', body }),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['assets'] });
      setAdding(false);
    },
  });
  return (
    <>
      <PageHeader
        title="Assets"
        description="Laptops, phones, cards and other company assets, and who holds them."
        actions={
          <div className="flex gap-2">
            {can('asset.export', 'company') && (
              <Button
                variant="secondary"
                onClick={() => void downloadFile('/assets/register/', 'asset-register.xlsx')}
              >
                <FileSpreadsheet className="size-4" aria-hidden /> Register
              </Button>
            )}
            {can('asset.create', 'company') && (
              <Button onClick={() => setAdding(true)}>
                <Plus className="size-4" aria-hidden /> Add asset
              </Button>
            )}
          </div>
        }
      />
      <Card>
        <div className="grid gap-3 border-b border-slate-200 p-4 sm:grid-cols-3">
          <Input
            aria-label="Search"
            placeholder="Tag, name, serial or holder"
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
            <option value="in_stock">In stock</option>
            <option value="assigned">Assigned</option>
            <option value="in_repair">In repair</option>
            <option value="lost">Lost</option>
            <option value="retired">Retired</option>
          </Select>
        </div>
        {isLoading ? (
          <Spinner />
        ) : error ? (
          <ErrorMessage error={error} />
        ) : !data?.results.length ? (
          <EmptyState title="No assets" />
        ) : (
          <>
            <Table>
              <thead className="bg-slate-50">
                <tr>
                  <Th>Tag</Th>
                  <Th>Asset</Th>
                  <Th>Status</Th>
                  <Th>Held by</Th>
                  <Th className="hidden text-right md:table-cell">Cost</Th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {data.results.map((x) => (
                  <tr key={x.public_id} className="hover:bg-slate-50">
                    <Td>
                      <button
                        type="button"
                        className="font-mono font-medium text-indigo-700 hover:underline"
                        onClick={() => setSelected(x.public_id)}
                      >
                        {x.asset_tag}
                      </button>
                    </Td>
                    <Td>
                      {x.name}
                      <span className="block text-xs text-slate-500">
                        {x.category.name}
                        {x.serial_no && ` · ${x.serial_no}`}
                      </span>
                    </Td>
                    <Td>
                      <Badge tone={ASSET_STATUS[x.status]}>{x.status.replace('_', ' ')}</Badge>
                    </Td>
                    <Td>
                      {x.holder ? (
                        <>
                          {x.holder.employee.name}
                          <span className="block text-xs text-slate-500">
                            since {formatDate(x.holder.issued_on)}
                          </span>
                        </>
                      ) : (
                        '—'
                      )}
                    </Td>
                    <Td className="hidden text-right md:table-cell">
                      {x.cost ? formatINR(x.cost, { whole: true }) : '—'}
                    </Td>
                  </tr>
                ))}
              </tbody>
            </Table>
            <Pagination page={page} pageSize={50} count={data.count} onPage={setPage} />
          </>
        )}
      </Card>
      <Dialog open={adding} onClose={() => setAdding(false)} title="Add asset">
        <form
          className="space-y-3"
          onSubmit={(e) => {
            e.preventDefault();
            const f = Object.fromEntries(
              [...new FormData(e.currentTarget).entries()].filter(([, v]) => v !== ''),
            );
            create.mutate(f);
          }}
        >
          <ErrorMessage error={create.error} />
          <div className="grid gap-3 sm:grid-cols-2">
            <Field label="Category">
              {(p) => (
                <Select {...p} name="category" required>
                  {categories.data?.map((c) => (
                    <option key={c.public_id} value={c.public_id}>
                      {c.name}
                    </option>
                  ))}
                </Select>
              )}
            </Field>
            <Field label="Asset tag">{(p) => <Input {...p} name="asset_tag" required />}</Field>
            <Field label="Name">{(p) => <Input {...p} name="name" required />}</Field>
            <Field label="Serial number">{(p) => <Input {...p} name="serial_no" />}</Field>
            <Field label="Make">{(p) => <Input {...p} name="make" />}</Field>
            <Field label="Model">{(p) => <Input {...p} name="model" />}</Field>
            <Field label="Purchase date">
              {(p) => <Input {...p} name="purchase_date" type="date" />}
            </Field>
            <Field label="Cost (₹)">
              {(p) => <Input {...p} name="cost" type="number" min={0} step="0.01" />}
            </Field>
          </div>
          <div className="flex justify-end gap-2">
            <Button type="button" variant="secondary" onClick={() => setAdding(false)}>
              Cancel
            </Button>
            <Button type="submit" loading={create.isPending}>
              Add
            </Button>
          </div>
        </form>
      </Dialog>
      <AssetDialog id={selected} onClose={() => setSelected(null)} />
    </>
  );
}

function AssetDialog({ id, onClose }: { id: string | null; onClose: () => void }) {
  const { can } = useAuth();
  const queryClient = useQueryClient();
  const [employee, setEmployee] = useState<Ref | null>(null);
  const { data: x, isLoading } = useQuery({
    queryKey: ['asset', id],
    queryFn: () => api<Asset>(`/assets/${id}/`),
    enabled: id !== null,
  });
  const act = useMutation({
    mutationFn: ({ path, body }: { path: string; body: Record<string, unknown> }) =>
      api<Asset>(`/assets/${id}/${path}/`, { method: 'POST', body }),
    onSuccess: (d) => {
      queryClient.setQueryData(['asset', id], d);
      void queryClient.invalidateQueries({ queryKey: ['assets'] });
      setEmployee(null);
    },
  });
  const edit = can('asset.edit', 'company');
  return (
    <Dialog
      open={id !== null}
      onClose={onClose}
      title={x ? `${x.asset_tag} · ${x.name}` : 'Asset'}
      wide
    >
      {isLoading || !x ? (
        <Spinner />
      ) : (
        <div className="space-y-4 text-sm">
          <ErrorMessage error={act.error} />
          <p>
            <Badge tone={ASSET_STATUS[x.status]}>{x.status.replace('_', ' ')}</Badge> {x.make}{' '}
            {x.model} {x.serial_no && `· ${x.serial_no}`}
          </p>
          {edit && x.status === 'in_stock' && (
            <form
              className="flex flex-wrap items-end gap-2 rounded-md border border-slate-200 p-3"
              onSubmit={(e) => {
                e.preventDefault();
                act.mutate({
                  path: 'issue',
                  body: {
                    ...Object.fromEntries(new FormData(e.currentTarget).entries()),
                    employee: employee?.public_id,
                  },
                });
              }}
            >
              <Field label="Issue to" className="min-w-56 flex-1">
                {(p) => <EmployeePicker {...p} value={employee} onChange={setEmployee} />}
              </Field>
              <Field label="On">
                {(p) => (
                  <Input {...p} name="issued_on" type="date" required defaultValue={todayIso()} />
                )}
              </Field>
              <Field label="Condition">
                {(p) => (
                  <Select {...p} name="condition">
                    <option value="new">New</option>
                    <option value="good">Good</option>
                    <option value="fair">Fair</option>
                  </Select>
                )}
              </Field>
              <Button type="submit" disabled={!employee} loading={act.isPending}>
                Issue
              </Button>
            </form>
          )}
          {edit && x.holder && (
            <form
              className="grid gap-2 rounded-md border border-slate-200 p-3 sm:grid-cols-4"
              onSubmit={(e) => {
                e.preventDefault();
                const f = new FormData(e.currentTarget);
                act.mutate({
                  path: 'return',
                  body: {
                    returned_on: f.get('returned_on'),
                    condition: f.get('condition'),
                    recovery_amount: f.get('recovery') || '0',
                    remarks: f.get('remarks'),
                    lost: f.get('condition') === 'lost',
                  },
                });
              }}
            >
              <p className="sm:col-span-4">
                With <strong>{x.holder.employee.name}</strong> since{' '}
                {formatDate(x.holder.issued_on)}.
              </p>
              <Field label="Returned on">
                {(p) => (
                  <Input {...p} name="returned_on" type="date" required defaultValue={todayIso()} />
                )}
              </Field>
              <Field label="Condition">
                {(p) => (
                  <Select {...p} name="condition">
                    <option value="good">Good</option>
                    <option value="fair">Fair</option>
                    <option value="damaged">Damaged</option>
                    <option value="lost">Lost (not returned)</option>
                  </Select>
                )}
              </Field>
              <Field label="Recover from employee (₹)">
                {(p) => <Input {...p} name="recovery" type="number" min={0} />}
              </Field>
              <Field label="Remarks">{(p) => <Input {...p} name="remarks" />}</Field>
              <div className="sm:col-span-4">
                <Button type="submit" variant="secondary" loading={act.isPending}>
                  Record return
                </Button>
              </div>
            </form>
          )}
          {edit && !x.holder && ['in_stock', 'in_repair'].includes(x.status) && (
            <div className="flex gap-2">
              {x.status === 'in_repair' && (
                <Button
                  size="sm"
                  variant="secondary"
                  onClick={() => act.mutate({ path: 'status', body: { status: 'in_stock' } })}
                >
                  Back in stock
                </Button>
              )}
              <Button
                size="sm"
                variant="ghost"
                onClick={() => act.mutate({ path: 'status', body: { status: 'retired' } })}
              >
                Retire
              </Button>
            </div>
          )}
          <div>
            <h3 className="mb-1 font-semibold">History</h3>
            {!x.history?.length ? (
              <p className="text-slate-500">Never issued.</p>
            ) : (
              <ul className="space-y-1">
                {x.history.map((h) => (
                  <li key={h.id}>
                    {h.employee.name} · {formatDate(h.issued_on)} –{' '}
                    {h.returned_on ? formatDate(h.returned_on) : 'now'}
                    {h.condition_in && ` · returned ${h.condition_in}`}
                    {Number(h.recovery_amount) > 0 &&
                      ` · recovered ${formatINR(h.recovery_amount, { whole: true })}`}
                  </li>
                ))}
              </ul>
            )}
          </div>
        </div>
      )}
    </Dialog>
  );
}

// ---------------------------------------------------------------------------- policies
type PolicyRow = {
  public_id: string;
  title: string;
  category: string;
  requires_acknowledgement: boolean;
  is_active: boolean;
  current: {
    public_id: string;
    version: number;
    summary: string;
    has_file: boolean;
    effective_from: string;
  } | null;
  acknowledged: number;
};

export function PoliciesAdminPage() {
  const { can } = useAuth();
  const queryClient = useQueryClient();
  const [adding, setAdding] = useState(false);
  const [publishing, setPublishing] = useState<PolicyRow | null>(null);
  const [report, setReport] = useState<PolicyRow | null>(null);
  const { data, isLoading } = useQuery({
    queryKey: ['policies'],
    queryFn: () => api<Paginated<PolicyRow>>('/policies/'),
  });
  const refresh = () => void queryClient.invalidateQueries({ queryKey: ['policies'] });
  const create = useMutation({
    mutationFn: (body: Record<string, unknown>) => api('/policies/', { method: 'POST', body }),
    onSuccess: () => {
      refresh();
      setAdding(false);
    },
  });
  const publish = useMutation({
    mutationFn: (fd: FormData) =>
      api(`/policies/${publishing?.public_id}/publish/`, { method: 'POST', form: fd }),
    onSuccess: () => {
      refresh();
      setPublishing(null);
    },
  });
  const reportQuery = useQuery({
    queryKey: ['policy-report', report?.public_id],
    queryFn: () =>
      api<{
        version: number;
        total: number;
        acknowledged: number;
        pending: { employee_code: string; name: string }[];
      }>(`/policies/${report?.public_id}/report/`),
    enabled: report !== null,
  });
  const edit = can('policy.edit', 'company');
  return (
    <>
      <PageHeader
        title="Policies"
        description="Publish policies and track who has read and acknowledged them."
        actions={
          can('policy.create', 'company') && (
            <Button onClick={() => setAdding(true)}>
              <Plus className="size-4" aria-hidden /> New policy
            </Button>
          )
        }
      />
      <Card>
        {isLoading ? (
          <Spinner />
        ) : !data?.results.length ? (
          <EmptyState title="No policies yet" />
        ) : (
          <Table>
            <thead className="bg-slate-50">
              <tr>
                <Th>Policy</Th>
                <Th>Version</Th>
                <Th className="text-right">Acknowledged</Th>
                <Th />
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {data.results.map((p) => (
                <tr key={p.public_id}>
                  <Td>
                    {p.title}
                    <span className="block text-xs text-slate-500">
                      {p.category}
                      {!p.requires_acknowledgement && ' · no acknowledgement needed'}
                    </span>
                  </Td>
                  <Td>
                    {p.current ? (
                      `v${p.current.version} from ${formatDate(p.current.effective_from)}`
                    ) : (
                      <Badge tone="amber">not published</Badge>
                    )}
                  </Td>
                  <Td className="text-right">
                    {p.current && p.requires_acknowledgement ? (
                      <button
                        type="button"
                        className="text-indigo-700 hover:underline"
                        onClick={() => setReport(p)}
                      >
                        {p.acknowledged}
                      </button>
                    ) : (
                      '—'
                    )}
                  </Td>
                  <Td className="text-right">
                    {p.current?.has_file && (
                      <Button
                        size="sm"
                        variant="ghost"
                        onClick={() => void openUrl(`/policies/${p.public_id}/file/`)}
                      >
                        Open
                      </Button>
                    )}
                    {edit && (
                      <Button size="sm" variant="secondary" onClick={() => setPublishing(p)}>
                        Publish {p.current ? 'new version' : ''}
                      </Button>
                    )}
                  </Td>
                </tr>
              ))}
            </tbody>
          </Table>
        )}
      </Card>
      <Dialog open={adding} onClose={() => setAdding(false)} title="New policy">
        <form
          className="space-y-3"
          onSubmit={(e) => {
            e.preventDefault();
            const f = new FormData(e.currentTarget);
            create.mutate({
              title: f.get('title'),
              category: f.get('category'),
              requires_acknowledgement: f.get('ack') === 'on',
            });
          }}
        >
          <ErrorMessage error={create.error} />
          <Field label="Title">{(p) => <Input {...p} name="title" required />}</Field>
          <Field label="Category">{(p) => <Input {...p} name="category" />}</Field>
          <label className="flex items-center gap-2 text-sm">
            <input type="checkbox" name="ack" defaultChecked className="size-4" /> Employees must
            acknowledge it
          </label>
          <div className="flex justify-end gap-2">
            <Button type="button" variant="secondary" onClick={() => setAdding(false)}>
              Cancel
            </Button>
            <Button type="submit" loading={create.isPending}>
              Create
            </Button>
          </div>
        </form>
      </Dialog>
      <Dialog
        open={publishing !== null}
        onClose={() => setPublishing(null)}
        title={`Publish · ${publishing?.title ?? ''}`}
      >
        <form
          className="space-y-3"
          onSubmit={(e) => {
            e.preventDefault();
            const fd = new FormData(e.currentTarget);
            if (!(fd.get('file') as File)?.size) fd.delete('file');
            publish.mutate(fd);
          }}
        >
          <ErrorMessage error={publish.error} />
          <Field label="Effective from">
            {(p) => (
              <Input {...p} name="effective_from" type="date" required defaultValue={todayIso()} />
            )}
          </Field>
          <Field label="Summary">{(p) => <Textarea {...p} name="summary" />}</Field>
          <Field label="Policy document (PDF)">
            {(p) => <Input {...p} name="file" type="file" accept=".pdf" className="py-2" />}
          </Field>
          <p className="text-xs text-slate-500">
            Employees are notified and asked to acknowledge the new version.
          </p>
          <div className="flex justify-end gap-2">
            <Button type="button" variant="secondary" onClick={() => setPublishing(null)}>
              Cancel
            </Button>
            <Button type="submit" loading={publish.isPending}>
              Publish
            </Button>
          </div>
        </form>
      </Dialog>
      <Dialog
        open={report !== null}
        onClose={() => setReport(null)}
        title={`Acknowledgements · ${report?.title ?? ''}`}
      >
        {!reportQuery.data ? (
          <Spinner />
        ) : (
          <div className="space-y-2 text-sm">
            <p>
              Version {reportQuery.data.version}: {reportQuery.data.acknowledged} of{' '}
              {reportQuery.data.total} acknowledged.
            </p>
            {reportQuery.data.pending.length > 0 && (
              <p className="text-slate-600">
                Pending:{' '}
                {reportQuery.data.pending.map((x) => `${x.name} (${x.employee_code})`).join(', ')}
              </p>
            )}
          </div>
        )}
      </Dialog>
    </>
  );
}

type MyPolicy = {
  public_id: string;
  title: string;
  category: string;
  requires_acknowledgement: boolean;
  version: {
    public_id: string;
    version: number;
    summary: string;
    has_file: boolean;
    effective_from: string;
  };
  acknowledged: boolean;
};

export function MyPoliciesPage() {
  const queryClient = useQueryClient();
  const { data, isLoading, error } = useQuery({
    queryKey: ['my-policies'],
    queryFn: () => api<MyPolicy[]>('/me/policies/'),
  });
  const ack = useMutation({
    mutationFn: (v: string) => api(`/me/policies/${v}/acknowledge/`, { method: 'POST' }),
    onSuccess: () => void queryClient.invalidateQueries({ queryKey: ['my-policies'] }),
  });
  return (
    <>
      <PageHeader
        title="Company policies"
        description="Read each policy and acknowledge the ones that ask for it."
      />
      <ErrorMessage error={ack.error} />
      {isLoading ? (
        <Spinner />
      ) : error ? (
        <ErrorMessage error={error} />
      ) : !data?.length ? (
        <Card>
          <EmptyState title="No policies published" />
        </Card>
      ) : (
        <div className="space-y-3">
          {data.map((p) => (
            <Card key={p.public_id} className="p-4">
              <div className="flex flex-wrap items-start justify-between gap-2">
                <div>
                  <h2 className="font-semibold">
                    {p.title}{' '}
                    <span className="text-xs font-normal text-slate-500">
                      v{p.version.version} · from {formatDate(p.version.effective_from)}
                    </span>
                  </h2>
                  {p.version.summary && (
                    <p className="mt-1 whitespace-pre-line text-sm text-slate-600">
                      {p.version.summary}
                    </p>
                  )}
                </div>
                <div className="flex items-center gap-2">
                  {p.version.has_file && (
                    <Button
                      size="sm"
                      variant="secondary"
                      onClick={() => void openUrl(`/me/policies/${p.version.public_id}/file/`)}
                    >
                      Read
                    </Button>
                  )}
                  {p.requires_acknowledgement &&
                    (p.acknowledged ? (
                      <Badge tone="green">acknowledged</Badge>
                    ) : (
                      <Button
                        size="sm"
                        onClick={() => ack.mutate(p.version.public_id)}
                        loading={ack.isPending && ack.variables === p.version.public_id}
                      >
                        I have read this
                      </Button>
                    ))}
                </div>
              </div>
            </Card>
          ))}
        </div>
      )}
    </>
  );
}

// ---------------------------------------------------------------------------- home cards
type Celebrations = {
  birthdays: { public_id: string; name: string; designation: string; date: string }[];
  anniversaries: {
    public_id: string;
    name: string;
    designation: string;
    date: string;
    years: number;
  }[];
};

export function CelebrationsCard() {
  const { data } = useQuery({
    queryKey: ['celebrations'],
    queryFn: () => api<Celebrations>('/celebrations/', { query: { days: 14 } }),
  });
  if (
    !Array.isArray(data?.birthdays) ||
    !Array.isArray(data.anniversaries) ||
    (!data.birthdays.length && !data.anniversaries.length)
  )
    return null;
  const day = (iso: string) => (iso === todayIso() ? 'today' : formatDate(iso).slice(0, 5));
  return (
    <Card>
      <CardHeader title="Celebrations in the next two weeks" />
      <ul className="divide-y divide-slate-100 text-sm">
        {data.birthdays.map((b) => (
          <li key={`b${b.public_id}`} className="flex items-center gap-2 px-4 py-2">
            <Cake className="size-4 text-pink-600" aria-hidden /> {b.name}{' '}
            <span className="text-slate-500">· birthday {day(b.date)}</span>
          </li>
        ))}
        {data.anniversaries.map((a) => (
          <li key={`a${a.public_id}`} className="flex items-center gap-2 px-4 py-2">
            <Gift className="size-4 text-indigo-600" aria-hidden /> {a.name}{' '}
            <span className="text-slate-500">
              · {a.years} year{a.years > 1 ? 's' : ''} on {day(a.date)}
            </span>
          </li>
        ))}
      </ul>
    </Card>
  );
}

export function MyAssetsCard() {
  const { data } = useQuery({
    queryKey: ['my-assets'],
    queryFn: () =>
      api<
        {
          asset_tag: string;
          name: string;
          category: string;
          issued_on: string;
          returned_on: string | null;
        }[]
      >('/me/assets/'),
  });
  const held = (Array.isArray(data) ? data : []).filter((a) => !a.returned_on);
  if (!held.length) return null;
  return (
    <Card>
      <CardHeader title="Assets with you" />
      <ul className="divide-y divide-slate-100 text-sm">
        {held.map((a) => (
          <li key={a.asset_tag} className="px-4 py-2">
            {a.name} <span className="font-mono text-xs text-slate-500">{a.asset_tag}</span>{' '}
            <span className="text-slate-500">· since {formatDate(a.issued_on)}</span>
          </li>
        ))}
      </ul>
    </Card>
  );
}
