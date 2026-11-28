import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useState } from 'react';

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
  Spinner,
  statusTone,
  Table,
  Tabs,
  Td,
  Th,
} from '@/components/ui';
import { api, ApiError, type Paginated } from '@/lib/api';
import { formatDate } from '@/lib/format';
import type { MyProfile, ProfileChange } from '@/lib/types';

import { DocumentsPanel } from '../employees/EmployeeDetailPage';

type Tab = 'profile' | 'job' | 'documents' | 'requests';

const LABELS: Record<string, string> = {
  personal_email: 'Personal email',
  mobile: 'Mobile',
  marital_status: 'Marital status',
  blood_group: 'Blood group',
};

export function MyProfilePage() {
  const [tab, setTab] = useState<Tab>('profile');
  const [editing, setEditing] = useState(false);
  const { data, isLoading, error } = useQuery({
    queryKey: ['me', 'profile'],
    queryFn: () => api<MyProfile>('/me/profile/'),
  });
  if (isLoading) return <Spinner />;
  if (error || !data) return <ErrorMessage error={error} />;
  const e = data.employee;

  return (
    <>
      <PageHeader
        title={e.full_name}
        description={`${e.employee_code} · ${e.designation?.name} · ${e.department?.name}, ${e.branch?.name}`}
        actions={<Button onClick={() => setEditing(true)}>Request a change</Button>}
      />
      <Tabs<Tab>
        value={tab}
        onChange={setTab}
        tabs={[
          { value: 'profile', label: 'Profile' },
          { value: 'job', label: 'Job & CTC' },
          { value: 'documents', label: 'Documents' },
          { value: 'requests', label: 'My change requests' },
        ]}
      />
      {tab === 'profile' && (
        <div className="space-y-6">
          <Card>
            <CardHeader title="Personal" />
            <DetailList
              items={[
                ['Date of birth', formatDate(e.date_of_birth)],
                ['Gender', e.gender],
                ['Mobile', e.mobile || '—'],
                ['Personal email', e.personal_email || '—'],
                ['Marital status', e.marital_status || '—'],
                ['Blood group', e.blood_group || '—'],
              ]}
            />
          </Card>
          <Card>
            <CardHeader title="Identifiers & bank" />
            <DetailList
              items={[
                ['PAN', e.pan_masked || '—'],
                ['UAN', e.uan_masked || '—'],
                ['Aadhaar', e.aadhaar_masked || '—'],
                ['Tax regime', e.tax_regime === 'old' ? 'Old' : 'New'],
                ...data.bank_accounts.map(
                  (b) =>
                    [
                      `Bank ${b.is_primary ? '(primary)' : ''}`,
                      `${b.account_number_masked} · ${b.ifsc}`,
                    ] as [string, string],
                ),
              ]}
            />
            <p className="px-4 pb-3 text-xs text-slate-500">
              To change these, raise a request with HR (helpdesk arrives in a later release).
            </p>
          </Card>
          <Card>
            <CardHeader title="Family & emergency contacts" />
            {data.family.length + data.emergency_contacts.length === 0 ? (
              <EmptyState title="Nothing recorded" />
            ) : (
              <ul className="divide-y divide-slate-100 text-sm">
                {data.family.map((f) => (
                  <li key={f.public_id} className="px-4 py-2">
                    {f.name} <span className="text-slate-500">· {f.relation}</span>
                  </li>
                ))}
                {data.emergency_contacts.map((c) => (
                  <li key={c.public_id} className="px-4 py-2">
                    {c.name}{' '}
                    <span className="text-slate-500">
                      · {c.relation} · {c.phone} (emergency)
                    </span>
                  </li>
                ))}
              </ul>
            )}
          </Card>
        </div>
      )}
      {tab === 'job' && (
        <div className="space-y-6">
          <Card>
            <CardHeader title="Current role" />
            <DetailList
              items={[
                ['Date of joining', formatDate(e.date_of_joining)],
                [
                  'Status',
                  <Badge key="s" tone={statusTone(e.status)}>
                    {e.status}
                  </Badge>,
                ],
                ['Reporting manager', e.reporting_manager?.name ?? '—'],
                ['Grade', e.grade?.name ?? '—'],
                ['Work email', e.work_email || '—'],
                ['CTC', 'Available once payroll is set up'],
              ]}
            />
          </Card>
          <Card>
            <CardHeader title="Job history" />
            <Table>
              <thead className="bg-slate-50">
                <tr>
                  <Th>From</Th>
                  <Th>Event</Th>
                  <Th>Designation</Th>
                  <Th>Department</Th>
                  <Th>Branch</Th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {data.job_history.map((r) => (
                  <tr key={r.public_id}>
                    <Td>{formatDate(r.effective_from)}</Td>
                    <Td className="capitalize">{r.event.replace('_', ' ')}</Td>
                    <Td>{r.designation?.name}</Td>
                    <Td>{r.department?.name}</Td>
                    <Td>{r.branch?.name}</Td>
                  </tr>
                ))}
              </tbody>
            </Table>
          </Card>
        </div>
      )}
      {tab === 'documents' && <DocumentsPanel employeeId={e.public_id} canVerify={false} />}
      {tab === 'requests' && <MyRequests />}
      <ChangeRequestDialog open={editing} onClose={() => setEditing(false)} profile={data} />
    </>
  );
}

