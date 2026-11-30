import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Paperclip, Plus } from 'lucide-react';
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
  Pagination,
  Select,
  Spinner,
  Table,
  Td,
  Textarea,
  Th,
} from '@/components/ui';
import { api, type Paginated } from '@/lib/api';
import { cn } from '@/lib/cn';
import { formatDateTime } from '@/lib/format';

import { openUrl } from './AssetsPolicies';

type Comment = {
  public_id: string;
  author: string;
  body: string;
  is_internal: boolean;
  has_attachment: boolean;
  created_at: string;
  from_employee: boolean;
};
export type Ticket = {
  public_id: string;
  number: string;
  subject: string;
  category: { public_id: string; name: string };
  employee: { public_id: string; name: string; employee_code: string };
  priority: 'low' | 'medium' | 'high' | 'urgent';
  status: 'open' | 'in_progress' | 'waiting' | 'resolved' | 'closed';
  created_at: string;
  assignee: { id: number; name: string } | null;
  response_due: string;
  resolution_due: string;
  first_responded_at: string | null;
  resolved_at: string | null;
  csat: number | null;
  response_breached: boolean;
  resolution_breached: boolean;
  description?: string;
  comments?: Comment[];
};

const STATUS_LABEL: Record<Ticket['status'], string> = {
  open: 'Open',
  in_progress: 'In progress',
  waiting: 'Waiting on you',
  resolved: 'Resolved',
  closed: 'Closed',
};
const STATUS_TONE: Record<Ticket['status'], 'gray' | 'blue' | 'amber' | 'green'> = {
  open: 'gray',
  in_progress: 'blue',
  waiting: 'amber',
  resolved: 'green',
  closed: 'gray',
};
const PRIORITY_TONE: Record<Ticket['priority'], 'gray' | 'blue' | 'amber' | 'red'> = {
  low: 'gray',
  medium: 'blue',
  high: 'amber',
  urgent: 'red',
};

export function slaBadge(t: Ticket) {
  if (t.status === 'closed' || t.status === 'resolved')
    return t.resolution_breached ? <Badge tone="red">resolved late</Badge> : null;
  if (t.response_breached && !t.first_responded_at)
    return <Badge tone="red">response overdue</Badge>;
  if (t.resolution_breached) return <Badge tone="red">resolution overdue</Badge>;
  return null;
}

function Thread({ ticket, filePath }: { ticket: Ticket; filePath: (c: Comment) => string }) {
  return (
    <ol className="space-y-3">
      <li className="rounded-md bg-slate-50 p-3 text-sm">
        <p className="text-xs text-slate-500">
          {ticket.employee.name} · {formatDateTime(ticket.created_at)}
        </p>
        <p className="mt-1 whitespace-pre-line">{ticket.description}</p>
      </li>
      {ticket.comments?.map((c) => (
        <li
          key={c.public_id}
          className={cn(
            'rounded-md p-3 text-sm',
            c.is_internal
              ? 'border border-dashed border-amber-300 bg-amber-50'
              : c.from_employee
                ? 'bg-slate-50'
                : 'bg-indigo-50',
          )}
        >
          <p className="text-xs text-slate-500">
            {c.author} · {formatDateTime(c.created_at)}{' '}
            {c.is_internal && <Badge tone="amber">internal note</Badge>}
          </p>
          <p className="mt-1 whitespace-pre-line">{c.body}</p>
          {c.has_attachment && (
            <Button size="sm" variant="ghost" onClick={() => void openUrl(filePath(c))}>
              <Paperclip className="size-4" aria-hidden /> Attachment
            </Button>
          )}
        </li>
      ))}
    </ol>
  );
}

