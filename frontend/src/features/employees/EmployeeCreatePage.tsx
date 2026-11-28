import { zodResolver } from '@hookform/resolvers/zod';
import { useMutation, useQueryClient } from '@tanstack/react-query';
import { Controller, useForm, type FieldPath } from 'react-hook-form';
import { useNavigate } from 'react-router-dom';
import { z } from 'zod';

import {
  Button,
  Card,
  CardHeader,
  ErrorMessage,
  Field,
  Input,
  PageHeader,
  Select,
} from '@/components/ui';
import { api, ApiError } from '@/lib/api';
import type { EmployeeDetail, Ref } from '@/lib/types';

import { EmployeePicker } from './EmployeePicker';
import { useMasters } from './hooks';

const optional = z.string().optional().or(z.literal(''));

export const employeeSchema = z.object({
  employee_code: optional,
  first_name: z.string().min(1, 'Required'),
  middle_name: optional,
  last_name: optional,
  gender: z.enum(['male', 'female', 'other'], { message: 'Required' }),
  date_of_birth: optional,
  date_of_joining: z.string().min(1, 'Required'),
  work_email: z.string().email('Enter a valid email').optional().or(z.literal('')),
  mobile: z
    .string()
    .regex(/^(\d{10})?$/, '10 digits')
    .optional(),
  employment_type: z.string(),
  status: z.string(),
  branch: z.string().min(1, 'Required'),
  department: z.string().min(1, 'Required'),
  designation: z.string().min(1, 'Required'),
  grade: optional,
  cost_centre: optional,
  reporting_manager: z.custom<Ref | null>().optional(),
  pan: z
    .string()
    .regex(/^([A-Za-z]{5}\d{4}[A-Za-z])?$/, 'Format ABCDE1234F')
    .optional(),
  uan: z
    .string()
    .regex(/^(\d{12})?$/, '12 digits')
    .optional(),
  aadhaar_last4: z
    .string()
    .regex(/^(\d{4})?$/, 'Last 4 digits')
    .optional(),
  tax_regime: z.enum(['new', 'old']),
  create_login: z.boolean(),
});
export type EmployeeValues = z.infer<typeof employeeSchema>;

