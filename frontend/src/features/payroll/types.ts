export type EmpRef = { public_id: string; name: string; employee_code: string };

export type Run = {
  public_id: string;
  month: string;
  period_start: string;
  period_end: string;
  run_type: 'regular' | 'reversal';
  status:
    'draft' | 'processing' | 'processed' | 'reviewed' | 'locked' | 'paid' | 'reversed' | 'failed';
  reverses: string | null;
  total_employees: number;
  processed_employees: number;
  total_gross: string;
  total_deductions: string;
  total_employer: string;
  total_net: string;
  error: string;
  skipped: { employee_code: string; name: string; reason: string }[];
  processed_at: string | null;
  reviewed_at: string | null;
  reviewed_by: string | null;
  locked_at: string | null;
  locked_by: string | null;
  paid_on: string | null;
  payment_reference: string;
  notes: string;
};

export type RunEmployee = {
  public_id: string;
  employee: EmpRef;
  days_in_period: number;
  paid_days: string;
  lop_days: string;
  gross_earnings: string;
  total_deductions: string;
  employer_contributions: string;
  net_pay: string;
  is_on_hold: boolean;
  hold_released: boolean;
  status: 'ok' | 'warning' | 'error';
  messages: string[];
  previous_net: string | null;
  has_payslip: boolean;
};

export type RunLine = {
  code: string;
  name: string;
  kind: 'earning' | 'deduction' | 'employer_contribution' | 'reimbursement' | 'rounding';
  amount: string;
  is_arrear: boolean;
  basis: string | null;
  rule: { table: string; id: number; version: number } | null;
  meta: Record<string, unknown>;
};

export type Component = {
  public_id: string;
  code: string;
  name: string;
  kind: 'earning' | 'deduction' | 'employer_contribution' | 'reimbursement';
  is_system: boolean;
  is_taxable: boolean;
  tax_head: string;
  in_pf_wage: boolean;
  in_esi_wage: boolean;
  in_pt_wage: boolean;
  in_lwf_wage: boolean;
  in_gratuity_wage: boolean;
  in_bonus_wage: boolean;
  in_labour_code_wage: boolean;
  in_overtime_wage: boolean;
  is_prorated: boolean;
  rounding: string;
  show_on_payslip: boolean;
  payslip_order: number;
  is_active: boolean;
};

export type StructureRow = {
  component: string;
  name?: string;
  kind?: string;
  calc_type: 'fixed' | 'percent_of_ctc' | 'percent_of_component' | 'formula' | 'balancing';
  value: string;
  base_component: string | null;
  formula: string;
};

export type Structure = {
  public_id: string;
  name: string;
  description: string;
  is_active: boolean;
  lines: StructureRow[];
};

export type Breakup = {
  monthly_ctc: string;
  monthly_gross: string;
  lines: { code: string; name: string; kind: string; monthly: string; annual: string }[];
  employer: { code: string; name: string; monthly: string; annual: string }[];
  warnings: string[];
};

export type Salary = {
  public_id: string;
  employee: EmpRef;
  structure: string;
  effective_from: string;
  effective_to: string | null;
  annual_ctc: string;
  monthly_gross: string;
  reason: string;
  remarks: string;
  warnings: string[];
  lines: { code: string; name: string; kind: string; monthly: string; annual: string }[];
  created_at: string;
};

export type Claim = {
  public_id: string;
  employee: EmpRef;
  category: string;
  bill_date: string;
  amount: string;
  approved_amount: string | null;
  description: string;
  status: string;
  has_bill: boolean;
  created_at: string;
};

export type EMI = {
  id: number;
  due_month: string;
  opening_principal: string;
  principal_part: string;
  interest_part: string;
  amount: string;
  closing_principal: string;
  status: string;
};

export type Loan = {
  public_id: string;
  employee: EmpRef;
  loan_type: 'loan' | 'salary_advance';
  principal: string;
  interest_rate: string;
  tenure_months: number;
  emi_amount: string;
  first_emi_month: string | null;
  purpose: string;
  status: string;
  disbursed_on: string | null;
  outstanding_principal: string;
  closed_on: string | null;
  created_at: string;
  schedule: EMI[];
};

export const RUN_STEPS: Run['status'][] = ['draft', 'processed', 'reviewed', 'locked', 'paid'];
