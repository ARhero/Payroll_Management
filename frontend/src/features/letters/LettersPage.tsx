import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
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
  Select,
  Spinner,
  Table,
  Td,
  Textarea,
  Th,
} from '@/components/ui';
import { api, type Paginated } from '@/lib/api';
import { formatDate } from '@/lib/format';
import type { Ref } from '@/lib/types';

import { EmployeePicker } from '../employees/EmployeePicker';
import { useDebounced } from '../employees/hooks';

type Template = {
  public_id: string;
  letter_type: string;
  name: string;
  version: number;
  subject: string;
  body: string;
  is_active: boolean;
  created_at: string;
};
type Letter = {
  public_id: string;
  letter_type: string;
  template: { name: string; version: number };
  employee: { name: string; employee_code: string } | null;
  recipient_name: string;
  issued_on: string;
};

const TYPE_LABEL: Record<string, string> = {
  offer: 'Offer',
  appointment: 'Appointment',
  confirmation: 'Confirmation',
  increment: 'Increment',
  transfer: 'Transfer',
  experience: 'Experience',
  relieving: 'Relieving',
  fnf: 'F&F statement',
  custom: 'Custom',
};

function Editor({ template, onDone }: { template: Template | null; onDone: () => void }) {
  const queryClient = useQueryClient();
  const [letterType, setType] = useState(template?.letter_type ?? 'custom');
  const [name, setName] = useState(template?.name ?? '');
  const [subject, setSubject] = useState(template?.subject ?? '');
  const [body, setBody] = useState(template?.body ?? '');
  const placeholders = useQuery({
    queryKey: ['letter-placeholders'],
    queryFn: () => api<Record<string, string[]>>('/letters/templates/placeholders/'),
  });
  const versions = useQuery({
    queryKey: ['letter-versions', template?.public_id],
    queryFn: () => api<Template[]>(`/letters/templates/${template?.public_id}/versions/`),
    enabled: template !== null,
  });
  const preview = useQuery({
    queryKey: ['letter-preview', useDebounced({ body, subject }, 500)],
    queryFn: () =>
      api<{ subject: string; html: string }>('/letters/templates/preview/', {
        method: 'POST',
        body: { body, subject },
      }),
    enabled: body.length > 0,
    retry: false,
  });
  const save = useMutation({
    mutationFn: () =>
      api('/letters/templates/', {
        method: 'POST',
        body: { letter_type: letterType, name, subject, body },
      }),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['letter-templates'] });
      onDone();
    },
  });
  return (
    <div className="grid gap-4 xl:grid-cols-2">
      <form
        className="space-y-3"
        onSubmit={(e) => {
          e.preventDefault();
          save.mutate();
        }}
      >
        <ErrorMessage error={save.error} />
        <div className="grid gap-3 sm:grid-cols-2">
          <Field label="Type">
            {(p) => (
              <Select
                {...p}
                value={letterType}
                onChange={(e) => setType(e.target.value)}
                disabled={template !== null}
              >
                {Object.entries(TYPE_LABEL).map(([k, v]) => (
                  <option key={k} value={k}>
                    {v}
                  </option>
                ))}
              </Select>
            )}
          </Field>
          <Field label="Name" hint={template ? 'Saving creates a new version' : undefined}>
            {(p) => (
              <Input
                {...p}
                required
                value={name}
                onChange={(e) => setName(e.target.value)}
                disabled={template !== null}
              />
            )}
          </Field>
        </div>
        <Field label="Subject">
          {(p) => <Input {...p} value={subject} onChange={(e) => setSubject(e.target.value)} />}
        </Field>
        <Field
          label="Body (HTML with {{ placeholders }})"
          hint="Only {% if %} and {% for %} blocks are allowed."
        >
          {(p) => (
            <Textarea
              {...p}
              required
              value={body}
              onChange={(e) => setBody(e.target.value)}
              className="min-h-72 font-mono text-xs"
            />
          )}
        </Field>
        <div className="text-xs text-slate-600">
          <p className="font-medium">Placeholders for {TYPE_LABEL[letterType]}:</p>
          <p className="font-mono">
            {(placeholders.data?.[letterType] ?? [])
              .map((x) => `{{ ${x.split(' ')[0]} }}`)
              .join('  ')}
          </p>
        </div>
        {versions.data && versions.data.length > 1 && (
          <p className="text-xs text-slate-500">
            Versions:{' '}
            {versions.data.map((v) => `v${v.version} (${formatDate(v.created_at)})`).join(', ')}
          </p>
        )}
        <div className="flex justify-end gap-2">
          <Button type="button" variant="secondary" onClick={onDone}>
            Cancel
          </Button>
          <Button type="submit" loading={save.isPending}>
            Save {template ? `as v${template.version + 1}` : ''}
          </Button>
        </div>
      </form>
      <div>
        <p className="mb-1 text-sm font-medium">Preview with sample data</p>
        <Card className="p-6">
          {preview.error ? (
            <ErrorMessage error={preview.error} />
          ) : (
            <>
              {preview.data?.subject && (
                <h3 className="mb-3 font-semibold">{preview.data.subject}</h3>
              )}
              {/* template HTML is admin-authored: show it in a sandbox with scripts disabled */}
              <iframe
                title="Letter preview"
                sandbox=""
                className="h-96 w-full rounded border border-slate-200 bg-white"
                srcDoc={`<style>body{font:13px system-ui,sans-serif;color:#0f172a}table{width:100%;border-collapse:collapse}td{border-bottom:1px solid #e2e8f0;padding:3px}</style>${preview.data?.html ?? ''}`}
              />
            </>
          )}
        </Card>
      </div>
    </div>
  );
}

