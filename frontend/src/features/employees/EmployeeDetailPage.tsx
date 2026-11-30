import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Download, Eye, Plus, Upload } from 'lucide-react';
import { useState, type FormEvent } from 'react';
import { useParams } from 'react-router-dom';

import { useAuth } from '@/app/auth';
import {
  Badge,
  Button,
  Card,
  CardHeader,
  DetailList,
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
import { api, ApiError } from '@/lib/api';
import { formatDate } from '@/lib/format';
import type {
  BankAccount,
  EmergencyContact,
  EmployeeDetail,
  EmployeeDocument,
  FamilyMember,
  JobHistoryRow,
  Ref,
} from '@/lib/types';

import { EmployeePicker } from './EmployeePicker';
import { SalaryTab } from '../payroll/SalaryTab';
import { useMasters } from './hooks';

type Tab = 'overview' | 'job' | 'salary' | 'bank' | 'documents' | 'family';

export function EmployeeDetailPage() {
  const { id = '' } = useParams();
  const [tab, setTab] = useState<Tab>('overview');
  const { can } = useAuth();
  const {
    data: emp,
    isLoading,
    error,
  } = useQuery({
    queryKey: ['employee', id],
    queryFn: () => api<EmployeeDetail>(`/employees/${id}/`),
  });
  if (isLoading) return <Spinner />;
  if (error || !emp) return <ErrorMessage error={error ?? new Error('Not found')} />;

  return (
    <>
      <PageHeader
        title={emp.full_name}
        description={`${emp.employee_code} · ${emp.designation?.name ?? ''} · ${emp.department?.name ?? ''}`}
        actions={<Badge tone={statusTone(emp.status)}>{emp.status}</Badge>}
      />
      <Tabs<Tab>
        value={tab}
        onChange={setTab}
        tabs={[
          { value: 'overview', label: 'Overview' },
          { value: 'job', label: 'Job history' },
          ...(can('payroll.view', 'company')
            ? [{ value: 'salary' as const, label: 'Salary' }]
            : []),
          { value: 'bank', label: 'Bank & IDs' },
          { value: 'documents', label: 'Documents' },
          { value: 'family', label: 'Family & contacts' },
        ]}
      />
      {tab === 'overview' && <Overview emp={emp} />}
      {tab === 'job' && <JobHistoryTab emp={emp} />}
      {tab === 'salary' && <SalaryTab employeeId={emp.public_id} />}
      {tab === 'bank' && <BankTab emp={emp} />}
      {tab === 'documents' && <DocumentsTab emp={emp} />}
      {tab === 'family' && <FamilyTab emp={emp} />}
    </>
  );
}

// ---------------------------------------------------------------------------- overview
function Overview({ emp }: { emp: EmployeeDetail }) {
  const { can } = useAuth();
  const queryClient = useQueryClient();
  const [editing, setEditing] = useState(false);
  const [loginOpen, setLoginOpen] = useState(false);
  const save = useMutation({
    mutationFn: (body: Record<string, unknown>) =>
      api<EmployeeDetail>(`/employees/${emp.public_id}/`, { method: 'PATCH', body }),
    onSuccess: (data) => {
      queryClient.setQueryData(['employee', emp.public_id], data);
      void queryClient.invalidateQueries({ queryKey: ['employees'] });
      setEditing(false);
    },
  });
  const createLogin = useMutation({
    mutationFn: (email: string) =>
      api<EmployeeDetail>(`/employees/${emp.public_id}/create-login/`, {
        method: 'POST',
        body: { email },
      }),
    onSuccess: (data) => {
      queryClient.setQueryData(['employee', emp.public_id], data);
      setLoginOpen(false);
    },
  });

  return (
    <div className="space-y-6">
      <Card>
        <CardHeader
          title="Personal"
          actions={
            can('employee.edit') && (
              <Button size="sm" variant="secondary" onClick={() => setEditing(true)}>
                Edit
              </Button>
            )
          }
        />
        <DetailList
          items={[
            ['Date of birth', formatDate(emp.date_of_birth)],
            ['Gender', emp.gender],
            ['Marital status', emp.marital_status || '—'],
            ['Blood group', emp.blood_group || '—'],
            ['Mobile', emp.mobile || '—'],
            ['Personal email', emp.personal_email || '—'],
          ]}
        />
      </Card>
      <Card>
        <CardHeader title="Employment" />
        <DetailList
          items={[
            ['Date of joining', formatDate(emp.date_of_joining)],
            ['Probation ends', formatDate(emp.probation_end_date)],
            ['Confirmed on', formatDate(emp.date_of_confirmation)],
            ['Employment type', emp.employment_type?.replace('_', ' ')],
            ['Branch', emp.branch?.name],
            ['Department', emp.department?.name],
            ['Designation', emp.designation?.name],
            ['Grade', emp.grade?.name ?? '—'],
            ['Cost centre', emp.cost_centre?.name ?? '—'],
            ['Reporting manager', emp.reporting_manager?.name ?? '—'],
            ['Work email', emp.work_email || '—'],
            [
              'ESS login',
              emp.login_email ??
                (can('employee.edit') ? (
                  <Button size="sm" variant="secondary" onClick={() => setLoginOpen(true)}>
                    Create login
                  </Button>
                ) : (
                  'None'
                )),
            ],
          ]}
        />
      </Card>
      <EditPersonalDialog
        open={editing}
        emp={emp}
        onClose={() => setEditing(false)}
        onSave={(body) => save.mutate(body)}
        error={save.error}
        saving={save.isPending}
      />
      <CreateLoginDialog
        open={loginOpen}
        defaultEmail={emp.work_email ?? ''}
        onClose={() => setLoginOpen(false)}
        onSubmit={(email) => createLogin.mutate(email)}
        error={createLogin.error}
        saving={createLogin.isPending}
      />
    </div>
  );
}

function EditPersonalDialog({
  open,
  emp,
  onClose,
  onSave,
  error,
  saving,
}: {
  open: boolean;
  emp: EmployeeDetail;
  onClose: () => void;
  onSave: (body: Record<string, unknown>) => void;
  error: unknown;
  saving: boolean;
}) {
  const fields = [
    ['first_name', 'First name'],
    ['middle_name', 'Middle name'],
    ['last_name', 'Last name'],
    ['mobile', 'Mobile'],
    ['personal_email', 'Personal email'],
    ['marital_status', 'Marital status'],
    ['blood_group', 'Blood group'],
    ['date_of_birth', 'Date of birth'],
  ] as const;
  const submit = (e: FormEvent<HTMLFormElement>) => {
    e.preventDefault();
    const data = Object.fromEntries(new FormData(e.currentTarget).entries());
    onSave(
      Object.fromEntries(
        Object.entries(data).map(([k, v]) => [k, v === '' && k === 'date_of_birth' ? null : v]),
      ),
    );
  };
  return (
    <Dialog open={open} onClose={onClose} title="Edit personal details">
      <form id="edit-personal" onSubmit={submit} className="grid gap-3 sm:grid-cols-2">
        {error ? (
          <div className="sm:col-span-2">
            <ErrorMessage error={error} />
          </div>
        ) : null}
        {fields.map(([name, label]) => (
          <Field
            key={name}
            label={label}
            error={error instanceof ApiError ? error.field(name) : undefined}
          >
            {(p) => (
              <Input
                {...p}
                name={name}
                type={name === 'date_of_birth' ? 'date' : 'text'}
                defaultValue={(emp[name as keyof EmployeeDetail] as string | null) ?? ''}
              />
            )}
          </Field>
        ))}
        <div className="flex justify-end gap-2 sm:col-span-2">
          <Button type="button" variant="secondary" onClick={onClose}>
            Cancel
          </Button>
          <Button type="submit" loading={saving}>
            Save
          </Button>
        </div>
      </form>
    </Dialog>
  );
}

function CreateLoginDialog({
  open,
  defaultEmail,
  onClose,
  onSubmit,
  error,
  saving,
}: {
  open: boolean;
  defaultEmail: string;
  onClose: () => void;
  onSubmit: (email: string) => void;
  error: unknown;
  saving: boolean;
}) {
  const [email, setEmail] = useState(defaultEmail);
  return (
    <Dialog open={open} onClose={onClose} title="Create ESS login">
      <form
        className="space-y-3"
        onSubmit={(e) => {
          e.preventDefault();
          onSubmit(email);
        }}
      >
        <ErrorMessage error={error} />
        <Field label="Login email" hint="A set-password link is emailed to this address.">
          {(p) => (
            <Input
              {...p}
              type="email"
              required
              value={email}
              onChange={(e) => setEmail(e.target.value)}
            />
          )}
        </Field>
        <div className="flex justify-end gap-2">
          <Button type="button" variant="secondary" onClick={onClose}>
            Cancel
          </Button>
          <Button type="submit" loading={saving}>
            Create login
          </Button>
        </div>
      </form>
    </Dialog>
  );
}

// ---------------------------------------------------------------------------- job history
const EVENTS = [
  'transfer',
  'promotion',
  'redesignation',
  'manager_change',
  'confirmation',
  'revision',
  'correction',
];

function JobHistoryTab({ emp }: { emp: EmployeeDetail }) {
  const { can } = useAuth();
  const queryClient = useQueryClient();
  const masters = useMasters();
  const [open, setOpen] = useState(false);
  const [manager, setManager] = useState<Ref | null>(null);
  const { data, isLoading } = useQuery({
    queryKey: ['employee', emp.public_id, 'job-history'],
    queryFn: () => api<JobHistoryRow[]>(`/employees/${emp.public_id}/job-history/`),
  });
  const change = useMutation({
    mutationFn: (body: Record<string, unknown>) =>
      api<JobHistoryRow>(`/employees/${emp.public_id}/job-history/`, { method: 'POST', body }),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['employee', emp.public_id] });
      void queryClient.invalidateQueries({ queryKey: ['employees'] });
      setOpen(false);
      setManager(null);
    },
  });
  const submit = (e: FormEvent<HTMLFormElement>) => {
    e.preventDefault();
    const raw = Object.fromEntries(new FormData(e.currentTarget).entries()) as Record<
      string,
      string
    >;
    const body: Record<string, unknown> = {};
    for (const [k, v] of Object.entries(raw)) if (v) body[k] = v;
    if (manager) body.reporting_manager = manager.public_id;
    change.mutate(body);
  };
  const err = change.error instanceof ApiError ? change.error : null;

  return (
    <Card>
      <CardHeader
        title="Job history"
        actions={
          can('job_history.create') && (
            <Button size="sm" onClick={() => setOpen(true)}>
              <Plus className="size-4" aria-hidden /> Record change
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
              <Th>From</Th>
              <Th>To</Th>
              <Th>Event</Th>
              <Th>Designation</Th>
              <Th>Department</Th>
              <Th>Branch</Th>
              <Th>Manager</Th>
            </tr>
          </thead>
          <tbody className="divide-y divide-slate-100">
            {data?.map((r) => (
              <tr key={r.public_id}>
                <Td>{formatDate(r.effective_from)}</Td>
                <Td>
                  {r.effective_to ? (
                    formatDate(r.effective_to)
                  ) : (
                    <Badge tone="green">current</Badge>
                  )}
                </Td>
                <Td className="capitalize">{r.event.replace('_', ' ')}</Td>
                <Td>{r.designation?.name}</Td>
                <Td>{r.department?.name}</Td>
                <Td>{r.branch?.name}</Td>
                <Td>{r.reporting_manager?.name ?? '—'}</Td>
              </tr>
            ))}
          </tbody>
        </Table>
      )}
      <Dialog open={open} onClose={() => setOpen(false)} title="Record a job change" wide>
        <form onSubmit={submit} className="grid gap-3 sm:grid-cols-2">
          {change.error && !err?.fields ? <ErrorMessage error={change.error} /> : null}
          {err && Object.keys(err.fields).length > 0 && (
            <div className="sm:col-span-2">
              <ErrorMessage error={new Error(Object.values(err.fields).flat().join(' '))} />
            </div>
          )}
          <Field label="Effective from" required>
            {(p) => <Input {...p} type="date" name="effective_from" required />}
          </Field>
          <Field label="Event" required>
            {(p) => (
              <Select {...p} name="event" defaultValue="transfer">
                {EVENTS.map((ev) => (
                  <option key={ev} value={ev}>
                    {ev.replace('_', ' ')}
                  </option>
                ))}
              </Select>
            )}
          </Field>
          {(
            [
              ['branch', 'New branch', masters.branches.map((b) => [b.public_id, b.name])],
              [
                'department',
                'New department',
                masters.departments.map((d) => [d.public_id, d.name]),
              ],
              [
                'designation',
                'New designation',
                masters.designations.map((d) => [d.public_id, d.name]),
              ],
              ['grade', 'New grade', masters.grades.map((g) => [g.public_id, g.code])],
            ] as const
          ).map(([name, label, options]) => (
            <Field key={name} label={label} hint="Leave as is for no change">
              {(p) => (
                <Select {...p} name={name} defaultValue="">
                  <option value="">No change</option>
                  {options.map(([v, t]) => (
                    <option key={v} value={v}>
                      {t}
                    </option>
                  ))}
                </Select>
              )}
            </Field>
          ))}
          <Field label="New reporting manager" hint="Leave empty for no change">
            {(p) => <EmployeePicker {...p} value={manager} onChange={setManager} />}
          </Field>
          <Field label="Remarks">{(p) => <Input {...p} name="remarks" />}</Field>
          <div className="flex justify-end gap-2 sm:col-span-2">
            <Button type="button" variant="secondary" onClick={() => setOpen(false)}>
              Cancel
            </Button>
            <Button type="submit" loading={change.isPending}>
              Save change
            </Button>
          </div>
        </form>
      </Dialog>
    </Card>
  );
}

