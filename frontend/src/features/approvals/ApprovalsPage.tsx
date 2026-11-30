import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useState } from 'react';

import {
  Badge,
  Button,
  Card,
  EmptyState,
  ErrorMessage,
  Field,
  PageHeader,
  Spinner,
  statusTone,
  Tabs,
  Textarea,
} from '@/components/ui';
import { api, type Paginated } from '@/lib/api';
import { formatDate } from '@/lib/format';
import type { ApprovalRequest } from '@/lib/types';

type Box = 'inbox' | 'mine';

function label(field: string) {
  return field.replaceAll('_', ' ');
}

function ApprovalCard({ req }: { req: ApprovalRequest }) {
  const queryClient = useQueryClient();
  const [comment, setComment] = useState('');
  const act = useMutation({
    mutationFn: (decision: 'approve' | 'reject') =>
      api<ApprovalRequest>(`/approvals/${req.public_id}/act/`, {
        method: 'POST',
        body: { decision, comment },
      }),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['approvals'] });
      void queryClient.invalidateQueries({ queryKey: ['notifications'] });
    },
  });
  const changes = req.object_summary.changes ?? {};
  return (
    <Card className="p-4">
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div>
          <p className="font-medium text-slate-900">{req.title}</p>
          <p className="text-sm text-slate-500">
            {req.requester_name} · {formatDate(req.created_at)} · step {(req.current_step ?? 0) + 1}{' '}
            of {Math.max(req.steps.length, 1)}
          </p>
        </div>
        <Badge tone={statusTone(req.status)}>{req.status}</Badge>
      </div>
      {Object.keys(changes).length > 0 && (
        <dl className="mt-3 grid gap-2 rounded-md bg-slate-50 p-3 text-sm sm:grid-cols-2">
          {Object.entries(changes).map(([field, c]) => (
            <div key={field}>
              <dt className="text-xs uppercase tracking-wide text-slate-500">{label(field)}</dt>
              <dd>
                {c.from !== null && c.from !== undefined && (
                  <>
                    <span className="text-slate-500 line-through">{String(c.from || '—')}</span>{' '}
                    →{' '}
                  </>
                )}
                <strong>{String(c.to || '—')}</strong>
              </dd>
            </div>
          ))}
        </dl>
      )}
      {req.object_summary.reason && (
        <p className="mt-2 text-sm text-slate-600">Reason: {req.object_summary.reason}</p>
      )}
      {req.actions.length > 1 && (
        <ol className="mt-3 space-y-1 text-xs text-slate-500">
          {req.actions.map((a, i) => (
            <li key={i}>
              {formatDate(a.acted_at)} · {a.actor_name || a.actor} {a.action}
              {a.comment ? ` — “${a.comment}”` : ''}
            </li>
          ))}
        </ol>
      )}
      {req.can_act && (
        <div className="mt-4 space-y-3">
          <Field label="Comment" hint="Required when rejecting">
            {(p) => (
              <Textarea {...p} value={comment} onChange={(e) => setComment(e.target.value)} />
            )}
          </Field>
          <ErrorMessage error={act.error} />
          <div className="flex gap-2">
            <Button
              onClick={() => act.mutate('approve')}
              loading={act.isPending && act.variables === 'approve'}
            >
              Approve
            </Button>
            <Button
              variant="secondary"
              onClick={() => act.mutate('reject')}
              loading={act.isPending && act.variables === 'reject'}
            >
              Reject
            </Button>
          </div>
        </div>
      )}
    </Card>
  );
}

export function ApprovalsPage() {
  const [box, setBox] = useState<Box>('inbox');
  const { data, isLoading, error } = useQuery({
    queryKey: ['approvals', box],
    queryFn: () => api<Paginated<ApprovalRequest>>('/approvals/', { query: { box } }),
  });
  return (
    <>
      <PageHeader
        title="Approvals"
        description="Requests waiting for you, and requests you have raised."
      />
      <Tabs<Box>
        value={box}
        onChange={setBox}
        tabs={[
          { value: 'inbox', label: 'Waiting for me' },
          { value: 'mine', label: 'My requests' },
        ]}
      />
      {isLoading ? (
        <Spinner />
      ) : error ? (
        <ErrorMessage error={error} />
      ) : !data?.results.length ? (
        <Card>
          <EmptyState
            title={box === 'inbox' ? 'Nothing waiting for you' : 'You have not raised any requests'}
          />
        </Card>
      ) : (
        <div className="space-y-4">
          {data.results.map((r) => (
            <ApprovalCard key={r.public_id} req={r} />
          ))}
        </div>
      )}
    </>
  );
}
