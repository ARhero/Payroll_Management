import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Plus } from 'lucide-react';
import { useState } from 'react';
import { useSearchParams } from 'react-router-dom';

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

import { useStates } from '../employees/hooks';

import { CompanyDetails } from './CompanyDetails';

type FieldDef = {
  name: string;
  label: string;
  required?: boolean;
  type?: 'text' | 'number' | 'state' | 'department' | 'checkbox';
};
type MasterDef = {
  key: string;
  label: string;
  path: string;
  fields: FieldDef[];
  columns: [string, string][];
};

const MASTERS: MasterDef[] = [
  {
    key: 'branches',
    label: 'Branches',
    path: '/branches/',
    fields: [
      { name: 'name', label: 'Name', required: true },
      { name: 'code', label: 'Code', required: true },
      { name: 'state', label: 'State', required: true, type: 'state' },
      { name: 'city', label: 'City' },
      { name: 'pt_registration', label: 'PT registration no.' },
      { name: 'esi_sub_code', label: 'ESI sub-code' },
      { name: 'is_esi_covered', label: 'Covered under ESI', type: 'checkbox' },
    ],
    columns: [
      ['Code', 'code'],
      ['Name', 'name'],
      ['State', 'state_name'],
      ['City', 'city'],
    ],
  },
  {
    key: 'departments',
    label: 'Departments',
    path: '/departments/',
    fields: [
      { name: 'name', label: 'Name', required: true },
      { name: 'code', label: 'Code', required: true },
      { name: 'parent', label: 'Parent department', type: 'department' },
    ],
    columns: [
      ['Code', 'code'],
      ['Name', 'name'],
    ],
  },
  {
    key: 'designations',
    label: 'Designations',
    path: '/designations/',
    fields: [{ name: 'name', label: 'Name', required: true }],
    columns: [['Name', 'name']],
  },
  {
    key: 'grades',
    label: 'Grades',
    path: '/grades/',
    fields: [
      { name: 'code', label: 'Code', required: true },
      { name: 'name', label: 'Name' },
      { name: 'level', label: 'Level', type: 'number' },
    ],
    columns: [
      ['Code', 'code'],
      ['Name', 'name'],
      ['Level', 'level'],
    ],
  },
  {
    key: 'cost-centres',
    label: 'Cost centres',
    path: '/cost-centres/',
    fields: [
      { name: 'code', label: 'Code', required: true },
      { name: 'name', label: 'Name', required: true },
    ],
    columns: [
      ['Code', 'code'],
      ['Name', 'name'],
    ],
  },
];

type Row = Record<string, unknown> & { public_id: string; is_active?: boolean };

