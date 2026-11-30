import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Plus, Trash2 } from 'lucide-react';
import { useState } from 'react';
import { Link, useParams } from 'react-router-dom';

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
import { formatDate, formatINR } from '@/lib/format';

type Scale = Record<string, string>;
type Cycle = {
  public_id: string;
  name: string;
  period_start: string;
  period_end: string;
  status: 'draft' | 'goal_setting' | 'review' | 'calibration' | 'closed';
  rating_scale: Scale;
  normalize: boolean;
  distribution: Record<string, string>;
  increment_matrix: Record<string, string>;
  revision_effective_from: string | null;
  revisions_applied_at: string | null;
  stages: Record<string, number>;
};
type PersonRef = { public_id: string; name: string; employee_code: string } | null;
type Goal = {
  id?: number;
  title: string;
  description: string;
  weightage: string;
  target: string;
  self_score?: number | null;
  self_comment?: string;
  manager_score?: number | null;
  manager_comment?: string;
};
type Appraisal = {
  public_id: string;
  cycle: { public_id: string; name: string; status: Cycle['status'] };
  employee: PersonRef;
  manager: PersonRef;
  reviewer: PersonRef;
  stage: 'goals' | 'goals_submitted' | 'self_review' | 'manager_review' | 'reviewer' | 'completed';
  self_score: string | null;
  manager_score: string | null;
  final_rating: number | null;
  normalized_rating: number | null;
  increment_percent: string | null;
  role: 'employee' | 'manager' | 'reviewer' | 'hr' | '';
  self_comments?: string;
  manager_comments?: string;
  reviewer_comments?: string;
  rating_scale?: Scale;
  goals?: Goal[];
};

const CYCLE_STEPS: Cycle['status'][] = ['draft', 'goal_setting', 'review', 'calibration', 'closed'];
const CYCLE_LABEL: Record<Cycle['status'], string> = {
  draft: 'Draft',
  goal_setting: 'Goal setting',
  review: 'Review',
  calibration: 'Calibration',
  closed: 'Closed',
};
const STAGE_LABEL: Record<Appraisal['stage'], string> = {
  goals: 'Setting goals',
  goals_submitted: 'Goals with manager',
  self_review: 'Self review',
  manager_review: 'Manager review',
  reviewer: 'With reviewer',
  completed: 'Completed',
};
const stageTone = (s: Appraisal['stage']) =>
  s === 'completed' ? 'green' : s === 'goals' || s === 'self_review' ? 'amber' : 'blue';
const ratingOf = (a: Appraisal) => a.normalized_rating ?? a.final_rating;