// ---------------------------------------------------------------------------- HR queue
export function HelpdeskQueuePage() {
  const [filter, setFilter] = useState('open,in_progress,waiting');
  const [scope, setScope] = useState('');
  const [page, setPage] = useState(1);
  const { data, isLoading, error } = useQuery({
    queryKey: ['tickets', filter, scope, page],
    queryFn: () =>
      api<Paginated<Ticket>>('/helpdesk/tickets/', {
        query: { status: filter, page, ...(scope ? { [scope]: 1 } : {}) },
      }),
    placeholderData: (p) => p,
  });
  return (
    <>
      <PageHeader
        title="Helpdesk"
        description="Employee questions, with response and resolution targets."
      />
      <Card>
        <div className="grid gap-3 border-b border-slate-200 p-4 sm:grid-cols-3">
          <Select
            aria-label="Status"
            value={filter}
            onChange={(e) => {
              setFilter(e.target.value);
              setPage(1);
            }}
          >
            <option value="open,in_progress,waiting">Open tickets</option>
            <option value="resolved">Resolved</option>
            <option value="closed">Closed</option>
            <option value="">All</option>
          </Select>
          <Select
            aria-label="Show"
            value={scope}
            onChange={(e) => {
              setScope(e.target.value);
              setPage(1);
            }}
          >
            <option value="">Everyone's</option>
            <option value="mine">Assigned to me</option>
            <option value="unassigned">Unassigned</option>
            <option value="breached">Past target</option>
          </Select>
        </div>
        {isLoading ? (
          <Spinner />
        ) : error ? (
          <ErrorMessage error={error} />
        ) : !data?.results.length ? (
          <EmptyState title="No tickets" />
        ) : (
          <>
            <Table>
              <thead className="bg-slate-50">
                <tr>
                  <Th>Ticket</Th>
                  <Th>From</Th>
                  <Th>Priority</Th>
                  <Th>Status</Th>
                  <Th className="hidden md:table-cell">Assignee</Th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {data.results.map((t) => (
                  <tr key={t.public_id} className="hover:bg-slate-50">
                    <Td className="whitespace-normal">
                      <Link
                        to={`/helpdesk/${t.public_id}`}
                        className="font-medium text-indigo-700 hover:underline"
                      >
                        {t.number} · {t.subject}
                      </Link>
                      <span className="block text-xs text-slate-500">
                        {t.category.name} · {formatDateTime(t.created_at)}
                      </span>
                    </Td>
                    <Td>{t.employee.name}</Td>
                    <Td>
                      <Badge tone={PRIORITY_TONE[t.priority]}>{t.priority}</Badge>
                    </Td>
                    <Td>
                      <span className="flex flex-wrap gap-1">
                        <Badge tone={STATUS_TONE[t.status]}>{STATUS_LABEL[t.status]}</Badge>
                        {slaBadge(t)}
                      </span>
                    </Td>
                    <Td className="hidden md:table-cell">{t.assignee?.name ?? '—'}</Td>
                  </tr>
                ))}
              </tbody>
            </Table>
            <Pagination page={page} pageSize={50} count={data.count} onPage={setPage} />
          </>
        )}
      </Card>
    </>
  );
}

