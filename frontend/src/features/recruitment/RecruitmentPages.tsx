import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Download, Plus } from 'lucide-react';
import { useState } from 'react';
import { Link, useParams } from 'react-router-dom';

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
  Select,
  Spinner,
  Table,
  Td,
  Textarea,
  Th,
} from '@/components/ui';
import { api, type Paginated } from '@/lib/api';
import { cn } from '@/lib/cn';
import { formatDate, formatDateTime, formatINR } from '@/lib/format';
import type { Ref } from '@/lib/types';

import { EmployeePicker } from '../employees/EmployeePicker';
import { useMasters } from '../employees/hooks';
import { useStructures } from '../payroll/SetupPage';
import { todayIso } from '../time/shared';

export const STAGES = ['applied', 'screening', 'interview', 'offer', 'hired'] as const;
const STAGE_LABEL: Record<string, string> = {
  applied: 'Applied',
  screening: 'Screening',
  interview: 'Interview',
  offer: 'Offer',
  hired: 'Hired',
  rejected: 'Rejected',
  withdrawn: 'Withdrawn',
};

type Opening = {
  public_id: string;
  title: string;
  department: Ref;
  designation: Ref;
  branch: Ref;
  positions: number;
  status: 'draft' | 'open' | 'on_hold' | 'closed';
  description: string;
  requirements: string;
  closes_on: string | null;
  active_applications?: number;
  hired?: number;
  ctc_min: string | null;
  ctc_max: string | null;
};

type Card_ = {
  public_id: string;
  candidate: {
    name: string;
    email: string;
    experience_years: string;
    current_company: string;
    source: string;
  };
  stage: string;
  stage_changed_at: string;
  avg_rating: number | null;
};

type Interview = {
  public_id: string;
  round_name: string;
  scheduled_at: string;
  mode: string;
  location: string;
  status: string;
  interviewers: { id: number; name: string }[];
  feedback?: { interviewer: string; rating: number; recommendation: string; comments: string }[];
};

type Offer = {
  public_id: string;
  designation: Ref;
  department: Ref;
  branch: Ref;
  joining_date: string;
  annual_ctc: string;
  valid_until: string;
  status: 'draft' | 'sent' | 'accepted' | 'declined' | 'withdrawn';
  has_letter: boolean;
  decline_reason: string;
  employee: { public_id: string; employee_code: string } | null;
};

type Application = Card_ & {
  opening: { public_id: string; title: string };
  candidate: Card_['candidate'] & {
    public_id: string;
    phone: string;
    expected_ctc: string | null;
    current_ctc: string | null;
    notice_period_days: number | null;
    location: string;
    has_resume: boolean;
  };
  rejection_reason: string;
  interviews: Interview[];
  offer: Offer | null;
};

export function stageTone(stage: string) {
  return stage === 'hired'
    ? 'green'
    : stage === 'rejected' || stage === 'withdrawn'
      ? 'red'
      : stage === 'offer'
        ? 'blue'
        : 'gray';
}

async function openUrl(path: string) {
  const { url } = await api<{ url: string }>(path);
  window.open(url, '_blank', 'noopener');
}

// ---------------------------------------------------------------------------- openings
export function OpeningsPage() {
  const { can } = useAuth();
  const [open, setOpen] = useState(false);
  const { data, isLoading, error } = useQuery({
    queryKey: ['openings'],
    queryFn: () => api<Paginated<Opening>>('/recruitment/openings/'),
  });
  const { me } = useAuth();
  const careers = me?.company ? `${window.location.origin}/careers/${me.company.public_id}` : '';
  return (
    <>
      <PageHeader
        title="Recruitment"
        description={
          careers ? `Public careers page: ${careers}` : 'Job openings and candidate pipelines.'
        }
        actions={
          can('recruitment.create', 'company') && (
            <Button onClick={() => setOpen(true)}>
              <Plus className="size-4" aria-hidden /> New opening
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
          <EmptyState title="No openings yet" />
        ) : (
          <Table>
            <thead className="bg-slate-50">
              <tr>
                <Th>Opening</Th>
                <Th className="hidden md:table-cell">Team</Th>
                <Th>Status</Th>
                <Th className="text-right">Active candidates</Th>
                <Th className="text-right">Hired / positions</Th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {data.results.map((o) => (
                <tr key={o.public_id} className="hover:bg-slate-50">
                  <Td>
                    <Link
                      to={`/recruitment/${o.public_id}`}
                      className="font-medium text-indigo-700 hover:underline"
                    >
                      {o.title}
                    </Link>
                    <span className="block text-xs text-slate-500">{o.branch.name}</span>
                  </Td>
                  <Td className="hidden md:table-cell">{o.department.name}</Td>
                  <Td>
                    <Badge
                      tone={
                        o.status === 'open' ? 'green' : o.status === 'closed' ? 'gray' : 'amber'
                      }
                    >
                      {o.status.replace('_', ' ')}
                    </Badge>
                  </Td>
                  <Td className="text-right">{o.active_applications}</Td>
                  <Td className="text-right">
                    {o.hired} / {o.positions}
                  </Td>
                </tr>
              ))}
            </tbody>
          </Table>
        )}
      </Card>
      <OpeningDialog open={open} onClose={() => setOpen(false)} />
    </>
  );
}

