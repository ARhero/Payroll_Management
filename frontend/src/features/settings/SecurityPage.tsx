import { zodResolver } from '@hookform/resolvers/zod';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { QRCodeSVG } from 'qrcode.react';
import { useState } from 'react';
import { useForm } from 'react-hook-form';
import { z } from 'zod';

import { useAuth } from '@/app/auth';
import {
  Badge,
  Button,
  Card,
  CardHeader,
  ErrorMessage,
  Field,
  Input,
  PageHeader,
  Spinner,
} from '@/components/ui';
import { api, ApiError } from '@/lib/api';
import { formatDate } from '@/lib/format';
import type { Session } from '@/lib/types';

const pwSchema = z
  .object({
    current_password: z.string().min(1, 'Required'),
    new_password: z.string().min(10, 'At least 10 characters'),
    confirm: z.string(),
  })
  .refine((v) => v.new_password === v.confirm, {
    path: ['confirm'],
    message: 'Passwords do not match',
  });

function PasswordCard() {
  const [done, setDone] = useState(false);
  const form = useForm<z.infer<typeof pwSchema>>({ resolver: zodResolver(pwSchema) });
  const change = useMutation({
    mutationFn: (v: z.infer<typeof pwSchema>) =>
      api('/auth/password/change/', {
        method: 'POST',
        body: { current_password: v.current_password, new_password: v.new_password },
      }),
    onSuccess: () => {
      setDone(true);
      form.reset();
    },
    onError: (e) => {
      if (e instanceof ApiError) {
        if (e.field('current_password'))
          form.setError('current_password', { message: e.field('current_password') });
        const general =
          e.field('non_field_errors') ??
          (Array.isArray(e.fields) ? String(e.fields[0]) : undefined);
        if (general) form.setError('new_password', { message: general });
      }
    },
  });
  const { errors } = form.formState;
  return (
    <Card>
      <CardHeader title="Password" />
      <form
        onSubmit={form.handleSubmit((v) => change.mutate(v))}
        className="grid gap-3 p-4 sm:max-w-md"
        noValidate
      >
        {done && (
          <p className="rounded-md bg-emerald-50 p-2 text-sm text-emerald-800">
            Password changed. Other devices were signed out.
          </p>
        )}
        <Field label="Current password" error={errors.current_password?.message}>
          {(p) => (
            <Input
              {...p}
              type="password"
              autoComplete="current-password"
              {...form.register('current_password')}
            />
          )}
        </Field>
        <Field label="New password" error={errors.new_password?.message}>
          {(p) => (
            <Input
              {...p}
              type="password"
              autoComplete="new-password"
              {...form.register('new_password')}
            />
          )}
        </Field>
        <Field label="Confirm new password" error={errors.confirm?.message}>
          {(p) => (
            <Input
              {...p}
              type="password"
              autoComplete="new-password"
              {...form.register('confirm')}
            />
          )}
        </Field>
        <div>
          <Button type="submit" loading={change.isPending}>
            Change password
          </Button>
        </div>
      </form>
    </Card>
  );
}