export function TicketPage() {
  const { id = '' } = useParams();
  const { can } = useAuth();
  const queryClient = useQueryClient();
  const [body, setBody] = useState('');
  const [internal, setInternal] = useState(false);
  const {
    data: t,
    isLoading,
    error,
  } = useQuery({
    queryKey: ['ticket', id],
    queryFn: () => api<Ticket>(`/helpdesk/tickets/${id}/`),
  });
  const agents = useQuery({
    queryKey: ['helpdesk-agents'],
    queryFn: () => api<{ id: number; name: string }[]>('/helpdesk/tickets/agents/'),
    enabled: can('helpdesk.assign', 'company'),
  });
  const done = (d: Ticket) => {
    queryClient.setQueryData(['ticket', id], d);
    void queryClient.invalidateQueries({ queryKey: ['tickets'] });
  };
  const reply = useMutation({
    mutationFn: (fd: FormData) =>
      api<Ticket>(`/helpdesk/tickets/${id}/comment/`, { method: 'POST', form: fd }),
    onSuccess: (d) => {
      done(d);
      setBody('');
      setInternal(false);
    },
  });
  const act = useMutation({
    mutationFn: ({ path, body: b }: { path: string; body: Record<string, unknown> }) =>
      api<Ticket>(`/helpdesk/tickets/${id}/${path}/`, { method: 'POST', body: b }),
    onSuccess: done,
  });
  if (isLoading) return <Spinner />;
  if (!t) return <ErrorMessage error={error} />;
  const open = t.status !== 'closed';
  return (
    <>
      <PageHeader
        title={`${t.number} · ${t.subject}`}
        description={`${t.employee.name} (${t.employee.employee_code}) · ${t.category.name}`}
        actions={
          <span className="flex gap-1">
            <Badge tone={PRIORITY_TONE[t.priority]}>{t.priority}</Badge>
            <Badge tone={STATUS_TONE[t.status]}>{STATUS_LABEL[t.status]}</Badge>
            {slaBadge(t)}
          </span>
        }
      />
      <ErrorMessage error={reply.error ?? act.error} />
      <div className="grid gap-4 lg:grid-cols-3">
        <Card className="p-4 lg:col-span-2">
          <Thread
            ticket={t}
            filePath={(c) => `/helpdesk/tickets/${t.public_id}/attachment/?comment=${c.public_id}`}
          />
          {open && can('helpdesk.edit', 'company') && (
            <form
              className="mt-4 space-y-2"
              onSubmit={(e) => {
                e.preventDefault();
                const fd = new FormData(e.currentTarget);
                fd.set('body', body);
                fd.set('is_internal', String(internal));
                if (!(fd.get('attachment') as File)?.size) fd.delete('attachment');
                reply.mutate(fd);
              }}
            >
              <Field label={internal ? 'Internal note (HR only)' : 'Reply to employee'}>
                {(p) => (
                  <Textarea
                    {...p}
                    value={body}
                    onChange={(e) => setBody(e.target.value)}
                    required
                  />
                )}
              </Field>
              <div className="flex flex-wrap items-center justify-between gap-2">
                <span className="flex items-center gap-3 text-sm">
                  <label className="flex items-center gap-1">
                    <input
                      type="checkbox"
                      checked={internal}
                      onChange={(e) => setInternal(e.target.checked)}
                      className="size-4"
                    />{' '}
                    Internal note
                  </label>
                  <Input
                    aria-label="Attachment"
                    name="attachment"
                    type="file"
                    accept=".pdf,image/*"
                    className="h-8 w-56 py-1"
                  />
                </span>
                <Button type="submit" loading={reply.isPending}>
                  {internal ? 'Add note' : 'Send reply'}
                </Button>
              </div>
            </form>
          )}
        </Card>
        <Card className="space-y-3 p-4 text-sm">
          <p>
            <span className="text-slate-500">First response due</span>
            <br />
            {formatDateTime(t.response_due)}{' '}
            {t.first_responded_at && `(responded ${formatDateTime(t.first_responded_at)})`}
          </p>
          <p>
            <span className="text-slate-500">Resolution due</span>
            <br />
            {formatDateTime(t.resolution_due)}
          </p>
          {t.csat && (
            <p>
              <span className="text-slate-500">Rating</span>
              <br />
              {'★'.repeat(t.csat)}
            </p>
          )}
          {can('helpdesk.assign', 'company') && open && (
            <Field label="Assignee">
              {(p) => (
                <Select
                  {...p}
                  value={t.assignee?.id ?? ''}
                  onChange={(e) =>
                    act.mutate({
                      path: 'assign',
                      body: { assignee: e.target.value ? Number(e.target.value) : null },
                    })
                  }
                >
                  <option value="">Unassigned</option>
                  {agents.data?.map((a) => (
                    <option key={a.id} value={a.id}>
                      {a.name}
                    </option>
                  ))}
                </Select>
              )}
            </Field>
          )}
          {can('helpdesk.edit', 'company') && open && (
            <div className="flex flex-wrap gap-2">
              {t.status !== 'waiting' && t.status !== 'resolved' && (
                <Button
                  size="sm"
                  variant="secondary"
                  onClick={() => act.mutate({ path: 'status', body: { status: 'waiting' } })}
                >
                  Waiting on employee
                </Button>
              )}
              {t.status !== 'resolved' && (
                <Button
                  size="sm"
                  onClick={() => act.mutate({ path: 'status', body: { status: 'resolved' } })}
                >
                  Mark resolved
                </Button>
              )}
              {t.status === 'resolved' && (
                <Button
                  size="sm"
                  variant="secondary"
                  onClick={() => act.mutate({ path: 'status', body: { status: 'closed' } })}
                >
                  Close
                </Button>
              )}
            </div>
          )}
        </Card>
      </div>
    </>
  );
}