// ---------------------------------------------------------------------------- HR: cycles
export function CyclesPage() {
  const { can } = useAuth();
  const queryClient = useQueryClient();
  const [open, setOpen] = useState(false);
  const { data, isLoading } = useQuery({
    queryKey: ['perf-cycles'],
    queryFn: () => api<Paginated<Cycle>>('/performance/cycles/'),
  });
  const create = useMutation({
    mutationFn: (b: Record<string, unknown>) =>
      api<Cycle>('/performance/cycles/', { method: 'POST', body: b }),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['perf-cycles'] });
      setOpen(false);
    },
  });
  return (
    <>
      <PageHeader
        title="Appraisal cycles"
        description="Goals, reviews, calibration and salary revisions."
        actions={
          can('performance.create', 'company') && (
            <Button onClick={() => setOpen(true)}>
              <Plus className="size-4" aria-hidden /> New cycle
            </Button>
          )
        }
      />
      <Card>
        {isLoading ? (
          <Spinner />
        ) : !data?.results.length ? (
          <EmptyState title="No cycles yet" />
        ) : (
          <Table>
            <thead className="bg-slate-50">
              <tr>
                <Th>Cycle</Th>
                <Th>Period</Th>
                <Th>Status</Th>
                <Th className="text-right">Completed</Th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {data.results.map((c) => {
                const total = Object.values(c.stages).reduce((s, n) => s + n, 0);
                return (
                  <tr key={c.public_id} className="hover:bg-slate-50">
                    <Td>
                      <Link
                        className="font-medium text-indigo-700 hover:underline"
                        to={`/performance/cycles/${c.public_id}`}
                      >
                        {c.name}
                      </Link>
                    </Td>
                    <Td>
                      {formatDate(c.period_start)} – {formatDate(c.period_end)}
                    </Td>
                    <Td>
                      <Badge tone={c.status === 'closed' ? 'green' : 'blue'}>
                        {CYCLE_LABEL[c.status]}
                      </Badge>
                    </Td>
                    <Td className="text-right">
                      {c.stages.completed ?? 0}/{total}
                    </Td>
                  </tr>
                );
              })}
            </tbody>
          </Table>
        )}
      </Card>
      <Dialog open={open} onClose={() => setOpen(false)} title="New appraisal cycle">
        <form
          className="space-y-3"
          onSubmit={(e) => {
            e.preventDefault();
            const f = new FormData(e.currentTarget);
            create.mutate({
              name: f.get('name'),
              period_start: f.get('period_start'),
              period_end: f.get('period_end'),
              normalize: f.get('normalize') === 'on',
            });
          }}
        >
          <ErrorMessage error={create.error} />
          <Field label="Name">
            {(p) => <Input {...p} name="name" required placeholder="FY 2026-27 annual appraisal" />}
          </Field>
          <div className="grid gap-3 sm:grid-cols-2">
            <Field label="Period from">
              {(p) => <Input {...p} name="period_start" type="date" required />}
            </Field>
            <Field label="Period to">
              {(p) => <Input {...p} name="period_end" type="date" required />}
            </Field>
          </div>
          <label className="flex items-center gap-2 text-sm">
            <input type="checkbox" name="normalize" className="size-4" /> Normalise ratings to a
            distribution at calibration
          </label>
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

function ScaleTable({
  title,
  scale,
  values,
  suffix,
  editable,
  onSave,
  saving,
}: {
  title: string;
  scale: Scale;
  values: Record<string, string>;
  suffix: string;
  editable: boolean;
  saving: boolean;
  onSave: (v: Record<string, string>) => void;
}) {
  const ratings = Object.keys(scale).sort((a, b) => Number(b) - Number(a));
  return (
    <form
      className="space-y-2 p-4 text-sm"
      onSubmit={(e) => {
        e.preventDefault();
        const f = new FormData(e.currentTarget);
        onSave(Object.fromEntries(ratings.map((r) => [r, String(f.get(r) || '0')])));
      }}
    >
      <p className="font-medium">{title}</p>
      {ratings.map((r) => (
        <label key={r} className="flex items-center justify-between gap-2">
          <span>
            {r} · {scale[r]}
          </span>
          <span className="flex items-center gap-1">
            <Input
              aria-label={`${title} ${r}`}
              name={r}
              type="number"
              min={0}
              step="0.5"
              defaultValue={values[r] ?? ''}
              disabled={!editable}
              className="w-20 text-right"
            />
            {suffix}
          </span>
        </label>
      ))}
      {editable && (
        <Button size="sm" type="submit" variant="secondary" loading={saving}>
          Save
        </Button>
      )}
    </form>
  );
}

export function CyclePage() {
  const { id } = useParams();
  const { can } = useAuth();
  const queryClient = useQueryClient();
  const {
    data: c,
    isLoading,
    error,
  } = useQuery({
    queryKey: ['perf-cycle', id],
    queryFn: () => api<Cycle>(`/performance/cycles/${id}/`),
  });
  const appraisals = useQuery({
    queryKey: ['perf-appraisals', 'all', id],
    queryFn: () =>
      api<Paginated<Appraisal>>('/performance/appraisals/', {
        query: { view: 'all', cycle: id, page_size: 200 },
      }),
  });
  const proposals = useQuery({
    queryKey: ['perf-proposals', id],
    queryFn: () =>
      api<
        {
          appraisal: string;
          employee: PersonRef;
          rating: number | null;
          percent: string;
          current_ctc: string | null;
          new_ctc: string | null;
          applied: boolean;
        }[]
      >(`/performance/cycles/${id}/proposals/`),
    enabled: c !== undefined && ['calibration', 'closed'].includes(c.status),
  });
  const refresh = (d?: Cycle) => {
    if (d) queryClient.setQueryData(['perf-cycle', id], d);
    void queryClient.invalidateQueries({ queryKey: ['perf-cycles'] });
    void queryClient.invalidateQueries({ queryKey: ['perf-appraisals'] });
    void queryClient.invalidateQueries({ queryKey: ['perf-proposals', id] });
  };
  const act = useMutation({
    mutationFn: ({ path, body }: { path: string; body?: Record<string, unknown> }) =>
      api<Cycle>(`/performance/cycles/${id}/${path}/`, { method: 'POST', body }),
    onSuccess: refresh,
  });
  const patch = useMutation({
    mutationFn: (b: Record<string, unknown>) =>
      api<Cycle>(`/performance/cycles/${id}/`, { method: 'PATCH', body: b }),
    onSuccess: refresh,
  });
  const apply = useMutation({
    mutationFn: () =>
      api<{ revised: number }>(`/performance/cycles/${id}/apply/`, { method: 'POST' }),
    onSuccess: () => refresh(),
  });
  const adjust = useMutation({
    mutationFn: ({ a, rating }: { a: string; rating: number }) =>
      api(`/performance/appraisals/${a}/adjust/`, { method: 'POST', body: { rating } }),
    onSuccess: () => refresh(),
  });

  if (isLoading) return <Spinner />;
  if (!c) return <ErrorMessage error={error} />;
  const edit = can('performance.edit', 'company');
  const approve = can('performance.approve', 'company');
  const next = CYCLE_STEPS[CYCLE_STEPS.indexOf(c.status) + 1];
  const scale = c.rating_scale;
  const ratings = Object.keys(scale).sort((a, b) => Number(b) - Number(a));
  return (
    <>
      <PageHeader
        title={c.name}
        description={`${formatDate(c.period_start)} – ${formatDate(c.period_end)}`}
        actions={
          <div className="flex flex-wrap gap-2">
            {c.status === 'draft' && edit && (
              <Button loading={act.isPending} onClick={() => act.mutate({ path: 'launch' })}>
                Launch goal setting
              </Button>
            )}
            {c.status !== 'draft' && next && edit && (
              <Button
                variant="secondary"
                loading={act.isPending}
                onClick={() => {
                  if (window.confirm(`Move the cycle to ${CYCLE_LABEL[next]}?`))
                    act.mutate({ path: 'advance', body: { status: next } });
                }}
              >
                Move to {CYCLE_LABEL[next]}
              </Button>
            )}
            {c.status === 'calibration' && approve && (
              <Button loading={act.isPending} onClick={() => act.mutate({ path: 'calibrate' })}>
                {c.normalize ? 'Normalise ratings' : 'Recalculate'}
              </Button>
            )}
          </div>
        }
      />
      <ErrorMessage error={act.error ?? patch.error ?? apply.error ?? adjust.error} />
      <ol className="mb-4 flex flex-wrap gap-2 text-xs">
        {CYCLE_STEPS.map((s) => (
          <li key={s}>
            <Badge
              tone={
                s === c.status
                  ? 'blue'
                  : CYCLE_STEPS.indexOf(s) < CYCLE_STEPS.indexOf(c.status)
                    ? 'green'
                    : 'gray'
              }
            >
              {CYCLE_LABEL[s]}
            </Badge>
          </li>
        ))}
      </ol>
      <div className="grid gap-4 lg:grid-cols-3">
        <Card className="lg:col-span-2">
          <CardHeader title="Appraisals" />
          {appraisals.isLoading ? (
            <Spinner />
          ) : !appraisals.data?.results.length ? (
            <EmptyState title="Launch the cycle to create appraisals" />
          ) : (
            <Table>
              <thead className="bg-slate-50">
                <tr>
                  <Th>Employee</Th>
                  <Th>Manager</Th>
                  <Th>Stage</Th>
                  <Th className="text-right">Score</Th>
                  <Th>Rating</Th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {appraisals.data.results.map((a) => (
                  <tr key={a.public_id} className="hover:bg-slate-50">
                    <Td>
                      <Link
                        className="text-indigo-700 hover:underline"
                        to={`/performance/appraisals/${a.public_id}`}
                      >
                        {a.employee?.name}
                      </Link>
                      <span className="block text-xs text-slate-500">
                        {a.employee?.employee_code}
                      </span>
                    </Td>
                    <Td>{a.manager?.name ?? '—'}</Td>
                    <Td>
                      <Badge tone={stageTone(a.stage)}>{STAGE_LABEL[a.stage]}</Badge>
                    </Td>
                    <Td className="text-right">{a.manager_score ?? a.self_score ?? '—'}</Td>
                    <Td>
                      {c.status === 'calibration' && approve && a.final_rating !== null ? (
                        <Select
                          aria-label={`Rating for ${a.employee?.name}`}
                          className="w-24"
                          value={String(ratingOf(a) ?? '')}
                          onChange={(e) =>
                            adjust.mutate({ a: a.public_id, rating: Number(e.target.value) })
                          }
                        >
                          {ratings.map((r) => (
                            <option key={r} value={r}>
                              {r}
                            </option>
                          ))}
                        </Select>
                      ) : (
                        <>
                          {ratingOf(a) ?? '—'}
                          {a.normalized_rating !== null &&
                            a.final_rating !== a.normalized_rating && (
                              <span className="ml-1 text-xs text-slate-500">
                                (was {a.final_rating})
                              </span>
                            )}
                        </>
                      )}
                    </Td>
                  </tr>
                ))}
              </tbody>
            </Table>
          )}
        </Card>
        <div className="space-y-4">
          <Card>
            <ScaleTable
              title="Target distribution"
              scale={scale}
              values={c.distribution}
              suffix="%"
              editable={edit && c.status !== 'closed'}
              saving={patch.isPending}
              onSave={(v) => patch.mutate({ distribution: v })}
            />
            <label className="flex items-center gap-2 px-4 pb-4 text-sm">
              <input
                type="checkbox"
                className="size-4"
                checked={c.normalize}
                disabled={!edit || c.status === 'closed'}
                onChange={(e) => patch.mutate({ normalize: e.target.checked })}
              />{' '}
              Normalise to this distribution
            </label>
          </Card>
          <Card>
            <ScaleTable
              title="Increment by rating"
              scale={scale}
              values={c.increment_matrix}
              suffix="%"
              editable={edit && !c.revisions_applied_at}
              saving={patch.isPending}
              onSave={(v) => patch.mutate({ increment_matrix: v })}
            />
            <form
              className="flex items-end gap-2 px-4 pb-4"
              onSubmit={(e) => {
                e.preventDefault();
                patch.mutate({ revision_effective_from: new FormData(e.currentTarget).get('eff') });
              }}
            >
              <Field label="Revision effective from">
                {(p) => (
                  <Input
                    {...p}
                    name="eff"
                    type="date"
                    defaultValue={c.revision_effective_from ?? ''}
                    disabled={!edit || !!c.revisions_applied_at}
                  />
                )}
              </Field>
              {edit && !c.revisions_applied_at && (
                <Button size="sm" type="submit" variant="secondary">
                  Set
                </Button>
              )}
            </form>
          </Card>
        </div>
      </div>
      {proposals.data && (
        <Card className="mt-4">
          <CardHeader
            title="Salary revision proposals"
            description={
              c.revisions_applied_at
                ? `Applied ${formatDate(c.revisions_applied_at)}`
                : 'New CTC is rounded to the nearest ₹100. Applied when the cycle is closed.'
            }
            actions={
              c.status === 'closed' &&
              approve &&
              !c.revisions_applied_at && (
                <Button
                  loading={apply.isPending}
                  onClick={() => {
                    if (
                      window.confirm(
                        'Create salary revisions and increment letters for everyone listed?',
                      )
                    )
                      apply.mutate();
                  }}
                >
                  Apply revisions
                </Button>
              )
            }
          />
          {apply.data && (
            <p className="px-4 pb-2 text-sm text-emerald-700">
              {apply.data.revised} salaries revised.
            </p>
          )}
          {!proposals.data.length ? (
            <EmptyState title="No final ratings yet" />
          ) : (
            <Table>
              <thead className="bg-slate-50">
                <tr>
                  <Th>Employee</Th>
                  <Th>Rating</Th>
                  <Th className="text-right">Increment</Th>
                  <Th className="text-right">Current CTC</Th>
                  <Th className="text-right">New CTC</Th>
                  <Th />
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {proposals.data.map((p) => (
                  <tr key={p.appraisal}>
                    <Td>{p.employee?.name}</Td>
                    <Td>{p.rating ?? '—'}</Td>
                    <Td className="text-right">{Number(p.percent)}%</Td>
                    <Td className="text-right">
                      {p.current_ctc ? formatINR(p.current_ctc, { whole: true }) : '—'}
                    </Td>
                    <Td className="text-right">
                      {p.new_ctc ? formatINR(p.new_ctc, { whole: true }) : '—'}
                    </Td>
                    <Td>{p.applied && <Badge tone="green">applied</Badge>}</Td>
                  </tr>
                ))}
              </tbody>
            </Table>
          )}
        </Card>
      )}
    </>
  );
}

// ---------------------------------------------------------------------------- ESS / manager
export function MyAppraisalsPage() {
  const [view, setView] = useState<'mine' | 'team'>('mine');
  const { can } = useAuth();
  const { data, isLoading } = useQuery({
    queryKey: ['perf-appraisals', view],
    queryFn: () => api<Paginated<Appraisal>>('/performance/appraisals/', { query: { view } }),
  });
  const team = useQuery({
    queryKey: ['perf-appraisals', 'team'],
    queryFn: () =>
      api<Paginated<Appraisal>>('/performance/appraisals/', { query: { view: 'team' } }),
  });
  const hasTeam = (team.data?.count ?? 0) > 0;
  const pending = (a: Appraisal) =>
    (a.role === 'employee' && ['goals', 'self_review'].includes(a.stage)) ||
    (a.role === 'manager' && ['goals_submitted', 'manager_review'].includes(a.stage)) ||
    (a.role === 'reviewer' && a.stage === 'reviewer');
  return (
    <>
      <PageHeader title="Performance" description="Your goals and appraisals, and your team's." />
      {(hasTeam || can('performance.view', 'team')) && (
        <div className="mb-4 flex gap-2">
          <Button
            size="sm"
            variant={view === 'mine' ? 'primary' : 'secondary'}
            onClick={() => setView('mine')}
          >
            Mine
          </Button>
          <Button
            size="sm"
            variant={view === 'team' ? 'primary' : 'secondary'}
            onClick={() => setView('team')}
          >
            Team{hasTeam && ` (${team.data?.results.filter(pending).length ?? 0} to do)`}
          </Button>
        </div>
      )}
      <Card>
        {isLoading ? (
          <Spinner />
        ) : !data?.results.length ? (
          <EmptyState title={view === 'mine' ? 'No appraisal yet' : 'No team appraisals'} />
        ) : (
          <ul className="divide-y divide-slate-100 text-sm">
            {data.results.map((a) => (
              <li
                key={a.public_id}
                className="flex flex-wrap items-center justify-between gap-2 px-4 py-3"
              >
                <span>
                  <Link
                    className="font-medium text-indigo-700 hover:underline"
                    to={`/performance/appraisals/${a.public_id}`}
                  >
                    {view === 'mine' ? a.cycle.name : a.employee?.name}
                  </Link>
                  <span className="block text-xs text-slate-500">
                    {view === 'mine'
                      ? `Manager: ${a.manager?.name ?? '—'}`
                      : `${a.cycle.name} · you are the ${a.role}`}
                  </span>
                </span>
                <span className="flex items-center gap-2">
                  {pending(a) && <Badge tone="amber">your turn</Badge>}
                  <Badge tone={stageTone(a.stage)}>{STAGE_LABEL[a.stage]}</Badge>
                  {ratingOf(a) !== null && <span className="text-xs">Rating {ratingOf(a)}</span>}
                </span>
              </li>
            ))}
          </ul>
        )}
      </Card>
    </>
  );
}

function GoalsEditor({ a, onSaved }: { a: Appraisal; onSaved: (d: Appraisal) => void }) {
  const blank: Goal = { title: '', description: '', weightage: '', target: '' };
  const [goals, setGoals] = useState<Goal[]>(a.goals?.length ? a.goals : [blank]);
  const save = useMutation({
    mutationFn: (submit: boolean) =>
      api<Appraisal>(`/performance/appraisals/${a.public_id}/goals/`, {
        method: 'POST',
        body: { goals, submit },
      }),
    onSuccess: onSaved,
  });
  const total = goals.reduce((s, g) => s + (Number(g.weightage) || 0), 0);
  const set = (i: number, k: keyof Goal, v: string) =>
    setGoals(goals.map((g, j) => (j === i ? { ...g, [k]: v } : g)));
  return (
    <Card>
      <CardHeader title="Goals" description="Weightages must add up to 100." />
      <div className="space-y-3 p-4">
        <ErrorMessage error={save.error} />
        {goals.map((g, i) => (
          <div key={i} className="grid gap-2 rounded-md border border-slate-200 p-3 sm:grid-cols-6">
            <Input
              aria-label={`Goal ${i + 1} title`}
              className="sm:col-span-3"
              placeholder="Goal"
              value={g.title}
              onChange={(e) => set(i, 'title', e.target.value)}
            />
            <Input
              aria-label={`Goal ${i + 1} target`}
              className="sm:col-span-2"
              placeholder="Target / measure"
              value={g.target}
              onChange={(e) => set(i, 'target', e.target.value)}
            />
            <div className="flex items-center gap-1">
              <Input
                aria-label={`Goal ${i + 1} weightage`}
                type="number"
                min={1}
                max={100}
                placeholder="%"
                value={g.weightage}
                onChange={(e) => set(i, 'weightage', e.target.value)}
              />
              <Button
                size="sm"
                variant="ghost"
                aria-label="Remove goal"
                onClick={() => setGoals(goals.filter((_, j) => j !== i))}
              >
                <Trash2 className="size-4" aria-hidden />
              </Button>
            </div>
            <Textarea
              aria-label={`Goal ${i + 1} description`}
              className="sm:col-span-6"
              rows={2}
              placeholder="Description"
              value={g.description}
              onChange={(e) => set(i, 'description', e.target.value)}
            />
          </div>
        ))}
        <div className="flex flex-wrap items-center gap-2">
          <Button size="sm" variant="secondary" onClick={() => setGoals([...goals, blank])}>
            <Plus className="size-4" aria-hidden /> Add goal
          </Button>
          <span className={total === 100 ? 'text-sm text-emerald-700' : 'text-sm text-amber-700'}>
            Total {total}%
          </span>
          <span className="flex-1" />
          <Button
            size="sm"
            variant="secondary"
            loading={save.isPending}
            onClick={() => save.mutate(false)}
          >
            Save draft
          </Button>
          <Button
            size="sm"
            disabled={total !== 100}
            loading={save.isPending}
            onClick={() => save.mutate(true)}
          >
            Submit to manager
          </Button>
        </div>
      </div>
    </Card>
  );
}

function ReviewForm({
  a,
  who,
  onSaved,
}: {
  a: Appraisal;
  who: 'self' | 'manager';
  onSaved: (d: Appraisal) => void;
}) {
  const scale = a.rating_scale ?? {};
  const ratings = Object.keys(scale).sort((x, y) => Number(y) - Number(x));
  const save = useMutation({
    mutationFn: (body: Record<string, unknown>) =>
      api<Appraisal>(`/performance/appraisals/${a.public_id}/${who}-review/`, {
        method: 'POST',
        body,
      }),
    onSuccess: onSaved,
  });
  return (
    <Card>
      <CardHeader
        title={who === 'self' ? 'Your self review' : 'Manager review'}
        description="Score each goal against the rating scale."
      />
      <form
        className="space-y-3 p-4 text-sm"
        onSubmit={(e) => {
          e.preventDefault();
          const f = new FormData(e.currentTarget);
          save.mutate({
            summary: f.get('summary'),
            goals: (a.goals ?? []).map((g) => ({
              id: g.id,
              score: f.get(`score-${g.id}`),
              comment: f.get(`comment-${g.id}`),
            })),
          });
        }}
      >
        <ErrorMessage error={save.error} />
        {(a.goals ?? []).map((g) => (
          <div
            key={g.id}
            className="grid gap-2 rounded-md border border-slate-200 p-3 sm:grid-cols-4"
          >
            <div className="sm:col-span-4">
              <span className="font-medium">{g.title}</span>{' '}
              <span className="text-xs text-slate-500">
                {Number(g.weightage)}%{g.target && ` · ${g.target}`}
              </span>
              {who === 'manager' && g.self_score != null && (
                <span className="block text-xs text-slate-600">
                  Self: {g.self_score}
                  {g.self_comment && ` — ${g.self_comment}`}
                </span>
              )}
            </div>
            <Select
              aria-label={`Score for ${g.title}`}
              name={`score-${g.id}`}
              required
              defaultValue={String((who === 'self' ? g.self_score : g.manager_score) ?? '')}
            >
              <option value="">Score…</option>
              {ratings.map((r) => (
                <option key={r} value={r}>
                  {r} · {scale[r]}
                </option>
              ))}
            </Select>
            <Input
              aria-label={`Comment for ${g.title}`}
              name={`comment-${g.id}`}
              className="sm:col-span-3"
              placeholder="Comment"
              defaultValue={(who === 'self' ? g.self_comment : g.manager_comment) ?? ''}
            />
          </div>
        ))}
        <Field label="Overall comments">
          {(p) => (
            <Textarea
              {...p}
              name="summary"
              defaultValue={who === 'self' ? a.self_comments : a.manager_comments}
            />
          )}
        </Field>
        <div className="flex justify-end">
          <Button type="submit" loading={save.isPending}>
            Submit review
          </Button>
        </div>
      </form>
    </Card>
  );
}

export function AppraisalPage() {
  const { id } = useParams();
  const queryClient = useQueryClient();
  const [reject, setReject] = useState(false);
  const {
    data: a,
    isLoading,
    error,
  } = useQuery({
    queryKey: ['perf-appraisal', id],
    queryFn: () => api<Appraisal>(`/performance/appraisals/${id}/`),
  });
  const onSaved = (d: Appraisal) => {
    queryClient.setQueryData(['perf-appraisal', id], d);
    void queryClient.invalidateQueries({ queryKey: ['perf-appraisals'] });
    setReject(false);
  };
  const goalsReview = useMutation({
    mutationFn: (body: Record<string, unknown>) =>
      api<Appraisal>(`/performance/appraisals/${id}/goals-review/`, { method: 'POST', body }),
    onSuccess: onSaved,
  });
  const reviewer = useMutation({
    mutationFn: (body: Record<string, unknown>) =>
      api<Appraisal>(`/performance/appraisals/${id}/reviewer-review/`, { method: 'POST', body }),
    onSuccess: onSaved,
  });
  if (isLoading) return <Spinner />;
  if (!a) return <ErrorMessage error={error} />;
  const scale = a.rating_scale ?? {};
  const ratings = Object.keys(scale).sort((x, y) => Number(y) - Number(x));
  const cycle = a.cycle.status;
  const showGoalsEditor =
    (a.role === 'employee' || a.role === 'hr') && a.stage === 'goals' && cycle === 'goal_setting';
  return (
    <>
      <PageHeader
        title={a.role === 'employee' ? a.cycle.name : `${a.employee?.name} · ${a.cycle.name}`}
        description={`Manager: ${a.manager?.name ?? '—'}${a.reviewer ? ` · Reviewer: ${a.reviewer.name}` : ''}`}
        actions={<Badge tone={stageTone(a.stage)}>{STAGE_LABEL[a.stage]}</Badge>}
      />
      <div className="space-y-4">
        {a.stage === 'completed' && (
          <Card>
            <div className="grid gap-4 p-4 text-sm sm:grid-cols-4">
              <div>
                <p className="text-slate-500">Final rating</p>
                <p className="text-2xl font-semibold">{ratingOf(a) ?? '—'}</p>
                <p>{ratingOf(a) !== null && scale[String(ratingOf(a))]}</p>
              </div>
              <div>
                <p className="text-slate-500">Self score</p>
                <p className="text-lg">{a.self_score ?? '—'}</p>
              </div>
              <div>
                <p className="text-slate-500">Manager score</p>
                <p className="text-lg">{a.manager_score ?? '—'}</p>
              </div>
              <div>
                <p className="text-slate-500">Increment</p>
                <p className="text-lg">
                  {a.increment_percent !== null ? `${Number(a.increment_percent)}%` : 'Pending'}
                </p>
              </div>
            </div>
          </Card>
        )}
        {showGoalsEditor ? (
          <GoalsEditor a={a} onSaved={onSaved} />
        ) : a.stage === 'self_review' && a.role === 'employee' && cycle === 'review' ? (
          <ReviewForm a={a} who="self" onSaved={onSaved} />
        ) : a.stage === 'manager_review' && a.role === 'manager' ? (
          <ReviewForm a={a} who="manager" onSaved={onSaved} />
        ) : (
          <Card>
            <CardHeader title="Goals" />
            {!a.goals?.length ? (
              <EmptyState title="No goals yet" />
            ) : (
              <Table>
                <thead className="bg-slate-50">
                  <tr>
                    <Th>Goal</Th>
                    <Th className="text-right">Weight</Th>
                    <Th>Self</Th>
                    <Th>Manager</Th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-100">
                  {a.goals.map((g) => (
                    <tr key={g.id}>
                      <Td>
                        {g.title}
                        {(g.target || g.description) && (
                          <span className="block text-xs text-slate-500">
                            {g.target || g.description}
                          </span>
                        )}
                      </Td>
                      <Td className="text-right">{Number(g.weightage)}%</Td>
                      <Td>
                        {g.self_score ?? '—'}
                        {g.self_comment && (
                          <span className="block text-xs text-slate-500">{g.self_comment}</span>
                        )}
                      </Td>
                      <Td>
                        {g.manager_score ?? '—'}
                        {g.manager_comment && (
                          <span className="block text-xs text-slate-500">{g.manager_comment}</span>
                        )}
                      </Td>
                    </tr>
                  ))}
                </tbody>
              </Table>
            )}
            {a.stage === 'self_review' && a.role === 'employee' && cycle !== 'review' && (
              <p className="p-4 text-sm text-slate-600">
                Self review opens when HR moves the cycle to review.
              </p>
            )}
            {a.stage === 'goals' && a.role === 'employee' && cycle !== 'goal_setting' && (
              <p className="p-4 text-sm text-slate-600">Goal setting is closed for this cycle.</p>
            )}
          </Card>
        )}
        {a.stage === 'goals_submitted' && (a.role === 'manager' || a.role === 'hr') && (
          <Card>
            <div className="flex flex-wrap items-center gap-2 p-4">
              <ErrorMessage error={goalsReview.error} />
              <span className="flex-1 text-sm">Review the goals {a.employee?.name} submitted.</span>
              <Button variant="secondary" onClick={() => setReject(true)}>
                Send back
              </Button>
              <Button
                loading={goalsReview.isPending}
                onClick={() => goalsReview.mutate({ approve: true })}
              >
                Approve goals
              </Button>
            </div>
          </Card>
        )}
        {a.stage === 'reviewer' && a.role === 'reviewer' && (
          <Card>
            <CardHeader
              title="Reviewer sign-off"
              description={`Manager's rating: ${a.final_rating ?? '—'} (score ${a.manager_score ?? '—'}). Changing it needs a comment.`}
            />
            <form
              className="flex flex-wrap items-end gap-3 p-4"
              onSubmit={(e) => {
                e.preventDefault();
                const f = new FormData(e.currentTarget);
                reviewer.mutate({ rating: Number(f.get('rating')), comments: f.get('comments') });
              }}
            >
              <ErrorMessage error={reviewer.error} />
              <Field label="Rating">
                {(p) => (
                  <Select {...p} name="rating" defaultValue={String(a.final_rating ?? '')}>
                    {ratings.map((r) => (
                      <option key={r} value={r}>
                        {r} · {scale[r]}
                      </option>
                    ))}
                  </Select>
                )}
              </Field>
              <Field label="Comments" className="min-w-64 flex-1">
                {(p) => <Input {...p} name="comments" />}
              </Field>
              <Button type="submit" loading={reviewer.isPending}>
                Sign off
              </Button>
            </form>
          </Card>
        )}
        {(a.self_comments || a.manager_comments || a.reviewer_comments) && (
          <Card>
            <div className="space-y-2 p-4 text-sm">
              {a.self_comments && (
                <p>
                  <span className="font-medium">Self:</span> {a.self_comments}
                </p>
              )}
              {a.manager_comments && (
                <p>
                  <span className="font-medium">Manager:</span> {a.manager_comments}
                </p>
              )}
              {a.reviewer_comments && (
                <p>
                  <span className="font-medium">Reviewer:</span> {a.reviewer_comments}
                </p>
              )}
            </div>
          </Card>
        )}
      </div>
      <Dialog open={reject} onClose={() => setReject(false)} title="Send goals back">
        <form
          className="space-y-3"
          onSubmit={(e) => {
            e.preventDefault();
            goalsReview.mutate({
              approve: false,
              comment: new FormData(e.currentTarget).get('comment'),
            });
          }}
        >
          <Field label="What should change?">
            {(p) => <Textarea {...p} name="comment" required />}
          </Field>
          <div className="flex justify-end">
            <Button type="submit" loading={goalsReview.isPending}>
              Send back
            </Button>
          </div>
        </form>
      </Dialog>
    </>
  );
}