function MasterTable({ def }: { def: MasterDef }) {
  const queryClient = useQueryClient();
  const states = useStates();
  const [editing, setEditing] = useState<Row | 'new' | null>(null);
  const rows = useQuery({
    queryKey: [def.key, 'all'],
    queryFn: () => api<Row[]>(def.path, { query: { all: true } }),
  });
  const departments = useQuery({
    queryKey: ['departments', 'all'],
    queryFn: () => api<Row[]>('/departments/', { query: { all: true } }),
    enabled: def.key === 'departments',
  });
  const save = useMutation({
    mutationFn: (body: Record<string, unknown>) =>
      editing && editing !== 'new'
        ? api(`${def.path}${editing.public_id}/`, { method: 'PATCH', body })
        : api(def.path, { method: 'POST', body }),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: [def.key] });
      setEditing(null);
    },
  });
  const toggle = useMutation({
    mutationFn: (row: Row) =>
      api(`${def.path}${row.public_id}/`, { method: 'PATCH', body: { is_active: !row.is_active } }),
    onSuccess: () => void queryClient.invalidateQueries({ queryKey: [def.key] }),
  });
  const current = editing && editing !== 'new' ? editing : null;
  const err = save.error instanceof ApiError ? save.error : null;

  return (
    <Card>
      <CardHeader
        title={def.label}
        actions={
          <Button size="sm" onClick={() => setEditing('new')}>
            <Plus className="size-4" aria-hidden /> Add
          </Button>
        }
      />
      {rows.isLoading ? (
        <Spinner />
      ) : !rows.data?.length ? (
        <EmptyState title={`No ${def.label.toLowerCase()} yet`} />
      ) : (
        <Table>
          <thead className="bg-slate-50">
            <tr>
              {def.columns.map(([h]) => (
                <Th key={h}>{h}</Th>
              ))}
              <Th>Status</Th>
              <Th />
            </tr>
          </thead>
          <tbody className="divide-y divide-slate-100">
            {rows.data.map((r) => (
              <tr key={r.public_id}>
                {def.columns.map(([h, key]) => (
                  <Td key={h}>{String(r[key] ?? '—')}</Td>
                ))}
                <Td>
                  {r.is_active ? <Badge tone="green">active</Badge> : <Badge>inactive</Badge>}
                </Td>
                <Td className="space-x-2 text-right">
                  <Button size="sm" variant="ghost" onClick={() => setEditing(r)}>
                    Edit
                  </Button>
                  <Button size="sm" variant="ghost" onClick={() => toggle.mutate(r)}>
                    {r.is_active ? 'Deactivate' : 'Activate'}
                  </Button>
                </Td>
              </tr>
            ))}
          </tbody>
        </Table>
      )}
      <Dialog
        open={editing !== null}
        onClose={() => setEditing(null)}
        title={`${current ? 'Edit' : 'Add'} ${def.label.replace(/s$/, '').toLowerCase()}`}
      >
        <form
          className="space-y-3"
          onSubmit={(e) => {
            e.preventDefault();
            const raw = Object.fromEntries(new FormData(e.currentTarget).entries());
            const body: Record<string, unknown> = {};
            for (const f of def.fields) {
              const v = raw[f.name];
              if (f.type === 'checkbox') body[f.name] = v === 'on';
              else if (f.type === 'number') body[f.name] = v === '' ? 0 : Number(v);
              else if (f.type === 'department') body[f.name] = v || null;
              else body[f.name] = v;
            }
            save.mutate(body);
          }}
        >
          {save.error && !err?.fields ? <ErrorMessage error={save.error} /> : null}
          {err?.code === 'conflict' && (
            <ErrorMessage error={new Error('That code or name is already used.')} />
          )}
          {def.fields.map((f) => {
            const value = current?.[f.name];
            if (f.type === 'checkbox')
              return (
                <label key={f.name} className="flex items-center gap-2 text-sm">
                  <input
                    type="checkbox"
                    name={f.name}
                    defaultChecked={current ? Boolean(value) : true}
                    className="size-4"
                  />
                  {f.label}
                </label>
              );
            return (
              <Field key={f.name} label={f.label} required={f.required} error={err?.field(f.name)}>
                {(p) =>
                  f.type === 'state' ? (
                    <Select {...p} name={f.name} defaultValue={(value as string) ?? ''} required>
                      <option value="">Select…</option>
                      {states.data?.map((s) => (
                        <option key={s.code} value={s.code}>
                          {s.name}
                        </option>
                      ))}
                    </Select>
                  ) : f.type === 'department' ? (
                    <Select {...p} name={f.name} defaultValue={(value as string) ?? ''}>
                      <option value="">None (top level)</option>
                      {departments.data
                        ?.filter((d) => d.public_id !== current?.public_id)
                        .map((d) => (
                          <option key={d.public_id} value={d.public_id}>
                            {String(d.name)}
                          </option>
                        ))}
                    </Select>
                  ) : (
                    <Input
                      {...p}
                      name={f.name}
                      type={f.type ?? 'text'}
                      defaultValue={(value as string) ?? ''}
                      required={f.required}
                    />
                  )
                }
              </Field>
            );
          })}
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

export function OrgMastersPage() {
  const [params, setParams] = useSearchParams();
  const requested = params.get('tab') ?? 'company';
  const tab =
    requested === 'company' || MASTERS.some((m) => m.key === requested) ? requested : 'company';
  const def = MASTERS.find((m) => m.key === tab);
  return (
    <>
      <PageHeader
        title="Organisation"
        description="Company details, branches (their state drives PT and LWF), departments, designations, grades and cost centres."
      />
      <Tabs
        value={tab}
        onChange={(value) => setParams({ tab: value }, { replace: true })}
        tabs={[
          { value: 'company', label: 'Company' },
          ...MASTERS.map((m) => ({ value: m.key, label: m.label })),
        ]}
      />
      {def ? <MasterTable key={def.key} def={def} /> : <CompanyDetails />}
    </>
  );
}
