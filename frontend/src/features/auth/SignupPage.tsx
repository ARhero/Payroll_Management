import { zodResolver } from '@hookform/resolvers/zod';

import { useEffect, useRef, useState } from 'react';
import { useForm } from 'react-hook-form';
import { Link, Navigate, useLocation, useNavigate } from 'react-router-dom';
import { z } from 'zod';

import { useAuth } from '@/app/auth';
import { Button, Field, Input, Spinner } from '@/components/ui';
import { api, ApiError } from '@/lib/api';

import { AuthShell, useSignupEnabled } from './LoginPage';

const schema = z
  .object({
    company_name: z.string().trim().min(2, 'Enter your company’s legal name').max(200),
    full_name: z.string().trim().min(2, 'Enter your name').max(150),
    email: z.string().email('Enter a valid email'),
    password: z.string().min(10, 'At least 10 characters'),
    confirm: z.string(),
  })
  .refine((v) => v.password === v.confirm, {
    path: ['confirm'],
    message: 'Passwords do not match',
  });
type Values = z.infer<typeof schema>;
const FIELDS = ['company_name', 'full_name', 'email', 'password'] as const;

export function SignupPage() {
  const { status } = useAuth();
  const enabled = useSignupEnabled();
  const [sentTo, setSentTo] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const form = useForm<Values>({
    resolver: zodResolver(schema),
    defaultValues: { company_name: '', full_name: '', email: '', password: '', confirm: '' },
  });

  if (status === 'authenticated') return <Navigate to="/" replace />;
  if (enabled.isLoading) return <Spinner />;
  if (!enabled.data?.enabled) {
    return (
      <AuthShell title="Create your organisation">
        <p className="text-sm text-slate-700">
          Sign-up is turned off on this server. Ask your administrator to create your organisation.
        </p>
        <BackToSignIn />
      </AuthShell>
    );
  }

  const onSubmit = form.handleSubmit(async ({ company_name, full_name, email, password }) => {
    const values = { company_name, full_name, email, password };
    setError(null);
    try {
      await api('/auth/signup/', { method: 'POST', body: values });
      setSentTo(values.email);
    } catch (e) {
      if (e instanceof ApiError) {
        let mapped = false;
        for (const name of FIELDS) {
          const message = e.field(name);
          if (message) {
            form.setError(name, { message });
            mapped = true;
          }
        }
        if (!mapped) setError(e.message);
      } else setError('Could not sign up. Try again.');
    }
  });

  if (sentTo) {
    return (
      <AuthShell title="Check your email">
        <p className="text-sm text-slate-700">
          We sent a link to <strong>{sentTo}</strong>. Open it to confirm your email and create your
          organisation. The link works once and expires in a day.
        </p>
        <p className="mt-3 text-sm text-slate-600">
          No email? Check spam, or{' '}
          <button
            type="button"
            className="text-indigo-700 hover:underline"
            onClick={() => setSentTo(null)}
          >
            try again
          </button>
          .
        </p>
        <BackToSignIn />
      </AuthShell>
    );
  }

  const { errors, isSubmitting } = form.formState;
  return (
    <AuthShell title="Create your organisation">
      <form onSubmit={onSubmit} className="space-y-4" noValidate>
        <p className="text-sm text-slate-600">
          Set up payroll and HR for your company. You will be its administrator and can add more
          companies, people and roles later.
        </p>
        {error && (
          <p role="alert" className="rounded-md bg-red-50 p-3 text-sm text-red-800">
            {error}
          </p>
        )}
        <Field
          label="Company legal name"
          hint="As registered, e.g. on your PAN or incorporation certificate"
          error={errors.company_name?.message}
        >
          {(p) => <Input autoComplete="organization" {...p} {...form.register('company_name')} />}
        </Field>
        <Field label="Your name" error={errors.full_name?.message}>
          {(p) => <Input autoComplete="name" {...p} {...form.register('full_name')} />}
        </Field>
        <Field label="Work email" error={errors.email?.message}>
          {(p) => <Input type="email" autoComplete="email" {...p} {...form.register('email')} />}
        </Field>
        <Field label="Password" error={errors.password?.message}>
          {(p) => (
            <Input
              type="password"
              autoComplete="new-password"
              {...p}
              {...form.register('password')}
            />
          )}
        </Field>
        <Field label="Confirm password" error={errors.confirm?.message}>
          {(p) => (
            <Input
              type="password"
              autoComplete="new-password"
              {...p}
              {...form.register('confirm')}
            />
          )}
        </Field>
        <Button type="submit" className="w-full" loading={isSubmitting}>
          Create organisation
        </Button>
      </form>
      <p className="mt-4 text-center text-sm text-slate-600">
        Already have an account?{' '}
        <Link to="/login" className="text-indigo-700 hover:underline">
          Sign in
        </Link>
      </p>
    </AuthShell>
  );
}

export function SignupVerifyPage() {
  const token = new URLSearchParams(useLocation().search).get('token') ?? '';
  const { acceptSession } = useAuth();
  const navigate = useNavigate();
  const [error, setError] = useState<string | null>(null);
  const started = useRef(false); // the link works once: never post it twice (StrictMode)

  useEffect(() => {
    if (started.current) return;
    started.current = true;
    (async () => {
      try {
        const { access } = await api<{ access: string }>('/auth/signup/verify/', {
          method: 'POST',
          body: { token },
        });
        await acceptSession(access);
        navigate('/?welcome=1', { replace: true });
      } catch (e) {
        setError(e instanceof Error ? e.message : 'Could not create your organisation.');
      }
    })();
  }, [token, acceptSession, navigate]);

  return (
    <AuthShell title="Creating your organisation">
      {error ? (
        <>
          <p role="alert" className="rounded-md bg-red-50 p-3 text-sm text-red-800">
            {error}
          </p>
          <p className="mt-4 text-center text-sm">
            <Link to="/signup" className="text-indigo-700 hover:underline">
              Sign up again
            </Link>
            {' · '}
            <Link to="/login" className="text-indigo-700 hover:underline">
              Sign in
            </Link>
          </p>
        </>
      ) : (
        <Spinner label="Setting things up" />
      )}
    </AuthShell>
  );
}

function BackToSignIn() {
  return (
    <p className="mt-4 text-center text-sm">
      <Link to="/login" className="text-indigo-700 hover:underline">
        Back to sign in
      </Link>
    </p>
  );
}
