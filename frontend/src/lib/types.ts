/**
 * Frontend view of API payloads. Base shapes come from the generated OpenAPI types
 * (`npm run api:schema && npm run api:types`); nested `{public_id, name}` references are typed
 * here because the schema exposes them as free-form objects.
 */
import type { components } from './api-types';

type S = components['schemas'];

export type Ref = { public_id: string; name: string };

export type Me = {
  user: {
    public_id: string;
    email: string;
    full_name: string;
    is_platform_admin: boolean;
    mfa_enabled: boolean;
  };
  tenant: { public_id: string; name: string } | null;
  employee: {
    public_id: string;
    employee_code: string;
    full_name: string;
    designation: string;
    company_id: string;
  } | null;
  companies: Ref[];
  company: Ref | null;
  permissions: Record<string, string[]>;
};

type WithRefs<T, K extends string> = Omit<T, K> & { [P in K]: Ref | null };

export type EmployeeListItem = WithRefs<
  S['EmployeeList'],
  'branch' | 'department' | 'designation' | 'reporting_manager'
>;

export type EmployeeDetail = WithRefs<
  S['EmployeeDetail'],
  'branch' | 'department' | 'designation' | 'reporting_manager' | 'grade' | 'cost_centre'
>;

export type JobHistoryRow = WithRefs<
  S['JobHistory'],
  'branch' | 'department' | 'designation' | 'reporting_manager' | 'grade' | 'cost_centre'
>;

export type Branch = S['Branch'];
export type Department = S['Department'];
export type Designation = S['Designation'];
export type Grade = S['Grade'];
export type CostCentre = S['CostCentre'];
export type State = S['State'];
export type Company = S['Company'];
export type BankAccount = S['BankAccount'];
export type EmployeeDocument = S['Document'];
export type Address = S['Address'];
export type EmergencyContact = S['EmergencyContact'];
export type FamilyMember = S['FamilyMember'];
export type Education = S['Education'];
export type Experience = S['Experience'];
export type Notification = S['Notification'];
export type ImportJob = S['ImportJob'];
export type AuditEntry = S['AuditLog'];
export type Session = S['Session'];
export type Role = S['Role'];
export type RoleAssignment = S['RoleAssignment'];

export type ApprovalRequest = Omit<S['ApprovalRequest'], 'object_summary' | 'steps'> & {
  steps: { sequence: number; approver_type: string; approver_ids: number[] }[];
  object_summary: {
    employee?: string;
    employee_code?: string;
    reason?: string;
    changes?: Record<string, { from: unknown; to: unknown }>;
  };
};

export type ProfileChange = S['ProfileChange'] & {
  changes: Record<string, string>;
  previous: Record<string, string>;
};

export type OrgNode = {
  id: string;
  manager_id: string | null;
  name: string;
  employee_code: string;
  designation: string;
  department: string;
  branch: string;
  direct_reports: number;
};

export type MyProfile = {
  employee: EmployeeDetail;
  addresses: Address[];
  emergency_contacts: EmergencyContact[];
  family: FamilyMember[];
  education: Education[];
  experience: Experience[];
  bank_accounts: BankAccount[];
  documents: EmployeeDocument[];
  job_history: JobHistoryRow[];
  ctc: null;
  editable_fields: string[];
};

export type UserAccess = {
  public_id: string;
  email: string;
  full_name: string;
  is_active: boolean;
  last_login: string | null;
  roles: { public_id: string; role: string; role_name: string; scope: string }[];
};
