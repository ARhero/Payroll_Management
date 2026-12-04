import { zodResolver } from '@hookform/resolvers/zod';
import { useQuery } from '@tanstack/react-query';
import { useState } from 'react';
import { useForm } from 'react-hook-form';
import { Link, Navigate, useLocation } from 'react-router-dom';
import { z } from 'zod';

import { useAuth } from '@/app/auth';
import { Button, Field, Input } from '@/components/ui';
import { api, ApiError } from '@/lib/api';

const schema = z.object({
  email: z.string().email('Enter a valid email'),
  password: z.string().min(1, 'Enter your password'),
  otp: z.string().optional(),
});
type Values = z.infer<typeof schema>;

export function AuthShell({ title, children }: { title: string; children: React.ReactNode }) {
  return (
    <main className="flex min-h-screen items-center justify-center bg-slate-50 px-4 py-12">
      <div className="w-full max-w-sm">
        <p className="mb-6 text-center text-2xl font-semibold text-indigo-700">Payrolls</p>
        <div className="rounded-lg border border-slate-200 bg-white p-6 shadow-sm">
          <h1 className="mb-4 text-lg font-semibold">{title}</h1>
          {children}
        </div>
      </div>
    </main>
  );
}

export function LoginPage() {
  const { status, login } = useAuth();
  const location = useLocation();
  const signup = useSignupEnabled();
  const [needOtp, setNeedOtp] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const form = useForm<Values>({
    resolver: zodResolver(schema),
    defaultValues: { email: '', password: '' },
  });

  if (status === 'authenticated') {
    const from = safeRedirect((location.state as { from?: string } | null)?.from);
    return <Navigate to={from} replace />;
  }

  const onSubmit = form.handleSubmit(async (values) => {
    setError(null);
    try {
      await login(values.email, values.password, values.otp);
    } catch (e) {
      if (e instanceof ApiError && e.code === 'otp_required') {
        setNeedOtp(true);
        return;
      }
      setError(e instanceof Error ? e.message : 'Sign-in failed');
    }
  });

  const { errors, isSubmitting } = form.formState;
  return (
    <AuthShell title="Sign in">
      <form onSubmit={onSubmit} className="space-y-4" noValidate>
        {error && (
          <p role="alert" className="rounded-md bg-red-50 p-3 text-sm text-red-800">
            {error}
          </p>
        )}
        <Field label="Email" error={errors.email?.message}>
          {(p) => <Input type="email" autoComplete="username" {...p} {...form.register('email')} />}
        </Field>
        <Field label="Password" error={errors.password?.message}>
          {(p) => (
            <Input
              type="password"
              autoComplete="current-password"
              {...p}
              {...form.register('password')}
            />
          )}
        </Field>
        {needOtp && (
          <Field label="Authenticator code" hint="6-digit code from your authenticator app">
            {(p) => (
              <Input
                inputMode="numeric"
                autoComplete="one-time-code"
                {...p}
                {...form.register('otp')}
              />
            )}
          </Field>
        )}
        <Button type="submit" className="w-full" loading={isSubmitting}>
          Sign in
        </Button>
        <p className="text-center text-sm">
          <Link to="/forgot-password" className="text-indigo-700 hover:underline">
            Forgot password?
          </Link>
        </p>
      </form>
      {signup.data?.enabled && (
        <p className="mt-4 border-t border-slate-200 pt-4 text-center text-sm text-slate-600">
          New to Payrolls?{' '}
          <Link to="/signup" className="text-indigo-700 hover:underline">
            Create your organisation
          </Link>
        </p>
      )}
    </AuthShell>
  );
}

export function ForgotPasswordPage() {
  const [sent, setSent] = useState(false);
  const [email, setEmail] = useState('');
  const [busy, setBusy] = useState(false);
  return (
    <AuthShell title="Reset your password">
      {sent ? (
        <p className="text-sm text-slate-700">
          If an account exists for <strong>{email}</strong>, we have emailed a link to set a new
          password.
        </p>
      ) : (
        <form
          className="space-y-4"
          onSubmit={async (e) => {
            e.preventDefault();
            setBusy(true);
            await api('/auth/password/reset/', { method: 'POST', body: { email } }).catch(
              () => undefined,
            );
            setBusy(false);
            setSent(true);
          }}
        >
          <Field label="Email">
            {(p) => (
              <Input
                type="email"
                required
                value={email}
                onChange={(e) => setEmail(e.target.value)}
                {...p}
              />
            )}
          </Field>
          <Button type="submit" className="w-full" loading={busy}>
            Send reset link
          </Button>
        </form>
      )}
      <p className="mt-4 text-center text-sm">
        <Link to="/login" className="text-indigo-700 hover:underline">
          Back to sign in
        </Link>
      </p>
    </AuthShell>
  );
}

const resetSchema = z
  .object({
    password: z.string().min(10, 'At least 10 characters'),
    confirm: z.string(),
  })
  .refine((v) => v.password === v.confirm, {
    path: ['confirm'],
    message: 'Passwords do not match',
  });

export function ResetPasswordPage() {
  const params = new URLSearchParams(useLocation().search);
  const [done, setDone] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const form = useForm<z.infer<typeof resetSchema>>({ resolver: zodResolver(resetSchema) });
  const onSubmit = form.handleSubmit(async (v) => {
    setError(null);
    try {
      await api('/auth/password/reset/confirm/', {
        method: 'POST',
        body: { uid: params.get('uid'), token: params.get('token'), new_password: v.password },
      });
      setDone(true);
    } catch (e) {
      if (e instanceof ApiError) setError(e.field('new_password') ?? e.message);
      else setError('Could not set the password.');
    }
  });
  return (
    <AuthShell title="Set a new password">
      {done ? (
        <p className="text-sm">
          Password updated.{' '}
          <Link to="/login" className="text-indigo-700 hover:underline">
            Sign in
          </Link>
        </p>
      ) : (
        <form onSubmit={onSubmit} className="space-y-4" noValidate>
          {error && (
            <p role="alert" className="rounded-md bg-red-50 p-3 text-sm text-red-800">
              {error}
            </p>
          )}
          <Field label="New password" error={form.formState.errors.password?.message}>
            {(p) => (
              <Input
                type="password"
                autoComplete="new-password"
                {...p}
                {...form.register('password')}
              />
            )}
          </Field>
          <Field label="Confirm password" error={form.formState.errors.confirm?.message}>
            {(p) => (
              <Input
                type="password"
                autoComplete="new-password"
                {...p}
                {...form.register('confirm')}
              />
            )}
          </Field>
          <Button type="submit" className="w-full" loading={form.formState.isSubmitting}>
            Save password
          </Button>
        </form>
      )}
    </AuthShell>
  );
}

/** Only same-site paths after sign-in: never `//host`, `/\host` or absolute URLs (open redirect). */
export function safeRedirect(target: string | undefined | null): string {
  if (!target || !target.startsWith('/') || target.startsWith('//') || target.includes('\\'))
    return '/';
  return target;
}

/** Whether this installation lets anyone create an organisation (SIGNUP_ENABLED). */
export function useSignupEnabled() {
  return useQuery({
    queryKey: ['signup-status'],
    queryFn: () => api<{ enabled: boolean }>('/auth/signup/'),
    staleTime: Infinity,
    retry: false,
  });
}