function OpeningDialog({
  open,
  onClose,
  opening,
}: {
  open: boolean;
  onClose: () => void;
  opening?: Opening;
}) {
  const queryClient = useQueryClient();
  const masters = useMasters();
  const [manager, setManager] = useState<Ref | null>(null);
  const save = useMutation({
    mutationFn: (body: Record<string, unknown>) =>
      opening
        ? api(`/recruitment/openings/${opening.public_id}/`, { method: 'PATCH', body })
        : api('/recruitment/openings/', { method: 'POST', body }),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['openings'] });
      void queryClient.invalidateQueries({ queryKey: ['pipeline'] });
      onClose();
    },
  });
  return (
    <Dialog open={open} onClose={onClose} title={opening ? 'Edit opening' : 'New opening'} wide>
      <form
        className="space-y-3"
        onSubmit={(e) => {
          e.preventDefault();
          const f = Object.fromEntries(new FormData(e.currentTarget).entries()) as Record<
            string,
            string
          >;
          save.mutate({
            ...f,
            positions: Number(f.positions || 1),
            experience_min: Number(f.experience_min || 0),
            ctc_min: f.ctc_min || null,
            ctc_max: f.ctc_max || null,
            closes_on: f.closes_on || null,
            hiring_manager: manager?.public_id ?? null,
          });
        }}
      >
        <ErrorMessage error={save.error} />
        <div className="grid gap-3 sm:grid-cols-3">
          <Field label="Title" className="sm:col-span-2">
            {(p) => <Input {...p} name="title" required defaultValue={opening?.title} />}
          </Field>
          <Field label="Positions">
            {(p) => (
              <Input
                {...p}
                name="positions"
                type="number"
                min={1}
                defaultValue={opening?.positions ?? 1}
              />
            )}
          </Field>
          {(
            [
              ['department', 'Department', masters.departments],
              ['designation', 'Designation', masters.designations],
              ['branch', 'Location', masters.branches],
            ] as const
          ).map(([name, label, list]) => (
            <Field key={name} label={label}>
              {(p) => (
                <Select {...p} name={name} required defaultValue={opening?.[name].public_id}>
                  <option value="">Choose…</option>
                  {list.map((x) => (
                    <option key={x.public_id} value={x.public_id}>
                      {x.name}
                    </option>
                  ))}
                </Select>
              )}
            </Field>
          ))}
          <Field label="Minimum experience (years)">
            {(p) => <Input {...p} name="experience_min" type="number" min={0} defaultValue={0} />}
          </Field>
          <Field label="Budget from (₹/yr)" hint="Internal only">
            {(p) => (
              <Input {...p} name="ctc_min" type="number" defaultValue={opening?.ctc_min ?? ''} />
            )}
          </Field>
          <Field label="Budget to (₹/yr)">
            {(p) => (
              <Input {...p} name="ctc_max" type="number" defaultValue={opening?.ctc_max ?? ''} />
            )}
          </Field>
          <Field label="Hiring manager">
            {(p) => <EmployeePicker {...p} value={manager} onChange={setManager} />}
          </Field>
          <Field label="Applications close on">
            {(p) => (
              <Input {...p} name="closes_on" type="date" defaultValue={opening?.closes_on ?? ''} />
            )}
          </Field>
        </div>
        <Field label="Description">
          {(p) => <Textarea {...p} name="description" defaultValue={opening?.description} />}
        </Field>
        <Field label="Requirements">
          {(p) => <Textarea {...p} name="requirements" defaultValue={opening?.requirements} />}
        </Field>
        <div className="flex justify-end gap-2">
          <Button type="button" variant="secondary" onClick={onClose}>
            Cancel
          </Button>
          <Button type="submit" loading={save.isPending}>
            Save
          </Button>
        </div>
      </form>
    </Dialog>
  );
}

