import type { EmpRef } from '../payroll/types';

export type Proof = {
  public_id: string;
  amount: string;
  status: 'pending' | 'accepted' | 'rejected';
  accepted_amount: string | null;
  remarks: string;
  uploaded_at: string;
  reviewed_at: string | null;
};

export type DeclItem = {
  head: string;
  declared_amount: string;
  verified_amount: string | null;
  details: Record<string, unknown>;
  proofs: Proof[];
};

export type Previous = {
  employer_name: string;
  taxable_salary: string;
  provident_fund: string;
  professional_tax: string;
  tds: string;
};

export type Declaration = {
  public_id: string;
  employee: EmpRef;
  fy: number;
  fy_label: string;
  regime: 'old' | 'new';
  status: 'draft' | 'submitted' | 'verified';
  rent_metro: boolean;
  landlord_name: string;
  landlord_pan: string | null;
  submitted_at: string | null;
  verified_at: string | null;
  items: DeclItem[];
  previous_employment: Previous | null;
};

export type TaxWindow = {
  declarations_open: boolean;
  declaration_deadline: string | null;
  proofs_open: boolean;
  proof_deadline: string | null;
  verified_only_from_month: number;
  fbp_enabled: boolean;
  fbp_window_open: boolean;
};

export type MyDeclaration = Declaration & {
  window: TaxWindow;
  regimes: { code: 'old' | 'new'; label: string }[];
  default_regime: 'old' | 'new';
};

export type Head = {
  code: string;
  name: string;
  section_label: string;
  kind: 'deduction' | 'exemption' | 'auto';
  allowed_regimes: 'old' | 'new' | 'both';
  group: string | null;
  group_limit: string | null;
  max_amount: string | null;
  senior_max_amount: string | null;
  senior_basis: 'none' | 'self' | 'parents';
  requires_proof: boolean;
  system?: boolean;
  help_text: string;
  version: number;
  verified_on: string | null;
};

export type Rules = {
  fy: number;
  label: string;
  regimes: {
    code: 'old' | 'new';
    label: string;
    act_label: string;
    standard_deduction: string;
    cess_rate: string;
    rebate_section_label: string;
    rebate_income_ceiling: string;
    rebate_max: string;
    is_default: boolean;
    version: number;
    verified_on: string | null;
    slabs: { age_band: string; income_from: string; income_to: string | null; rate: string }[];
    surcharges: { income_from: string; income_to: string | null; rate: string }[];
  }[];
  heads: Head[];
  unverified?: Record<string, number>;
};

export type TaxLine = { code: string; label: string; amount: string; section: string };

export type TaxResult = {
  regime: 'old' | 'new';
  gross_salary: string;
  exemptions: string;
  standard_deduction: string;
  deductions: string;
  taxable_income: string;
  tax_on_income: string;
  rebate: string;
  surcharge: string;
  cess: string;
  total_tax: string;
  tds_till_date: string;
  balance_tax: string;
  months_remaining: number;
  monthly_tds: string;
  lines: TaxLine[];
};

export type Projection = {
  fy: number;
  fy_label: string;
  chosen: 'old' | 'new';
  default_regime: 'old' | 'new';
  months_remaining: number;
  results: Record<'old' | 'new', TaxResult>;
  latest_run?: {
    month: string;
    regime: string;
    total_tax: string;
    monthly_tds: string;
    tds_till_date: string;
    lines: TaxLine[];
  } | null;
};

export type FBP = {
  fy: number;
  fy_label: string;
  enabled: boolean;
  window_open: boolean;
  heads: {
    code: string;
    name: string;
    annual_limit: string;
    allocated: string;
    effective_from: string | null;
    claimed: string;
  }[];
};
