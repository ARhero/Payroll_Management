import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Plus, Trash2 } from 'lucide-react';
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
  Select,
  Spinner,
  Textarea,
} from '@/components/ui';
import { api, type Paginated } from '@/lib/api';
import { formatDate } from '@/lib/format';

import { todayIso } from '../time/shared';

type Announcement = {
  public_id: string;
  title: string;
  body: string;
  branch: { public_id: string; name: string } | null;
  published_on: string;
  expires_on: string | null;
  is_pinned: boolean;
};

export function AnnouncementsPage() {
  const { can } = useAuth();
  const queryClient = useQueryClient();
  const [open, setOpen] = useState(false);
  const { data, isLoading } = useQuery({
    queryKey: ['announcements'],
    queryFn: () => api<Paginated<Announcement>>('/announcements/'),
  });
  const branches = useQuery({
    queryKey: ['branches', 'all'],
    queryFn: () =>
      api<{ public_id: string; name: string }[]>('/branches/', { query: { all: true } }),
  });
  const refresh = () => {
    void queryClient.invalidateQueries({ queryKey: ['announcements'] });
    void queryClient.invalidateQueries({ queryKey: ['dashboard', 'me'] });
  };
  const create = useMutation({
    mutationFn: (body: Record<string, unknown>) => api('/announcements/', { method: 'POST', body }),
    onSuccess: () => {
      refresh();
      setOpen(false);
    },
  });
  const remove = useMutation({
    mutationFn: (id: string) => api(`/announcements/${id}/`, { method: 'DELETE' }),
    onSuccess: refresh,
  });
  const today = todayIso();
  return (
    <>
      <PageHeader
        title="Announcements"
        description="Short notices shown on employees' Home, for everyone or one branch."
        actions={
          can('policy.create', 'company') && (
            <Button onClick={() => setOpen(true)}>
              <Plus className="size-4" aria-hidden /> New announcement
            </Button>
          )
        }
      />
      <Card>
        {isLoading ? (
          <Spinner />
        ) : !data?.results.length ? (
          <EmptyState title="No announcements yet" />
        ) : (
          <ul className="divide-y divide-slate-100 text-sm">
            {data.results.map((a) => {
              const live = a.published_on <= today && (!a.expires_on || a.expires_on >= today);
              return (
                <li key={a.public_id} className="flex items-start justify-between gap-3 px-4 py-3">
                  <div>
                    <p className="font-medium">
                      {a.title} {a.is_pinned && <Badge tone="amber">pinned</Badge>}{' '}
                      <Badge tone={live ? 'green' : 'gray'}>
                        {live ? 'showing' : a.published_on > today ? 'scheduled' : 'expired'}
                      </Badge>
                    </p>
                    <p className="whitespace-pre-line text-slate-700">{a.body}</p>
                    <p className="text-xs text-slate-500">
                      {a.branch ? a.branch.name : 'All branches'} · from{' '}
                      {formatDate(a.published_on)}
                      {a.expires_on && ` to ${formatDate(a.expires_on)}`}
                    </p>
                  </div>
                  {can('policy.delete', 'company') && (
                    <Button
                      size="sm"
                      variant="ghost"
                      aria-label={`Delete ${a.title}`}
                      onClick={() => {
                        if (window.confirm(`Delete "${a.title}"?`)) remove.mutate(a.public_id);
                      }}
                    >
                      <Trash2 className="size-4" aria-hidden />
                    </Button>
                  )}
                </li>
              );
            })}
          </ul>
        )}
      </Card>
      <Dialog open={open} onClose={() => setOpen(false)} title="New announcement">
        <form
          className="space-y-3"
          onSubmit={(e) => {
            e.preventDefault();
            const f = new FormData(e.currentTarget);
            create.mutate({
              title: f.get('title'),
              body: f.get('body'),
              branch: f.get('branch') || null,
              published_on: f.get('published_on') || undefined,
              expires_on: f.get('expires_on') || null,
              is_pinned: f.get('is_pinned') === 'on',
            });
          }}
        >
          <ErrorMessage error={create.error} />
          <Field label="Title">
            {(p) => <Input {...p} name="title" required maxLength={160} />}
          </Field>
          <Field label="Message">
            {(p) => <Textarea {...p} name="body" required rows={4} maxLength={4000} />}
          </Field>
          <div className="grid gap-3 sm:grid-cols-3">
            <Field label="Branch">
              {(p) => (
                <Select {...p} name="branch">
                  <option value="">All branches</option>
                  {branches.data?.map((b) => (
                    <option key={b.public_id} value={b.public_id}>
                      {b.name}
                    </option>
                  ))}
                </Select>
              )}
            </Field>
            <Field label="Show from">
              {(p) => <Input {...p} name="published_on" type="date" defaultValue={today} />}
            </Field>
            <Field label="Until (optional)">
              {(p) => <Input {...p} name="expires_on" type="date" />}
            </Field>
          </div>
          <label className="flex items-center gap-2 text-sm">
            <input type="checkbox" name="is_pinned" className="size-4" /> Pin to the top
          </label>
          <div className="flex justify-end gap-2">
            <Button type="button" variant="secondary" onClick={() => setOpen(false)}>
              Cancel
            </Button>
            <Button type="submit" loading={create.isPending}>
              Publish
            </Button>
          </div>
        </form>
      </Dialog>
    </>
  );
}