// ---------------------------------------------------------------------------- pipeline
export function PipelinePage() {
  const { id = '' } = useParams();
  const { can } = useAuth();
  const queryClient = useQueryClient();
  const [selected, setSelected] = useState<string | null>(null);
  const [adding, setAdding] = useState(false);
  const [dragging, setDragging] = useState<string | null>(null);
  const { data, isLoading, error } = useQuery({
    queryKey: ['pipeline', id],
    queryFn: () =>
      api<{ opening: Opening; columns: Record<string, Card_[]> }>(
        `/recruitment/openings/${id}/pipeline/`,
      ),
  });
  const refresh = () => {
    void queryClient.invalidateQueries({ queryKey: ['pipeline', id] });
    void queryClient.invalidateQueries({ queryKey: ['openings'] });
  };
  const status = useMutation({
    mutationFn: (s: string) =>
      api(`/recruitment/openings/${id}/status/`, { method: 'POST', body: { status: s } }),
    onSuccess: refresh,
  });
  const move = useMutation({
    mutationFn: ({ app, stage }: { app: string; stage: string }) =>
      api(`/recruitment/applications/${app}/move/`, { method: 'POST', body: { stage } }),
    onSuccess: refresh,
  });
  if (isLoading) return <Spinner />;
  if (!data) return <ErrorMessage error={error} />;
  const o = data.opening;
  const editable = can('recruitment.edit', 'company');
  return (
    <>
      <PageHeader
        title={o.title}
        description={`${o.department.name} · ${o.branch.name} · ${o.positions} position(s)`}
        actions={
          <div className="flex flex-wrap gap-2">
            {editable && o.status !== 'open' && (
              <Button size="sm" onClick={() => status.mutate('open')}>
                Open for applications
              </Button>
            )}
            {editable && o.status === 'open' && (
              <Button size="sm" variant="secondary" onClick={() => status.mutate('on_hold')}>
                Put on hold
              </Button>
            )}
            {editable && o.status !== 'closed' && (
              <Button size="sm" variant="secondary" onClick={() => status.mutate('closed')}>
                Close
              </Button>
            )}
            {can('recruitment.create', 'company') && (
              <Button size="sm" onClick={() => setAdding(true)}>
                <Plus className="size-4" aria-hidden /> Add candidate
              </Button>
            )}
          </div>
        }
      />
      <ErrorMessage error={move.error ?? status.error} />
      <div className="flex gap-3 overflow-x-auto pb-2" aria-label="Candidate pipeline">
        {STAGES.map((stage) => (
          <section
            key={stage}
            aria-label={STAGE_LABEL[stage]}
            className="w-64 shrink-0 rounded-lg bg-slate-100 p-2"
            onDragOver={(e) => editable && stage !== 'hired' && e.preventDefault()}
            onDrop={() => {
              if (dragging && stage !== 'hired') move.mutate({ app: dragging, stage });
              setDragging(null);
            }}
          >
            <h2 className="mb-2 flex justify-between px-1 text-xs font-semibold uppercase tracking-wide text-slate-600">
              {STAGE_LABEL[stage]} <span>{data.columns[stage]?.length ?? 0}</span>
            </h2>
            <ul className="space-y-2">
              {(data.columns[stage] ?? []).map((c) => (
                <li
                  key={c.public_id}
                  draggable={editable && stage !== 'hired'}
                  onDragStart={() => setDragging(c.public_id)}
                  className="cursor-pointer rounded-md bg-white p-2 text-sm shadow-sm hover:ring-2 hover:ring-indigo-200"
                >
                  <button
                    type="button"
                    className="w-full text-left"
                    onClick={() => setSelected(c.public_id)}
                  >
                    <span className="font-medium">{c.candidate.name}</span>
                    <span className="block text-xs text-slate-500">
                      {Number(c.candidate.experience_years)} yrs{' '}
                      {c.candidate.current_company && `· ${c.candidate.current_company}`}
                    </span>
                    {c.avg_rating !== null && (
                      <span className="text-xs text-amber-700">★ {c.avg_rating}</span>
                    )}
                  </button>
                </li>
              ))}
            </ul>
          </section>
        ))}
      </div>
      {(['rejected', 'withdrawn'] as const).map((s) =>
        data.columns[s]?.length ? (
          <p key={s} className="mt-3 text-sm text-slate-600">
            {STAGE_LABEL[s]}:{' '}
            {data.columns[s]!.map((c, i) => (
              <span key={c.public_id}>
                {i > 0 && ', '}
                <button
                  type="button"
                  className="text-indigo-700 hover:underline"
                  onClick={() => setSelected(c.public_id)}
                >
                  {c.candidate.name}
                </button>
              </span>
            ))}
          </p>
        ) : null,
      )}
      <ApplicationDialog id={selected} onClose={() => setSelected(null)} onChange={refresh} />
      <AddCandidateDialog
        opening={o.public_id}
        open={adding}
        onClose={() => {
          setAdding(false);
          refresh();
        }}
      />
    </>
  );
}