// ---------------------------------------------------------------------------- bank & ids
function BankTab({ emp }: { emp: EmployeeDetail }) {
  const { can } = useAuth();
  const queryClient = useQueryClient();
  const [revealed, setRevealed] = useState<Record<string, unknown> | null>(null);
  const [adding, setAdding] = useState(false);
  const accounts = useQuery({
    queryKey: ['employee', emp.public_id, 'bank'],
    queryFn: () => api<BankAccount[]>(`/employees/${emp.public_id}/bank-accounts/`),
  });
  const reveal = useMutation({
    mutationFn: () => api<Record<string, unknown>>(`/employees/${emp.public_id}/sensitive/`),
    onSuccess: setRevealed,
  });
  const add = useMutation({
    mutationFn: (body: Record<string, unknown>) =>
      api(`/employees/${emp.public_id}/bank-accounts/`, { method: 'POST', body }),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['employee', emp.public_id, 'bank'] });
      setAdding(false);
    },
  });
  const show = (key: string, masked: string | null | undefined) =>
    revealed ? (revealed[key] as string) || '—' : masked || '—';

  return (
    <div className="space-y-6">
      <Card>
        <CardHeader
          title="Statutory identifiers"
          actions={
            can('employee.view_sensitive') &&
            !revealed && (
              <Button
                size="sm"
                variant="secondary"
                onClick={() => reveal.mutate()}
                loading={reveal.isPending}
              >
                <Eye className="size-4" aria-hidden /> Reveal
              </Button>
            )
          }
        />
        <ErrorMessage error={reveal.error} />
        <DetailList
          items={[
            ['PAN', show('pan', emp.pan_masked)],
            ['UAN', show('uan', emp.uan_masked)],
            ['ESI IP number', show('esi_ip_number', emp.esi_ip_number_masked)],
            ['Aadhaar', emp.aadhaar_masked ?? '—'],
            ['Tax regime', emp.tax_regime === 'old' ? 'Old' : 'New'],
          ]}
        />
        {revealed && (
          <p className="px-4 pb-3 text-xs text-amber-700">
            Unmasked values are shown. This view was recorded in the audit log.
          </p>
        )}
      </Card>
      <Card>
        <CardHeader
          title="Bank accounts"
          actions={
            can('employee.edit') && (
              <Button size="sm" onClick={() => setAdding(true)}>
                <Plus className="size-4" aria-hidden /> Add account
              </Button>
            )
          }
        />
        {accounts.isLoading ? (
          <Spinner />
        ) : !accounts.data?.length ? (
          <EmptyState title="No bank account on file" />
        ) : (
          <Table>
            <thead className="bg-slate-50">
              <tr>
                <Th>Account number</Th>
                <Th>IFSC</Th>
                <Th>Bank</Th>
                <Th>Primary</Th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {accounts.data.map((a) => {
                const full = (
                  revealed?.bank_accounts as
                    { public_id: string; account_number: string }[] | undefined
                )?.find((b) => b.public_id === a.public_id);
                return (
                  <tr key={a.public_id}>
                    <Td className="font-mono">{full?.account_number ?? a.account_number_masked}</Td>
                    <Td className="font-mono">{a.ifsc}</Td>
                    <Td>{a.bank_name || '—'}</Td>
                    <Td>{a.is_primary ? <Badge tone="green">primary</Badge> : null}</Td>
                  </tr>
                );
              })}
            </tbody>
          </Table>
        )}
      </Card>
      <Dialog open={adding} onClose={() => setAdding(false)} title="Add bank account">
        <form
          className="space-y-3"
          onSubmit={(e) => {
            e.preventDefault();
            const d = Object.fromEntries(new FormData(e.currentTarget).entries());
            add.mutate({ ...d, is_primary: d.is_primary === 'on' });
          }}
        >
          {add.error && <ErrorMessage error={add.error} />}
          <Field
            label="Account number"
            required
            error={add.error instanceof ApiError ? add.error.field('account_number') : undefined}
          >
            {(p) => <Input {...p} name="account_number" inputMode="numeric" required />}
          </Field>
          <Field
            label="IFSC"
            required
            error={add.error instanceof ApiError ? add.error.field('ifsc') : undefined}
          >
            {(p) => <Input {...p} name="ifsc" required className="uppercase" />}
          </Field>
          <Field label="Bank name">{(p) => <Input {...p} name="bank_name" />}</Field>
          <label className="flex items-center gap-2 text-sm">
            <input type="checkbox" name="is_primary" defaultChecked className="size-4" /> Primary
            salary account
          </label>
          <div className="flex justify-end gap-2">
            <Button type="button" variant="secondary" onClick={() => setAdding(false)}>
              Cancel
            </Button>
            <Button type="submit" loading={add.isPending}>
              Save
            </Button>
          </div>
        </form>
      </Dialog>
    </div>
  );
}