export function EmployeeCreatePage() {
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const masters = useMasters();
  const form = useForm<EmployeeValues>({
    resolver: zodResolver(employeeSchema),
    defaultValues: {
      gender: undefined,
      employment_type: 'permanent',
      status: 'probation',
      tax_regime: 'new',
      create_login: true,
      reporting_manager: null,
    },
  });
  const { register, formState, control, watch } = form;
  const errors = formState.errors;

  const mutation = useMutation({
    mutationFn: (v: EmployeeValues) => {
      const body: Record<string, unknown> = {
        ...v,
        reporting_manager: v.reporting_manager?.public_id ?? null,
      };
      delete body.create_login;
      for (const k of Object.keys(body)) if (body[k] === '') delete body[k];
      if (v.create_login && v.work_email) body.login_email = v.work_email;
      return api<EmployeeDetail>('/employees/', { method: 'POST', body });
    },
    onSuccess: (emp) => {
      void queryClient.invalidateQueries({ queryKey: ['employees'] });
      navigate(`/admin/employees/${emp.public_id}`);
    },
    onError: (e) => {
      if (e instanceof ApiError) {
        for (const key of Object.keys(e.fields)) {
          form.setError(key as FieldPath<EmployeeValues>, { message: e.field(key) });
        }
      }
    },
  });

  const text = (
    name: FieldPath<EmployeeValues>,
    label: string,
    props: Record<string, unknown> = {},
  ) => (
    <Field
      label={label}
      error={errors[name as keyof typeof errors]?.message as string | undefined}
      required={Boolean(props.required)}
    >
      {(p) => <Input {...p} {...props} required={undefined} {...register(name)} />}
    </Field>
  );

  return (
    <>
      <PageHeader
        title="Add employee"
        description="Creates the employee, their joining record and (optionally) an ESS login."
      />
      <form
        onSubmit={form.handleSubmit((v) => mutation.mutate(v))}
        className="space-y-6"
        noValidate
      >
        {mutation.error &&
          !(mutation.error instanceof ApiError && Object.keys(mutation.error.fields).length) && (
            <ErrorMessage error={mutation.error} />
          )}
        <Card>
          <CardHeader title="Personal" />
          <div className="grid gap-4 p-4 sm:grid-cols-2 lg:grid-cols-3">
            {text('first_name', 'First name', { required: true, autoComplete: 'off' })}
            {text('middle_name', 'Middle name')}
            {text('last_name', 'Last name')}
            <Field label="Gender" required error={errors.gender?.message}>
              {(p) => (
                <Select {...p} {...register('gender')} defaultValue="">
                  <option value="" disabled>
                    Select…
                  </option>
                  <option value="female">Female</option>
                  <option value="male">Male</option>
                  <option value="other">Other</option>
                </Select>
              )}
            </Field>
            {text('date_of_birth', 'Date of birth', { type: 'date' })}
            {text('mobile', 'Mobile', { inputMode: 'numeric' })}
          </div>
        </Card>
        <Card>
          <CardHeader title="Job" />
          <div className="grid gap-4 p-4 sm:grid-cols-2 lg:grid-cols-3">
            {text('employee_code', 'Employee code', { placeholder: 'Auto if blank' })}
            {text('date_of_joining', 'Date of joining', { type: 'date', required: true })}
            {text('work_email', 'Work email', { type: 'email' })}
            {(
              [
                ['branch', 'Branch', masters.branches.map((b) => [b.public_id, b.name])],
                ['department', 'Department', masters.departments.map((d) => [d.public_id, d.name])],
                [
                  'designation',
                  'Designation',
                  masters.designations.map((d) => [d.public_id, d.name]),
                ],
                [
                  'grade',
                  'Grade',
                  masters.grades.map((g) => [g.public_id, `${g.code} ${g.name ?? ''}`]),
                ],
                [
                  'cost_centre',
                  'Cost centre',
                  masters.costCentres.map((c) => [c.public_id, `${c.code} ${c.name}`]),
                ],
              ] as const
            ).map(([name, label, options]) => (
              <Field
                key={name}
                label={label}
                required={['branch', 'department', 'designation'].includes(name)}
                error={errors[name]?.message}
              >
                {(p) => (
                  <Select {...p} {...register(name)} defaultValue="">
                    <option value="">Select…</option>
                    {options.map(([value, text]) => (
                      <option key={value} value={value}>
                        {text}
                      </option>
                    ))}
                  </Select>
                )}
              </Field>
            ))}
            <Field label="Reporting manager" error={errors.reporting_manager?.message}>
              {(p) => (
                <Controller
                  control={control}
                  name="reporting_manager"
                  render={({ field }) => (
                    <EmployeePicker {...p} value={field.value ?? null} onChange={field.onChange} />
                  )}
                />
              )}
            </Field>
            <Field label="Employment type">
              {(p) => (
                <Select {...p} {...register('employment_type')}>
                  {['permanent', 'contract', 'fixed_term', 'intern', 'consultant'].map((t) => (
                    <option key={t} value={t}>
                      {t.replace('_', ' ')}
                    </option>
                  ))}
                </Select>
              )}
            </Field>
            <Field label="Status">
              {(p) => (
                <Select {...p} {...register('status')}>
                  <option value="probation">Probation</option>
                  <option value="active">Active</option>
                </Select>
              )}
            </Field>
          </div>
        </Card>
        <Card>
          <CardHeader title="Statutory" />
          <div className="grid gap-4 p-4 sm:grid-cols-2 lg:grid-cols-4">
            {text('pan', 'PAN', { autoCapitalize: 'characters' })}
            {text('uan', 'UAN', { inputMode: 'numeric' })}
            {text('aadhaar_last4', 'Aadhaar (last 4)', { inputMode: 'numeric', maxLength: 4 })}
            <Field label="Tax regime">
              {(p) => (
                <Select {...p} {...register('tax_regime')}>
                  <option value="new">New</option>
                  <option value="old">Old</option>
                </Select>
              )}
            </Field>
          </div>
          <p className="px-4 pb-4 text-xs text-slate-500">
            PAN, UAN and bank details are encrypted and shown masked.
          </p>
        </Card>
        <Card className="p-4">
          <label className="flex items-start gap-3 text-sm">
            <input type="checkbox" className="mt-1 size-4" {...register('create_login')} />
            <span>
              Create an ESS login using the work email and send a set-password link.
              {watch('create_login') && !watch('work_email') && (
                <span className="block text-amber-700">Enter a work email to create a login.</span>
              )}
            </span>
          </label>
        </Card>
        <div className="flex justify-end gap-2">
          <Button type="button" variant="secondary" onClick={() => navigate(-1)}>
            Cancel
          </Button>
          <Button type="submit" loading={mutation.isPending}>
            Create employee
          </Button>
        </div>
      </form>
    </>
  );
}