function AddCandidateDialog({
  opening,
  open,
  onClose,
}: {
  opening: string;
  open: boolean;
  onClose: () => void;
}) {
  const add = useMutation({
    mutationFn: (fd: FormData) => api('/recruitment/applications/', { method: 'POST', form: fd }),
    onSuccess: onClose,
  });
  return (
    <Dialog open={open} onClose={onClose} title="Add candidate">
      <form
        className="space-y-3"
        onSubmit={(e) => {
          e.preventDefault();
          const fd = new FormData(e.currentTarget);
          fd.append('opening', opening);
          if (!(fd.get('resume') as File)?.size) fd.delete('resume');
          add.mutate(fd);
        }}
      >
        <ErrorMessage error={add.error} />
        <div className="grid gap-3 sm:grid-cols-2">
          <Field label="First name">{(p) => <Input {...p} name="first_name" required />}</Field>
          <Field label="Last name">{(p) => <Input {...p} name="last_name" />}</Field>
          <Field label="Email">{(p) => <Input {...p} name="email" type="email" required />}</Field>
          <Field label="Phone">{(p) => <Input {...p} name="phone" />}</Field>
          <Field label="Experience (years)">
            {(p) => <Input {...p} name="experience_years" type="number" step="0.5" min={0} />}
          </Field>
          <Field label="Source">
            {(p) => (
              <Select {...p} name="source" defaultValue="direct">
                <option value="direct">Added by HR</option>
                <option value="referral">Referral</option>
                <option value="agency">Agency</option>
                <option value="job_board">Job board</option>
              </Select>
            )}
          </Field>
        </div>
        <Field label="Resume" hint="PDF or Word, up to 5 MB">
          {(p) => (
            <Input {...p} name="resume" type="file" accept=".pdf,.doc,.docx" className="py-2" />
          )}
        </Field>
        <div className="flex justify-end gap-2">
          <Button type="button" variant="secondary" onClick={onClose}>
            Cancel
          </Button>
          <Button type="submit" loading={add.isPending}>
            Add
          </Button>
        </div>
      </form>
    </Dialog>
  );
}