// ---------------------------------------------------------------------------- documents
const DOC_TYPES = [
  'pan',
  'aadhaar',
  'passport',
  'photo',
  'resume',
  'education',
  'experience',
  'offer_letter',
  'appointment_letter',
  'bank_proof',
  'other',
];

export function DocumentsPanel({
  employeeId,
  canVerify,
}: {
  employeeId: string;
  canVerify: boolean;
}) {
  const { can } = useAuth();
  const queryClient = useQueryClient();
  const key = ['employee', employeeId, 'documents'];
  const docs = useQuery({
    queryKey: key,
    queryFn: () => api<EmployeeDocument[]>(`/employees/${employeeId}/documents/`),
  });
  const upload = useMutation({
    mutationFn: (form: FormData) =>
      api(`/employees/${employeeId}/documents/`, { method: 'POST', form }),
    onSuccess: () => void queryClient.invalidateQueries({ queryKey: key }),
  });
  const verify = useMutation({
    mutationFn: ({ id, status }: { id: string; status: string }) =>
      api(`/employees/${employeeId}/documents/${id}/verify/`, { method: 'POST', body: { status } }),
    onSuccess: () => void queryClient.invalidateQueries({ queryKey: key }),
  });
  const download = async (id: string) => {
    const { url } = await api<{ url: string }>(
      `/employees/${employeeId}/documents/${id}/download/`,
    );
    window.open(url, '_blank', 'noopener');
  };

  return (
    <Card>
      <CardHeader title="Documents" />
      {can('document.create') && (
        <form
          className="grid gap-3 border-b border-slate-200 p-4 sm:grid-cols-4"
          onSubmit={(e) => {
            e.preventDefault();
            const form = new FormData(e.currentTarget);
            upload.mutate(form, { onSuccess: () => (e.target as HTMLFormElement).reset() });
          }}
        >
          <Field label="Type">
            {(p) => (
              <Select {...p} name="doc_type" defaultValue="other">
                {DOC_TYPES.map((t) => (
                  <option key={t} value={t}>
                    {t.replace('_', ' ')}
                  </option>
                ))}
              </Select>
            )}
          </Field>
          <Field label="Title">{(p) => <Input {...p} name="title" required />}</Field>
          <Field label="File" hint="PDF, PNG, JPG or DOCX, up to 10 MB">
            {(p) => (
              <Input
                {...p}
                name="file"
                type="file"
                required
                accept=".pdf,.png,.jpg,.jpeg,.docx"
                className="py-1.5"
              />
            )}
          </Field>
          <div className="flex items-end">
            <Button type="submit" loading={upload.isPending}>
              <Upload className="size-4" aria-hidden /> Upload
            </Button>
          </div>
          {upload.error && (
            <div className="sm:col-span-4">
              <ErrorMessage
                error={
                  upload.error instanceof ApiError && upload.error.field('file')
                    ? new Error(upload.error.field('file'))
                    : upload.error
                }
              />
            </div>
          )}
        </form>
      )}
      {docs.isLoading ? (
        <Spinner />
      ) : !docs.data?.length ? (
        <EmptyState title="No documents yet" />
      ) : (
        <Table>
          <thead className="bg-slate-50">
            <tr>
              <Th>Title</Th>
              <Th>Type</Th>
              <Th>Uploaded</Th>
              <Th>Status</Th>
              <Th />
            </tr>
          </thead>
          <tbody className="divide-y divide-slate-100">
            {docs.data.map((d) => (
              <tr key={d.public_id}>
                <Td className="font-medium">{d.title}</Td>
                <Td className="capitalize">{d.doc_type.replace('_', ' ')}</Td>
                <Td>{formatDate(d.created_at)}</Td>
                <Td>
                  <Badge tone={statusTone(d.verification_status)}>{d.verification_status}</Badge>
                </Td>
                <Td className="space-x-2 text-right">
                  <Button
                    size="sm"
                    variant="ghost"
                    onClick={() => void download(d.public_id)}
                    aria-label={`Download ${d.title}`}
                  >
                    <Download className="size-4" aria-hidden />
                  </Button>
                  {canVerify && d.verification_status === 'pending' && (
                    <>
                      <Button
                        size="sm"
                        variant="secondary"
                        onClick={() => verify.mutate({ id: d.public_id, status: 'verified' })}
                      >
                        Verify
                      </Button>
                      <Button
                        size="sm"
                        variant="ghost"
                        onClick={() => verify.mutate({ id: d.public_id, status: 'rejected' })}
                      >
                        Reject
                      </Button>
                    </>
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

function DocumentsTab({ emp }: { emp: EmployeeDetail }) {
  const { can } = useAuth();
  return <DocumentsPanel employeeId={emp.public_id} canVerify={can('document.verify')} />;
}

// ---------------------------------------------------------------------------- family
function SimpleList<T extends { public_id: string }>({
  title,
  path,
  columns,
  fields,
  canEdit,
}: {
  title: string;
  path: string;
  columns: [string, (row: T) => React.ReactNode][];
  fields: { name: string; label: string; type?: string; options?: string[]; required?: boolean }[];
  canEdit: boolean;
}) {
  const queryClient = useQueryClient();
  const [open, setOpen] = useState(false);
  const rows = useQuery({ queryKey: [path], queryFn: () => api<T[]>(path) });
  const add = useMutation({
    mutationFn: (body: Record<string, unknown>) => api(path, { method: 'POST', body }),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: [path] });
      setOpen(false);
    },
  });
  return (
    <Card>
      <CardHeader
        title={title}
        actions={
          canEdit && (
            <Button size="sm" variant="secondary" onClick={() => setOpen(true)}>
              <Plus className="size-4" aria-hidden /> Add
            </Button>
          )
        }
      />
      {rows.isLoading ? (
        <Spinner />
      ) : !rows.data?.length ? (
        <EmptyState title="Nothing recorded" />
      ) : (
        <Table>
          <thead className="bg-slate-50">
            <tr>
              {columns.map(([h]) => (
                <Th key={h}>{h}</Th>
              ))}
            </tr>
          </thead>
          <tbody className="divide-y divide-slate-100">
            {rows.data.map((r) => (
              <tr key={r.public_id}>
                {columns.map(([h, render]) => (
                  <Td key={h}>{render(r)}</Td>
                ))}
              </tr>
            ))}
          </tbody>
        </Table>
      )}
      <Dialog open={open} onClose={() => setOpen(false)} title={`Add — ${title}`}>
        <form
          className="space-y-3"
          onSubmit={(e) => {
            e.preventDefault();
            const raw = Object.fromEntries(new FormData(e.currentTarget).entries());
            const body: Record<string, unknown> = {};
            for (const f of fields) {
              const v = raw[f.name];
              if (f.type === 'checkbox') body[f.name] = v === 'on';
              else if (v !== '') body[f.name] = v;
            }
            add.mutate(body);
          }}
        >
          <ErrorMessage error={add.error} />
          {fields.map((f) =>
            f.type === 'checkbox' ? (
              <label key={f.name} className="flex items-center gap-2 text-sm">
                <input type="checkbox" name={f.name} className="size-4" /> {f.label}
              </label>
            ) : (
              <Field
                key={f.name}
                label={f.label}
                required={f.required}
                error={add.error instanceof ApiError ? add.error.field(f.name) : undefined}
              >
                {(p) =>
                  f.options ? (
                    <Select {...p} name={f.name}>
                      {f.options.map((o) => (
                        <option key={o} value={o}>
                          {o}
                        </option>
                      ))}
                    </Select>
                  ) : (
                    <Input {...p} name={f.name} type={f.type ?? 'text'} required={f.required} />
                  )
                }
              </Field>
            ),
          )}
          <div className="flex justify-end gap-2">
            <Button type="button" variant="secondary" onClick={() => setOpen(false)}>
              Cancel
            </Button>
            <Button type="submit" loading={add.isPending}>
              Save
            </Button>
          </div>
        </form>
      </Dialog>
    </Card>
  );
}

function FamilyTab({ emp }: { emp: EmployeeDetail }) {
  const { can } = useAuth();
  const base = `/employees/${emp.public_id}`;
  return (
    <div className="space-y-6">
      <SimpleList<FamilyMember>
        title="Family members"
        path={`${base}/family/`}
        canEdit={can('employee.edit')}
        columns={[
          ['Name', (r) => r.name],
          ['Relation', (r) => r.relation],
          ['Date of birth', (r) => formatDate(r.date_of_birth)],
          ['Dependent', (r) => (r.is_dependent ? 'Yes' : 'No')],
        ]}
        fields={[
          { name: 'name', label: 'Name', required: true },
          {
            name: 'relation',
            label: 'Relation',
            required: true,
            options: ['spouse', 'son', 'daughter', 'father', 'mother', 'other'],
          },
          { name: 'date_of_birth', label: 'Date of birth', type: 'date' },
          { name: 'is_dependent', label: 'Dependent', type: 'checkbox' },
        ]}
      />
      <SimpleList<EmergencyContact>
        title="Emergency contacts"
        path={`${base}/emergency-contacts/`}
        canEdit={can('employee.edit')}
        columns={[
          ['Name', (r) => r.name],
          ['Relation', (r) => r.relation],
          ['Phone', (r) => r.phone],
        ]}
        fields={[
          { name: 'name', label: 'Name', required: true },
          { name: 'relation', label: 'Relation', required: true },
          { name: 'phone', label: 'Phone', required: true },
        ]}
      />
    </div>
  );
}
