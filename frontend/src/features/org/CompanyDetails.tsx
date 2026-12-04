import { zodResolver } from '@hookform/resolvers/zod';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useEffect, useState } from 'react';
import { useForm } from 'react-hook-form';
import { z } from 'zod';

import { useAuth } from '@/app/auth';
import {
  Button,
  Card,
  CardHeader,
  ErrorMessage,
  Field,
  Input,
  Select,
  Spinner,
} from '@/components/ui';
import { api, ApiError } from '@/lib/api';

import { useStates } from '../employees/hooks';

export type CompanyRecord = {
  public_id: string;
  legal_name: string;
  short_name: string;
  pan_masked: string | null;
  tan: string;
  cin: string;
  gstin: string;
  pf_establishment_code: string;
  esi_employer_code: string;
  registered_address: Record<string, string>;
  state: string | null;
  employee_code_prefix: string;
};

const optional = (re: RegExp, message: string) =>
  z
    .string()
    .trim()
    .transform((v) => v.toUpperCase())
    .refine((v) => v === '' || re.test(v), message);

const schema = z.object({
  legal_name: z.string().trim().min(2, 'Enter the legal name').max(200),
  short_name: z.string().trim().max(60),
  pan: optional(/^[A-Z]{5}[0-9]{4}[A-Z]$/, 'PAN looks like AAAAA9999A'),
  tan: optional(/^[A-Z]{4}[0-9]{5}[A-Z]$/, 'TAN looks like AAAA99999A'),
  cin: z.string().trim().max(21),
  gstin: optional(/^[0-9]{2}[A-Z0-9]{13}$/, 'GSTIN has 15 characters'),
  pf_establishment_code: z.string().trim().max(30),
  esi_employer_code: z.string().trim().max(30),
  state: z.string(),
  line1: z.string().trim().max(200),
  line2: z.string().trim().max(200),
  city: z.string().trim().max(80),
  pincode: optional(/^[1-9][0-9]{5}$/, 'PIN code has 6 digits'),
  employee_code_prefix: z
    .string()
    .trim()
    .min(1, 'Enter a prefix')
    .max(10)
    .regex(/^[A-Za-z0-9-]+$/, 'Letters, digits and hyphens only'),
});
type Values = z.infer<typeof schema>;
type FormInput = z.input<typeof schema>;

export function useCurrentCompany() {
  const { me } = useAuth();
  const id = me?.company?.public_id;
  return useQuery({
    queryKey: ['company', id],
    queryFn: () => api<CompanyRecord>(`/companies/${id}/`),
    enabled: Boolean(id),
  });
}

export function CompanyDetails() {
  const { reload } = useAuth();
  const queryClient = useQueryClient();
  const company = useCurrentCompany();
  const states = useStates();
  const [saved, setSaved] = useState(false);
  const form = useForm<FormInput, unknown, Values>({ resolver: zodResolver(schema) });

  useEffect(() => {
    const c = company.data;
    if (!c) return;
    const a = c.registered_address ?? {};
    form.reset({
      legal_name: c.legal_name,
      short_name: c.short_name,
      pan: '',
      tan: c.tan,
      cin: c.cin,
      gstin: c.gstin,
      pf_establishment_code: c.pf_establishment_code,
      esi_employer_code: c.esi_employer_code,
      state: c.state ?? '',
      line1: a.line1 ?? '',
      line2: a.line2 ?? '',
      city: a.city ?? '',
      pincode: a.pincode ?? '',
      employee_code_prefix: c.employee_code_prefix,
    });
  }, [company.data, form]);

  const save = useMutation({
    mutationFn: ({ pan, line1, line2, city, pincode, state, ...rest }: Values) =>
      api<CompanyRecord>(`/companies/${company.data!.public_id}/`, {
        method: 'PATCH',
        body: {
          ...rest,
          ...(pan ? { pan } : {}), // blank keeps the PAN already on file
          state: state || null,
          registered_address: { line1, line2, city, pincode },
        },
      }),
    onSuccess: async () => {
      setSaved(true);
      await queryClient.invalidateQueries({ queryKey: ['company'] });
      await queryClient.invalidateQueries({ queryKey: ['setup-checklist'] });
      await reload(); // the company name in the header
    },
    onError: (e) => {
      if (!(e instanceof ApiError)) return;
      for (const name of Object.keys(schema.shape) as (keyof Values)[]) {
        const message = e.field(name);
        if (message) form.setError(name, { message });
      }
    },
  });

  if (company.isLoading) return <Spinner />;
  if (company.error) return <ErrorMessage error={company.error} />;
  const { errors, isSubmitting } = form.formState;
  const text = (name: keyof Values, label: string, hint?: string) => (
    <Field label={label} hint={hint} error={errors[name]?.message}>
      {(p) => <Input {...p} {...form.register(name)} />}
    </Field>
  );

  return (
    <Card>
      <CardHeader
        title="Company details"
        description="Printed on payslips, letters, challans and returns."
      />
      <form
        className="space-y-6 p-4"
        noValidate
        onSubmit={form.handleSubmit((v) => {
          setSaved(false);
          save.mutate(v);
        })}
      >
        {save.error &&
          !(save.error instanceof ApiError && Object.keys(save.error.fields).length) && (
            <ErrorMessage error={save.error} />
          )}
        <fieldset className="grid gap-4 sm:grid-cols-2">
          <legend className="mb-2 text-sm font-semibold text-slate-700">Identity</legend>
          {text('legal_name', 'Legal name')}
          {text('short_name', 'Short name', 'Shown in the app header')}
          {text(
            'pan',
            'PAN',
            company.data?.pan_masked
              ? `On file: ${company.data.pan_masked}. Leave blank to keep it.`
              : undefined,
          )}
          {text('tan', 'TAN', 'Needed for TDS returns and Form 16')}
          {text('cin', 'CIN')}
          {text('gstin', 'GSTIN')}
        </fieldset>
        <fieldset className="grid gap-4 sm:grid-cols-2">
          <legend className="mb-2 text-sm font-semibold text-slate-700">Registered address</legend>
          {text('line1', 'Address line 1')}
          {text('line2', 'Address line 2')}
          {text('city', 'City')}
          <Field label="State" error={errors.state?.message}>
            {(p) => (
              <Select {...p} {...form.register('state')}>
                <option value="">Choose a state</option>
                {states.data?.map((s) => (
                  <option key={s.code} value={s.code}>
                    {s.name}
                  </option>
                ))}
              </Select>
            )}
          </Field>
          {text('pincode', 'PIN code')}
        </fieldset>
        <fieldset className="grid gap-4 sm:grid-cols-2">
          <legend className="mb-2 text-sm font-semibold text-slate-700">Registrations</legend>
          {text('pf_establishment_code', 'PF establishment code')}
          {text('esi_employer_code', 'ESI employer code')}
          <p className="text-sm text-slate-600 sm:col-span-2">
            Professional tax and ESI sub-codes are set per branch, on the Branches tab.
          </p>
        </fieldset>
        <fieldset className="grid gap-4 sm:grid-cols-2">
          <legend className="mb-2 text-sm font-semibold text-slate-700">Employees</legend>
          {text('employee_code_prefix', 'Employee code prefix', 'New employees get PREFIX0001…')}
        </fieldset>
        <div className="flex items-center gap-3">
          <Button type="submit" loading={isSubmitting || save.isPending}>
            Save company details
          </Button>
          {saved && (
            <p role="status" className="text-sm text-green-700">
              Saved.
            </p>
          )}
        </div>
      </form>
    </Card>
  );
}