export function LettersPage() {
  const { can } = useAuth();
  const queryClient = useQueryClient();
  const [editing, setEditing] = useState<Template | 'new' | null>(null);
  const [generating, setGenerating] = useState(false);
  const [employee, setEmployee] = useState<Ref | null>(null);
  const templates = useQuery({
    queryKey: ['letter-templates'],
    queryFn: () => api<Template[]>('/letters/templates/'),
  });
  const issued = useQuery({
    queryKey: ['letters'],
    queryFn: () => api<Paginated<Letter>>('/letters/'),
  });
  const generate = useMutation({
    mutationFn: (body: Record<string, unknown>) =>
      api('/letters/generate/', { method: 'POST', body }),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['letters'] });
      setGenerating(false);
      setEmployee(null);
    },
  });
  const open = async (id: string) => {
    const { url } = await api<{ url: string }>(`/letters/${id}/download/`);
    window.open(url, '_blank', 'noopener');
  };
  if (editing !== null) {
    return (
      <>
        <PageHeader
          title={
            editing === 'new' ? 'New letter template' : `${editing.name} · v${editing.version}`
          }
        />
        <Editor template={editing === 'new' ? null : editing} onDone={() => setEditing(null)} />
      </>
    );
  }
  return (
    <>
      <PageHeader
        title="Letters"
        description="Templates for offer, appointment, transfer, experience and other letters. Generated letters go into the employee's documents."
        actions={
          <div className="flex gap-2">
            {can('letter.create', 'company') && (
              <Button variant="secondary" onClick={() => setGenerating(true)}>
                Issue a letter
              </Button>
            )}
            {can('letter.edit', 'company') && (
              <Button onClick={() => setEditing('new')}>New template</Button>
            )}
          </div>
        }
      />
      <div className="grid gap-4 lg:grid-cols-2">
        <Card>
          <CardHeader title="Templates" />
          {templates.isLoading ? (
            <Spinner />
          ) : (
            <ul className="divide-y divide-slate-100">
              {templates.data?.map((t) => (
                <li
                  key={t.public_id}
                  className="flex items-center justify-between gap-2 px-4 py-2 text-sm"
                >
                  <span>
                    {t.name} <Badge>{TYPE_LABEL[t.letter_type]}</Badge>{' '}
                    <span className="text-xs text-slate-500">v{t.version}</span>
                  </span>
                  {can('letter.edit', 'company') && (
                    <Button size="sm" variant="ghost" onClick={() => setEditing(t)}>
                      Edit
                    </Button>
                  )}
                </li>
              ))}
            </ul>
          )}
        </Card>
        <Card>
          <CardHeader title="Recently issued" />
          {issued.isLoading ? (
            <Spinner />
          ) : !issued.data?.results.length ? (
            <EmptyState title="None yet" />
          ) : (
            <Table>
              <thead className="bg-slate-50">
                <tr>
                  <Th>Letter</Th>
                  <Th>To</Th>
                  <Th>Issued</Th>
                  <Th />
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {issued.data.results.map((g) => (
                  <tr key={g.public_id}>
                    <Td>
                      {TYPE_LABEL[g.letter_type]}{' '}
                      <span className="text-xs text-slate-500">v{g.template.version}</span>
                    </Td>
                    <Td>
                      {g.recipient_name}
                      {g.employee && (
                        <span className="block text-xs text-slate-500">
                          {g.employee.employee_code}
                        </span>
                      )}
                    </Td>
                    <Td>{formatDate(g.issued_on)}</Td>
                    <Td className="text-right">
                      <Button size="sm" variant="ghost" onClick={() => void open(g.public_id)}>
                        Open
                      </Button>
                    </Td>
                  </tr>
                ))}
              </tbody>
            </Table>
          )}
        </Card>
      </div>
      <Dialog open={generating} onClose={() => setGenerating(false)} title="Issue a letter">
        <form
          className="space-y-3"
          onSubmit={(e) => {
            e.preventDefault();
            generate.mutate({
              ...Object.fromEntries(
                [...new FormData(e.currentTarget).entries()].filter(([, v]) => v !== ''),
              ),
              employee: employee?.public_id,
            });
          }}
        >
          <ErrorMessage error={generate.error} />
          <Field label="Employee">
            {(p) => <EmployeePicker {...p} value={employee} onChange={setEmployee} />}
          </Field>
          <Field label="Letter">
            {(p) => (
              <Select {...p} name="letter_type">
                <option value="confirmation">Confirmation</option>
                <option value="increment">Increment (latest salary revision)</option>
                <option value="appointment">Appointment</option>
                <option value="experience">Experience</option>
                <option value="custom">Custom</option>
              </Select>
            )}
          </Field>
          <Field
            label="Confirmation date"
            hint="For confirmation letters, if not on the employee record"
          >
            {(p) => <Input {...p} name="confirmation_date" type="date" />}
          </Field>
          <div className="flex justify-end gap-2">
            <Button type="button" variant="secondary" onClick={() => setGenerating(false)}>
              Cancel
            </Button>
            <Button type="submit" loading={generate.isPending} disabled={!employee}>
              Issue
            </Button>
          </div>
        </form>
      </Dialog>
    </>
  );
}