function MyRequests() {
  const queryClient = useQueryClient();
  const { data, isLoading } = useQuery({
    queryKey: ['me', 'profile-changes'],
    queryFn: () => api<Paginated<ProfileChange>>('/me/profile-changes/'),
  });
  const cancel = useMutation({
    mutationFn: (id: string) => api(`/me/profile-changes/${id}/cancel/`, { method: 'POST' }),
    onSuccess: () => void queryClient.invalidateQueries({ queryKey: ['me'] }),
  });
  if (isLoading) return <Spinner />;
  if (!data?.results.length)
    return (
      <Card>
        <EmptyState title="No change requests yet" />
      </Card>
    );
  return (
    <Card>
      <Table>
        <thead className="bg-slate-50">
          <tr>
            <Th>Raised</Th>
            <Th>Changes</Th>
            <Th>Status</Th>
            <Th />
          </tr>
        </thead>
        <tbody className="divide-y divide-slate-100">
          {data.results.map((r) => (
            <tr key={r.public_id}>
              <Td>{formatDate(r.created_at)}</Td>
              <Td className="whitespace-normal">
                {Object.entries(r.changes).map(([k, v]) => (
                  <div key={k}>
                    {LABELS[k] ?? k}: <strong>{v || '—'}</strong>
                  </div>
                ))}
              </Td>
              <Td>
                <Badge tone={statusTone(r.status)}>{r.status}</Badge>
              </Td>
              <Td className="text-right">
                {r.status === 'pending' && (
                  <Button size="sm" variant="ghost" onClick={() => cancel.mutate(r.public_id)}>
                    Cancel
                  </Button>
                )}
              </Td>
            </tr>
          ))}
        </tbody>
      </Table>
    </Card>
  );
}

function ChangeRequestDialog({
  open,
  onClose,
  profile,
}: {
  open: boolean;
  onClose: () => void;
  profile: MyProfile;
}) {
  const queryClient = useQueryClient();
  const submit = useMutation({
    mutationFn: (body: { changes: Record<string, string>; reason: string }) =>
      api('/me/profile-changes/', { method: 'POST', body }),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['me'] });
      onClose();
    },
  });
  const err = submit.error instanceof ApiError ? submit.error : null;
  return (
    <Dialog open={open} onClose={onClose} title="Request a profile change">
      <form
        className="space-y-3"
        onSubmit={(e) => {
          e.preventDefault();
          const raw = Object.fromEntries(new FormData(e.currentTarget).entries()) as Record<
            string,
            string
          >;
          const changes: Record<string, string> = {};
          for (const f of profile.editable_fields) {
            const current =
              (profile.employee[f as keyof typeof profile.employee] as string | undefined) ?? '';
            if (raw[f] !== undefined && raw[f] !== current) changes[f] = raw[f]!;
          }
          submit.mutate({ changes, reason: raw.reason ?? '' });
        }}
      >
        <p className="text-sm text-slate-600">
          HR reviews changes before they apply. Only changed fields are sent.
        </p>
        {err && (
          <ErrorMessage
            error={new Error(err.field('changes') ?? err.field('non_field_errors') ?? err.message)}
          />
        )}
        {profile.editable_fields.map((f) => (
          <Field key={f} label={LABELS[f] ?? f}>
            {(p) => (
              <Input
                {...p}
                name={f}
                type={f === 'personal_email' ? 'email' : 'text'}
                defaultValue={
                  (profile.employee[f as keyof typeof profile.employee] as string | undefined) ?? ''
                }
              />
            )}
          </Field>
        ))}
        <Field label="Reason (optional)">{(p) => <Input {...p} name="reason" />}</Field>
        <div className="flex justify-end gap-2">
          <Button type="button" variant="secondary" onClick={onClose}>
            Cancel
          </Button>
          <Button type="submit" loading={submit.isPending}>
            Submit for approval
          </Button>
        </div>
      </form>
    </Dialog>
  );
}