// ---------------------------------------------------------------------------- ESS
export function MyTicketsPage() {
  const queryClient = useQueryClient();
  const [open, setOpen] = useState(false);
  const { data, isLoading } = useQuery({
    queryKey: ['my-tickets'],
    queryFn: () => api<Paginated<Ticket>>('/me/tickets/'),
  });
  const categories = useQuery({
    queryKey: ['my-ticket-categories'],
    queryFn: () => api<{ public_id: string; name: string }[]>('/me/tickets/categories/'),
    enabled: open,
  });
  const create = useMutation({
    mutationFn: (fd: FormData) => api<Ticket>('/me/tickets/', { method: 'POST', form: fd }),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['my-tickets'] });
      setOpen(false);
    },
  });
  return (
    <>
      <PageHeader
        title="HR helpdesk"
        description="Ask HR or payroll a question and follow it here."
        actions={
          <Button onClick={() => setOpen(true)}>
            <Plus className="size-4" aria-hidden /> New ticket
          </Button>
        }
      />
      <Card>
        {isLoading ? (
          <Spinner />
        ) : !data?.results.length ? (
          <EmptyState title="No tickets yet" />
        ) : (
          <ul className="divide-y divide-slate-100">
            {data.results.map((t) => (
              <li
                key={t.public_id}
                className="flex flex-wrap items-center justify-between gap-2 px-4 py-3 text-sm"
              >
                <Link
                  to={`/me/helpdesk/${t.public_id}`}
                  className="font-medium text-indigo-700 hover:underline"
                >
                  {t.number} · {t.subject}
                </Link>
                <span className="flex gap-1">
                  <Badge tone={STATUS_TONE[t.status]}>
                    {t.status === 'waiting' ? 'Waiting on you' : STATUS_LABEL[t.status]}
                  </Badge>
                </span>
              </li>
            ))}
          </ul>
        )}
      </Card>
      <Dialog open={open} onClose={() => setOpen(false)} title="New ticket">
        <form
          className="space-y-3"
          onSubmit={(e) => {
            e.preventDefault();
            const fd = new FormData(e.currentTarget);
            if (!(fd.get('attachment') as File)?.size) fd.delete('attachment');
            create.mutate(fd);
          }}
        >
          <ErrorMessage error={create.error} />
          <div className="grid gap-3 sm:grid-cols-2">
            <Field label="Category">
              {(p) => (
                <Select {...p} name="category" required>
                  <option value="">Choose…</option>
                  {categories.data?.map((c) => (
                    <option key={c.public_id} value={c.public_id}>
                      {c.name}
                    </option>
                  ))}
                </Select>
              )}
            </Field>
            <Field label="Priority">
              {(p) => (
                <Select {...p} name="priority" defaultValue="medium">
                  <option value="low">Low</option>
                  <option value="medium">Medium</option>
                  <option value="high">High</option>
                  <option value="urgent">Urgent</option>
                </Select>
              )}
            </Field>
          </div>
          <Field label="Subject">
            {(p) => <Input {...p} name="subject" required maxLength={200} />}
          </Field>
          <Field label="Details">{(p) => <Textarea {...p} name="description" required />}</Field>
          <Field label="Attachment" hint="PDF or image, up to 5 MB">
            {(p) => (
              <Input {...p} name="attachment" type="file" accept=".pdf,image/*" className="py-2" />
            )}
          </Field>
          <div className="flex justify-end gap-2">
            <Button type="button" variant="secondary" onClick={() => setOpen(false)}>
              Cancel
            </Button>
            <Button type="submit" loading={create.isPending}>
              Send
            </Button>
          </div>
        </form>
      </Dialog>
    </>
  );
}