function ApplicationDialog({
  id,
  onClose,
  onChange,
}: {
  id: string | null;
  onClose: () => void;
  onChange: () => void;
}) {
  const { can } = useAuth();
  const queryClient = useQueryClient();
  const [mode, setMode] = useState<'view' | 'interview' | 'offer' | 'reject' | 'convert'>('view');
  const [interviewers, setInterviewers] = useState<Ref[]>([]);
  const [picker, setPicker] = useState<Ref | null>(null);
  const [manager, setManager] = useState<Ref | null>(null);
  const masters = useMasters();
  const structures = useStructures();
  const { data: a, isLoading } = useQuery({
    queryKey: ['application', id],
    queryFn: () => api<Application>(`/recruitment/applications/${id}/`),
    enabled: id !== null,
  });
  const act = useMutation({
    mutationFn: ({ path, body }: { path: string; body?: Record<string, unknown> }) =>
      api(`/recruitment/applications/${id}/${path}/`, { method: 'POST', body }),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['application', id] });
      onChange();
      setMode('view');
      setInterviewers([]);
    },
  });
  const close = () => {
    setMode('view');
    onClose();
  };
  const editable = can('recruitment.edit', 'company');
  const offer = a?.offer;
  return (
    <Dialog
      open={id !== null}
      onClose={close}
      title={a ? `${a.candidate.name} · ${a.opening.title}` : 'Candidate'}
      wide
    >
      {isLoading || !a ? (
        <Spinner />
      ) : (
        <div className="space-y-4 text-sm">
          <ErrorMessage error={act.error} />
          <div className="flex flex-wrap items-center gap-2">
            <Badge tone={stageTone(a.stage)}>{STAGE_LABEL[a.stage]}</Badge>
            {a.avg_rating !== null && <span className="text-amber-700">★ {a.avg_rating}</span>}
            {a.rejection_reason && <span className="text-slate-500">{a.rejection_reason}</span>}
          </div>
          <dl className="grid gap-2 sm:grid-cols-3">
            {(
              [
                ['Email', a.candidate.email],
                ['Phone', a.candidate.phone || '—'],
                ['Experience', `${Number(a.candidate.experience_years)} years`],
                ['Current company', a.candidate.current_company || '—'],
                [
                  'Expected CTC',
                  a.candidate.expected_ctc
                    ? formatINR(a.candidate.expected_ctc, { whole: true })
                    : '—',
                ],
                [
                  'Notice period',
                  a.candidate.notice_period_days ? `${a.candidate.notice_period_days} days` : '—',
                ],
              ] as const
            ).map(([k, v]) => (
              <div key={k}>
                <dt className="text-xs text-slate-500">{k}</dt>
                <dd>{v}</dd>
              </div>
            ))}
          </dl>
          {mode === 'view' && (
            <div className="flex flex-wrap gap-2">
              {a.candidate.has_resume && (
                <Button
                  size="sm"
                  variant="secondary"
                  onClick={() => void openUrl(`/recruitment/applications/${a.public_id}/resume/`)}
                >
                  <Download className="size-4" aria-hidden /> Resume
                </Button>
              )}
              {editable && !['hired', 'rejected', 'withdrawn'].includes(a.stage) && (
                <>
                  <Button size="sm" variant="secondary" onClick={() => setMode('interview')}>
                    Schedule interview
                  </Button>
                  {(!offer || ['declined', 'withdrawn'].includes(offer.status)) && (
                    <Button size="sm" variant="secondary" onClick={() => setMode('offer')}>
                      Make offer
                    </Button>
                  )}
                  <Button size="sm" variant="danger" onClick={() => setMode('reject')}>
                    Reject
                  </Button>
                </>
              )}
            </div>
          )}
          {mode === 'reject' && (
            <form
              className="flex flex-wrap items-end gap-2"
              onSubmit={(e) => {
                e.preventDefault();
                act.mutate({
                  path: 'move',
                  body: { stage: 'rejected', reason: new FormData(e.currentTarget).get('reason') },
                });
              }}
            >
              <Field label="Reason" className="flex-1">
                {(p) => <Input {...p} name="reason" required />}
              </Field>
              <Button type="submit" variant="danger" loading={act.isPending}>
                Reject
              </Button>
              <Button type="button" variant="secondary" onClick={() => setMode('view')}>
                Cancel
              </Button>
            </form>
          )}
          {mode === 'interview' && (
            <form
              className="space-y-3 rounded-md border border-slate-200 p-3"
              onSubmit={(e) => {
                e.preventDefault();
                const f = Object.fromEntries(new FormData(e.currentTarget).entries()) as Record<
                  string,
                  string
                >;
                act.mutate({
                  path: 'interviews',
                  body: {
                    ...f,
                    scheduled_at: new Date(f.scheduled_at!).toISOString(),
                    interviewer_employees: interviewers.map((x) => x.public_id),
                  },
                });
              }}
            >
              <div className="grid gap-3 sm:grid-cols-3">
                <Field label="Round">
                  {(p) => <Input {...p} name="round_name" required defaultValue="Technical" />}
                </Field>
                <Field label="When">
                  {(p) => <Input {...p} name="scheduled_at" type="datetime-local" required />}
                </Field>
                <Field label="Mode">
                  {(p) => (
                    <Select {...p} name="mode">
                      <option value="video">Video</option>
                      <option value="in_person">In person</option>
                      <option value="phone">Phone</option>
                    </Select>
                  )}
                </Field>
              </div>
              <Field label="Meeting link or room">{(p) => <Input {...p} name="location" />}</Field>
              <Field
                label="Interviewers"
                hint={interviewers.map((x) => x.name).join(', ') || 'Add at least one'}
              >
                {(p) => (
                  <EmployeePicker
                    {...p}
                    value={picker}
                    onChange={(v) => {
                      if (v && !interviewers.some((x) => x.public_id === v.public_id))
                        setInterviewers([...interviewers, v]);
                      setPicker(null);
                    }}
                  />
                )}
              </Field>
              <div className="flex justify-end gap-2">
                <Button type="button" variant="secondary" onClick={() => setMode('view')}>
                  Cancel
                </Button>
                <Button type="submit" loading={act.isPending} disabled={!interviewers.length}>
                  Schedule
                </Button>
              </div>
            </form>
          )}
          {mode === 'offer' && (
            <form
              className="space-y-3 rounded-md border border-slate-200 p-3"
              onSubmit={(e) => {
                e.preventDefault();
                const f = Object.fromEntries(new FormData(e.currentTarget).entries());
                act.mutate({
                  path: 'offer',
                  body: { ...f, reporting_manager: manager?.public_id ?? null },
                });
              }}
            >
              <div className="grid gap-3 sm:grid-cols-3">
                {(
                  [
                    ['designation', 'Designation', masters.designations],
                    ['department', 'Department', masters.departments],
                    ['branch', 'Location', masters.branches],
                  ] as const
                ).map(([name, label, list]) => (
                  <Field key={name} label={label}>
                    {(p) => (
                      <Select {...p} name={name} required>
                        <option value="">Choose…</option>
                        {list.map((x) => (
                          <option key={x.public_id} value={x.public_id}>
                            {x.name}
                          </option>
                        ))}
                      </Select>
                    )}
                  </Field>
                ))}
                <Field label="Annual CTC (₹)">
                  {(p) => <Input {...p} name="annual_ctc" type="number" min={1} required />}
                </Field>
                <Field label="Salary structure">
                  {(p) => (
                    <Select {...p} name="structure" required>
                      {structures.data?.map((s) => (
                        <option key={s.public_id} value={s.public_id}>
                          {s.name}
                        </option>
                      ))}
                    </Select>
                  )}
                </Field>
                <Field label="Reporting manager">
                  {(p) => <EmployeePicker {...p} value={manager} onChange={setManager} />}
                </Field>
                <Field label="Joining date">
                  {(p) => (
                    <Input {...p} name="joining_date" type="date" required min={todayIso()} />
                  )}
                </Field>
                <Field label="Offer valid until">
                  {(p) => <Input {...p} name="valid_until" type="date" required min={todayIso()} />}
                </Field>
              </div>
              <div className="flex justify-end gap-2">
                <Button type="button" variant="secondary" onClick={() => setMode('view')}>
                  Cancel
                </Button>
                <Button type="submit" loading={act.isPending}>
                  Save offer
                </Button>
              </div>
            </form>
          )}
          {offer && (
            <Card className="p-3">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <p>
                  <strong>Offer</strong> · {offer.designation.name},{' '}
                  {formatINR(offer.annual_ctc, { whole: true })} a year, joining{' '}
                  {formatDate(offer.joining_date)}{' '}
                  <Badge
                    tone={
                      offer.status === 'accepted'
                        ? 'green'
                        : offer.status === 'sent'
                          ? 'blue'
                          : offer.status === 'draft'
                            ? 'gray'
                            : 'red'
                    }
                  >
                    {offer.status}
                  </Badge>
                </p>
                <div className="flex flex-wrap gap-2">
                  {offer.has_letter && (
                    <Button
                      size="sm"
                      variant="ghost"
                      onClick={() =>
                        void openUrl(`/recruitment/applications/${a.public_id}/offer/letter/`)
                      }
                    >
                      Offer letter
                    </Button>
                  )}
                  {editable && offer.status === 'draft' && (
                    <Button
                      size="sm"
                      onClick={() => act.mutate({ path: 'offer/send' })}
                      loading={act.isPending}
                    >
                      Send offer
                    </Button>
                  )}
                  {editable && offer.status === 'sent' && (
                    <>
                      <Button
                        size="sm"
                        variant="secondary"
                        onClick={() =>
                          act.mutate({ path: 'offer/response', body: { accept: true } })
                        }
                      >
                        Mark accepted
                      </Button>
                      <Button
                        size="sm"
                        variant="secondary"
                        onClick={() =>
                          act.mutate({
                            path: 'offer/response',
                            body: { accept: false, reason: 'Declined' },
                          })
                        }
                      >
                        Mark declined
                      </Button>
                    </>
                  )}
                  {can('recruitment.approve', 'company') &&
                    offer.status === 'accepted' &&
                    !offer.employee && (
                      <Button size="sm" onClick={() => setMode('convert')}>
                        Create employee
                      </Button>
                    )}
                  {offer.employee && (
                    <Link
                      to={`/admin/employees/${offer.employee.public_id}`}
                      className="text-indigo-700 hover:underline"
                    >
                      Employee {offer.employee.employee_code}
                    </Link>
                  )}
                </div>
              </div>
              {mode === 'convert' && (
                <form
                  className="mt-3 grid gap-3 sm:grid-cols-4"
                  onSubmit={(e) => {
                    e.preventDefault();
                    act.mutate({
                      path: 'offer/convert',
                      body: Object.fromEntries(new FormData(e.currentTarget).entries()),
                    });
                  }}
                >
                  <Field label="Gender">
                    {(p) => (
                      <Select {...p} name="gender" required>
                        <option value="">Choose…</option>
                        <option value="female">Female</option>
                        <option value="male">Male</option>
                        <option value="other">Other</option>
                      </Select>
                    )}
                  </Field>
                  <Field label="Date of birth">
                    {(p) => <Input {...p} name="date_of_birth" type="date" />}
                  </Field>
                  <Field label="Work email" hint="Creates the ESS login">
                    {(p) => <Input {...p} name="work_email" type="email" />}
                  </Field>
                  <div className="flex items-end">
                    <Button type="submit" loading={act.isPending}>
                      Create employee
                    </Button>
                  </div>
                </form>
              )}
            </Card>
          )}
          <div>
            <h3 className="mb-1 font-semibold">Interviews</h3>
            {!a.interviews.length ? (
              <p className="text-slate-500">None yet.</p>
            ) : (
              <ul className="space-y-2">
                {a.interviews.map((iv) => (
                  <li key={iv.public_id} className="rounded-md border border-slate-200 p-2">
                    <p>
                      <strong>{iv.round_name}</strong> · {formatDateTime(iv.scheduled_at)} ·{' '}
                      {iv.interviewers.map((x) => x.name).join(', ')} <Badge>{iv.status}</Badge>
                    </p>
                    {iv.feedback?.map((f, i) => (
                      <p key={i} className="text-slate-600">
                        {f.interviewer}: ★ {f.rating} · {f.recommendation.replace('_', ' ')}{' '}
                        {f.comments && `— ${f.comments}`}
                      </p>
                    ))}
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

// ---------------------------------------------------------------------------- my interviews
type MyInterview = Interview & {
  candidate: string;
  opening: string;
  application: string;
  my_feedback: { rating: number; recommendation: string; comments: string } | null;
};

export function MyInterviewsPage() {
  const queryClient = useQueryClient();
  const [selected, setSelected] = useState<MyInterview | null>(null);
  const { data, isLoading, error } = useQuery({
    queryKey: ['my-interviews'],
    queryFn: () => api<Paginated<MyInterview>>('/recruitment/interviews/'),
  });
  const save = useMutation({
    mutationFn: (body: Record<string, unknown>) =>
      api(`/recruitment/interviews/${selected?.public_id}/feedback/`, { method: 'POST', body }),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['my-interviews'] });
      setSelected(null);
    },
  });
  return (
    <>
      <PageHeader title="My interviews" description="Interviews you are on, and your feedback." />
      <Card>
        {isLoading ? (
          <Spinner />
        ) : error ? (
          <ErrorMessage error={error} />
        ) : !data?.results.length ? (
          <EmptyState title="No interviews assigned to you" />
        ) : (
          <ul className="divide-y divide-slate-100">
            {data.results.map((iv) => (
              <li
                key={iv.public_id}
                className="flex flex-wrap items-center justify-between gap-2 px-4 py-3 text-sm"
              >
                <span>
                  <strong>{iv.candidate}</strong> · {iv.opening} · {iv.round_name}
                  <span className="block text-slate-500">
                    {formatDateTime(iv.scheduled_at)} · {iv.mode.replace('_', ' ')}{' '}
                    {iv.location && `· ${iv.location}`}
                  </span>
                </span>
                <span className="flex gap-2">
                  <Button
                    size="sm"
                    variant="ghost"
                    onClick={() => void openUrl(`/recruitment/interviews/${iv.public_id}/resume/`)}
                  >
                    Resume
                  </Button>
                  {iv.status !== 'cancelled' && (
                    <Button
                      size="sm"
                      variant={iv.my_feedback ? 'secondary' : 'primary'}
                      onClick={() => setSelected(iv)}
                    >
                      {iv.my_feedback ? `★ ${iv.my_feedback.rating} · edit` : 'Give feedback'}
                    </Button>
                  )}
                </span>
              </li>
            ))}
          </ul>
        )}
      </Card>
      <Dialog
        open={selected !== null}
        onClose={() => setSelected(null)}
        title={selected ? `Feedback · ${selected.candidate}` : ''}
      >
        <form
          className="space-y-3"
          onSubmit={(e) => {
            e.preventDefault();
            const f = Object.fromEntries(new FormData(e.currentTarget).entries());
            save.mutate({ ...f, rating: Number(f.rating) });
          }}
        >
          <ErrorMessage error={save.error} />
          <fieldset>
            <legend className="mb-1 text-sm font-medium">Rating</legend>
            <div className="flex gap-3">
              {[1, 2, 3, 4, 5].map((n) => (
                <label key={n} className="flex items-center gap-1 text-sm">
                  <input
                    type="radio"
                    name="rating"
                    value={n}
                    required
                    defaultChecked={selected?.my_feedback?.rating === n}
                  />{' '}
                  {n}
                </label>
              ))}
            </div>
          </fieldset>
          <Field label="Recommendation">
            {(p) => (
              <Select
                {...p}
                name="recommendation"
                required
                defaultValue={selected?.my_feedback?.recommendation ?? ''}
              >
                <option value="">Choose…</option>
                <option value="strong_yes">Strong yes</option>
                <option value="yes">Yes</option>
                <option value="no">No</option>
                <option value="strong_no">Strong no</option>
              </Select>
            )}
          </Field>
          <Field label="Comments">
            {(p) => (
              <Textarea {...p} name="comments" defaultValue={selected?.my_feedback?.comments} />
            )}
          </Field>
          <div className="flex justify-end gap-2">
            <Button type="button" variant="secondary" onClick={() => setSelected(null)}>
              Cancel
            </Button>
            <Button type="submit" loading={save.isPending}>
              Submit
            </Button>
          </div>
        </form>
      </Dialog>
    </>
  );
}

// ---------------------------------------------------------------------------- public pages
type PublicOpening = {
  public_id: string;
  title: string;
  department: string;
  location: string;
  employment_type: string;
  experience_min: number;
  experience_max: number | null;
  description: string;
  requirements: string;
  closes_on: string | null;
};

export function CareersPage() {
  const { companyId = '' } = useParams();
  const [applying, setApplying] = useState<PublicOpening | null>(null);
  const [done, setDone] = useState<string | null>(null);
  const { data, isLoading, error } = useQuery({
    queryKey: ['careers', companyId],
    queryFn: () =>
      api<{ company: string; openings: PublicOpening[] }>(`/public/careers/${companyId}/`),
  });
  const apply = useMutation({
    mutationFn: (fd: FormData) =>
      api<{ message: string }>(
        `/public/careers/${companyId}/openings/${applying?.public_id}/apply/`,
        { method: 'POST', form: fd },
      ),
    onSuccess: (r) => {
      setDone(r.message);
      setApplying(null);
    },
  });
  return (
    <main className="mx-auto max-w-3xl px-4 py-10">
      {isLoading ? (
        <Spinner />
      ) : error ? (
        <ErrorMessage error={error} />
      ) : (
        <>
          <h1 className="text-2xl font-semibold">Careers at {data?.company}</h1>
          {done && (
            <p role="status" className="mt-4 rounded-md bg-emerald-50 p-3 text-emerald-900">
              {done}
            </p>
          )}
          {!data?.openings.length ? (
            <p className="mt-6 text-slate-600">There are no open positions right now.</p>
          ) : (
            <ul className="mt-6 space-y-4">
              {data.openings.map((o) => (
                <li key={o.public_id}>
                  <Card className="p-4">
                    <h2 className="text-lg font-semibold">{o.title}</h2>
                    <p className="text-sm text-slate-600">
                      {o.department} · {o.location} · {o.experience_min}
                      {o.experience_max ? `–${o.experience_max}` : '+'} years
                      {o.closes_on && ` · apply by ${formatDate(o.closes_on)}`}
                    </p>
                    <p className="mt-2 whitespace-pre-line text-sm">{o.description}</p>
                    {o.requirements && (
                      <p className="mt-2 whitespace-pre-line text-sm text-slate-600">
                        {o.requirements}
                      </p>
                    )}
                    <Button
                      className="mt-3"
                      onClick={() => {
                        setApplying(o);
                        setDone(null);
                      }}
                    >
                      Apply
                    </Button>
                  </Card>
                </li>
              ))}
            </ul>
          )}
        </>
      )}
      <Dialog
        open={applying !== null}
        onClose={() => setApplying(null)}
        title={applying ? `Apply · ${applying.title}` : ''}
      >
        <form
          className="space-y-3"
          onSubmit={(e) => {
            e.preventDefault();
            apply.mutate(new FormData(e.currentTarget));
          }}
        >
          <ErrorMessage error={apply.error} />
          <div className="grid gap-3 sm:grid-cols-2">
            <Field label="First name">
              {(p) => <Input {...p} name="first_name" required autoComplete="given-name" />}
            </Field>
            <Field label="Last name">
              {(p) => <Input {...p} name="last_name" autoComplete="family-name" />}
            </Field>
            <Field label="Email">
              {(p) => <Input {...p} name="email" type="email" required autoComplete="email" />}
            </Field>
            <Field label="Phone">{(p) => <Input {...p} name="phone" autoComplete="tel" />}</Field>
            <Field label="Experience (years)">
              {(p) => <Input {...p} name="experience_years" type="number" step="0.5" min={0} />}
            </Field>
          </div>
          <Field label="Resume" hint="PDF or Word, up to 5 MB">
            {(p) => (
              <Input
                {...p}
                name="resume"
                type="file"
                accept=".pdf,.doc,.docx"
                required
                className="py-2"
              />
            )}
          </Field>
          <label className="flex items-start gap-2 text-sm">
            <input type="checkbox" name="consent" value="true" required className="mt-1 size-4" />I
            agree that this company may store and use my details to consider me for jobs.
          </label>
          <div className="flex justify-end">
            <Button type="submit" loading={apply.isPending}>
              Submit application
            </Button>
          </div>
        </form>
      </Dialog>
    </main>
  );
}

export function OfferResponsePage() {
  const { token = '' } = useParams();
  const queryClient = useQueryClient();
  const [reason, setReason] = useState('');
  const { data, isLoading, error } = useQuery({
    queryKey: ['public-offer', token],
    queryFn: () =>
      api<{
        company: string;
        candidate: string;
        designation: string;
        joining_date: string;
        annual_ctc: string;
        valid_until: string;
        status: string;
        letter_url: string | null;
      }>(`/public/offers/${token}/`),
  });
  const respond = useMutation({
    mutationFn: (accept: boolean) =>
      api(`/public/offers/${token}/`, { method: 'POST', body: { accept, reason } }),
    onSuccess: () => void queryClient.invalidateQueries({ queryKey: ['public-offer', token] }),
  });
  return (
    <main className="mx-auto max-w-xl px-4 py-10">
      {isLoading ? (
        <Spinner />
      ) : error || !data ? (
        <ErrorMessage error={error ?? new Error('Offer not found')} />
      ) : (
        <Card className="space-y-3 p-6">
          <h1 className="text-xl font-semibold">Offer from {data.company}</h1>
          <p>
            Dear {data.candidate}, we are pleased to offer you the role of{' '}
            <strong>{data.designation}</strong> at {formatINR(data.annual_ctc, { whole: true })} a
            year, joining on {formatDate(data.joining_date)}.
          </p>
          {data.letter_url && (
            <a
              href={data.letter_url}
              target="_blank"
              rel="noopener"
              className="text-indigo-700 hover:underline"
            >
              Read the offer letter
            </a>
          )}
          <ErrorMessage error={respond.error} />
          {data.status === 'sent' ? (
            <>
              <p className="text-sm text-slate-600">
                Please respond by {formatDate(data.valid_until)}.
              </p>
              <div className="flex flex-wrap gap-2">
                <Button
                  onClick={() => respond.mutate(true)}
                  loading={respond.isPending && respond.variables}
                >
                  Accept offer
                </Button>
                <Input
                  aria-label="Reason (if declining)"
                  placeholder="Reason (optional)"
                  className="w-56"
                  value={reason}
                  onChange={(e) => setReason(e.target.value)}
                />
                <Button variant="secondary" onClick={() => respond.mutate(false)}>
                  Decline
                </Button>
              </div>
            </>
          ) : (
            <p
              role="status"
              className={cn(
                'rounded-md p-3',
                data.status === 'accepted' ? 'bg-emerald-50 text-emerald-900' : 'bg-slate-100',
              )}
            >
              {data.status === 'accepted'
                ? 'Thank you — you have accepted this offer. HR will be in touch about joining.'
                : `This offer is ${data.status}.`}
            </p>
          )}
        </Card>
      )}
    </main>
  );
}