function TwoFactorCard() {
  const { me, reload } = useAuth();
  const [setup, setSetup] = useState<{ otpauth_url: string; secret: string } | null>(null);
  const [code, setCode] = useState('');
  const [password, setPassword] = useState('');
  const start = useMutation({
    mutationFn: () =>
      api<{ otpauth_url: string; secret: string }>('/auth/totp/setup/', { method: 'POST' }),
    onSuccess: setSetup,
  });
  const confirm = useMutation({
    mutationFn: () => api('/auth/totp/confirm/', { method: 'POST', body: { code } }),
    onSuccess: async () => {
      setSetup(null);
      setCode('');
      await reload();
    },
  });
  const disable = useMutation({
    mutationFn: () => api('/auth/totp/disable/', { method: 'POST', body: { code, password } }),
    onSuccess: async () => {
      setCode('');
      setPassword('');
      await reload();
    },
  });
  const enabled = me?.user.mfa_enabled;
  return (
    <Card>
      <CardHeader
        title="Two-factor authentication"
        actions={enabled ? <Badge tone="green">on</Badge> : <Badge>off</Badge>}
      />
      <div className="space-y-3 p-4 sm:max-w-md">
        {!enabled && !setup && (
          <>
            <p className="text-sm text-slate-600">
              Use an authenticator app (Google Authenticator, Microsoft Authenticator, 1Password…)
              for a second sign-in step.
            </p>
            <Button onClick={() => start.mutate()} loading={start.isPending}>
              Set up two-factor
            </Button>
          </>
        )}
        {setup && (
          <>
            <p className="text-sm">
              Scan this code with your authenticator app, then enter the 6-digit code it shows.
            </p>
            <div className="inline-block rounded-md border border-slate-200 bg-white p-3">
              <QRCodeSVG value={setup.otpauth_url} size={176} />
            </div>
            <p className="break-all text-xs text-slate-500">
              Can’t scan? Enter this key: <span className="font-mono">{setup.secret}</span>
            </p>
            <Field label="Code">
              {(p) => (
                <Input
                  {...p}
                  inputMode="numeric"
                  value={code}
                  onChange={(e) => setCode(e.target.value)}
                />
              )}
            </Field>
            <ErrorMessage error={confirm.error} />
            <Button onClick={() => confirm.mutate()} loading={confirm.isPending}>
              Turn on
            </Button>
          </>
        )}
        {enabled && (
          <>
            <p className="text-sm text-slate-600">
              To turn two-factor off, confirm your password and a current code.
            </p>
            <Field label="Password">
              {(p) => (
                <Input
                  {...p}
                  type="password"
                  value={password}
                  onChange={(e) => setPassword(e.target.value)}
                />
              )}
            </Field>
            <Field label="Code">
              {(p) => (
                <Input
                  {...p}
                  inputMode="numeric"
                  value={code}
                  onChange={(e) => setCode(e.target.value)}
                />
              )}
            </Field>
            <ErrorMessage error={disable.error} />
            <Button variant="danger" onClick={() => disable.mutate()} loading={disable.isPending}>
              Turn off
            </Button>
          </>
        )}
      </div>
    </Card>
  );
}

function SessionsCard() {
  const queryClient = useQueryClient();
  const { data, isLoading } = useQuery({
    queryKey: ['sessions'],
    queryFn: () => api<Session[]>('/auth/sessions/'),
  });
  const revoke = useMutation({
    mutationFn: (id: string) => api(`/auth/sessions/${id}/`, { method: 'DELETE' }),
    onSuccess: () => void queryClient.invalidateQueries({ queryKey: ['sessions'] }),
  });
  return (
    <Card>
      <CardHeader title="Signed-in devices" />
      {isLoading ? (
        <Spinner />
      ) : (
        <ul className="divide-y divide-slate-100">
          {data?.map((s) => (
            <li
              key={s.public_id}
              className="flex flex-wrap items-center justify-between gap-2 px-4 py-3 text-sm"
            >
              <div className="min-w-0">
                <p className="truncate font-medium">{s.user_agent || 'Unknown device'}</p>
                <p className="text-slate-500">
                  {s.ip ?? 'unknown IP'} · signed in {formatDate(s.created_at)} · last active{' '}
                  {formatDate(s.last_seen_at)}
                </p>
              </div>
              {s.current ? (
                <Badge tone="blue">this device</Badge>
              ) : (
                <Button size="sm" variant="secondary" onClick={() => revoke.mutate(s.public_id)}>
                  Sign out
                </Button>
              )}
            </li>
          ))}
        </ul>
      )}
    </Card>
  );
}

export function SecurityPage() {
  return (
    <>
      <PageHeader title="Security" description="Password, two-factor and signed-in devices." />
      <div className="space-y-6">
        <PasswordCard />
        <TwoFactorCard />
        <SessionsCard />
      </div>
    </>
  );
}