export function MyTicketPage() {
  const { id = '' } = useParams();
  const queryClient = useQueryClient();
  const [body, setBody] = useState('');
  const [rating, setRating] = useState(0);
  const {
    data: t,
    isLoading,
    error,
  } = useQuery({ queryKey: ['my-ticket', id], queryFn: () => api<Ticket>(`/me/tickets/${id}/`) });
  const done = (d: Ticket) => {
    queryClient.setQueryData(['my-ticket', id], d);
    void queryClient.invalidateQueries({ queryKey: ['my-tickets'] });
  };
  const reply = useMutation({
    mutationFn: (fd: FormData) =>
      api<Ticket>(`/me/tickets/${id}/comment/`, { method: 'POST', form: fd }),
    onSuccess: (d) => {
      done(d);
      setBody('');
    },
  });
  const close = useMutation({
    mutationFn: (comment: string) =>
      api<Ticket>(`/me/tickets/${id}/close/`, { method: 'POST', body: { csat: rating, comment } }),
    onSuccess: done,
  });
  const reopen = useMutation({
    mutationFn: () => api<Ticket>(`/me/tickets/${id}/reopen/`, { method: 'POST' }),
    onSuccess: done,
  });
  if (isLoading) return <Spinner />;
  if (!t) return <ErrorMessage error={error} />;
  return (
    <>
      <PageHeader
        title={`${t.number} · ${t.subject}`}
        description={t.category.name}
        actions={
          <Badge tone={STATUS_TONE[t.status]}>
            {t.status === 'waiting' ? 'Waiting on you' : STATUS_LABEL[t.status]}
          </Badge>
        }
      />
      <ErrorMessage error={reply.error ?? close.error ?? reopen.error} />
      <Card className="space-y-4 p-4">
        <Thread
          ticket={t}
          filePath={(c) => `/me/tickets/${t.public_id}/attachment/?comment=${c.public_id}`}
        />
        {t.status === 'resolved' && (
          <form
            className="space-y-2 rounded-md bg-emerald-50 p-3"
            onSubmit={(e) => {
              e.preventDefault();
              close.mutate(String(new FormData(e.currentTarget).get('comment') ?? ''));
            }}
          >
            <p className="text-sm font-medium">HR marked this resolved. How did we do?</p>
            <div className="flex gap-1" role="radiogroup" aria-label="Rating">
              {[1, 2, 3, 4, 5].map((n) => (
                <button
                  key={n}
                  type="button"
                  role="radio"
                  aria-checked={rating === n}
                  aria-label={`${n} star${n > 1 ? 's' : ''}`}
                  onClick={() => setRating(n)}
                  className={cn('text-2xl', n <= rating ? 'text-amber-500' : 'text-slate-300')}
                >
                  ★
                </button>
              ))}
            </div>
            <Input aria-label="Comment" name="comment" placeholder="Anything to add? (optional)" />
            <div className="flex gap-2">
              <Button type="submit" disabled={!rating} loading={close.isPending}>
                Close ticket
              </Button>
              <Button type="button" variant="secondary" onClick={() => reopen.mutate()}>
                Not solved — reopen
              </Button>
            </div>
          </form>
        )}
        {t.status !== 'closed' && (
          <form
            className="space-y-2"
            onSubmit={(e) => {
              e.preventDefault();
              const fd = new FormData(e.currentTarget);
              fd.set('body', body);
              if (!(fd.get('attachment') as File)?.size) fd.delete('attachment');
              reply.mutate(fd);
            }}
          >
            <Field label="Reply">
              {(p) => (
                <Textarea {...p} value={body} onChange={(e) => setBody(e.target.value)} required />
              )}
            </Field>
            <div className="flex items-center justify-between gap-2">
              <Input
                aria-label="Attachment"
                name="attachment"
                type="file"
                accept=".pdf,image/*"
                className="h-8 w-56 py-1"
              />
              <Button type="submit" loading={reply.isPending}>
                Send
              </Button>
            </div>
          </form>
        )}
      </Card>
    </>
  );
}
