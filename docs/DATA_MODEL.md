# Data model

Conventions used by every table (not repeated in the diagrams):

| Column | Notes |
|---|---|
| `id` | `bigint` identity primary key. A separate `uuid` column (`public_id`) is exposed in APIs and URLs so internal ids never leak. |
| `tenant_id` | On every tenant-owned table. Indexed first in composite indexes. |
| `company_id` | On every table whose data belongs to one legal employer. |
| `created_at`, `updated_at`, `created_by_id`, `updated_by_id` | From `AuditedModel`. |
| `is_active` / soft delete | Master data is deactivated, not deleted. Transactional payroll data is never deleted. |
| `effective_from`, `effective_to` | On every effective-dated table. `effective_to` NULL = open. A Postgres `EXCLUDE USING gist` constraint stops overlaps for the same key. |
| Money | `NUMERIC(14,2)`. Rates/percentages `NUMERIC(7,4)`. Never float. |
| `*_enc` | Encrypted field (Fernet). Paired `*_hash` blind index where lookups are needed. |

Diagrams are split by domain; entities that appear in several diagrams are shown with only their key columns after the first time.

---

## 1. Platform: tenancy, identity, RBAC, workflow, audit

```mermaid
erDiagram
    TENANT ||--o{ COMPANY : owns
    TENANT ||--o{ USER : has
    USER ||--o{ ROLE_ASSIGNMENT : holds
    ROLE ||--o{ ROLE_ASSIGNMENT : granted_as
    ROLE ||--o{ ROLE_PERMISSION : includes
    PERMISSION ||--o{ ROLE_PERMISSION : in
    USER ||--o{ USER_SESSION : signs_in
    USER |o--o| EMPLOYEE : "is (optional)"
    APPROVAL_WORKFLOW ||--|{ APPROVAL_STEP : has
    APPROVAL_WORKFLOW ||--o{ APPROVAL_REQUEST : instantiates
    APPROVAL_REQUEST ||--o{ APPROVAL_ACTION : records
    USER ||--o{ NOTIFICATION : receives
    USER ||--o{ AUDIT_LOG : acts

    TENANT {
        bigint id PK
        string name
        string slug UK
        string plan
        string status
        jsonb settings
    }
    USER {
        bigint id PK
        bigint tenant_id FK "NULL for platform super admin"
        string email UK
        string password "argon2"
        bool is_platform_admin
        bool totp_enabled
        datetime last_login
        int failed_logins
        datetime locked_until
    }
    ROLE {
        bigint id PK
        bigint tenant_id FK "NULL = system role"
        string code
        string name
        bool is_system
    }
    PERMISSION {
        bigint id PK
        string module
        string action "view|create|edit|delete|approve|export|..."
    }
    ROLE_PERMISSION {
        bigint role_id FK
        bigint permission_id FK
    }
    ROLE_ASSIGNMENT {
        bigint id PK
        bigint user_id FK
        bigint role_id FK
        bigint company_id FK
        string scope "company|branch|department|team|own"
        bigint scope_object_id "branch/department id"
        date valid_from
        date valid_to
    }
    USER_SESSION {
        bigint id PK
        bigint user_id FK
        string refresh_jti
        string device
        inet ip
        datetime last_seen
        datetime revoked_at
    }
    APPROVAL_WORKFLOW {
        bigint id PK
        bigint company_id FK
        string module "leave|reimbursement|loan|..."
        jsonb conditions
        bool is_active
    }
    APPROVAL_STEP {
        bigint id PK
        bigint workflow_id FK
        int sequence
        string approver_rule "reporting_manager|role|user|skip_level"
        jsonb approver_config
        int sla_hours
        string on_timeout "escalate|auto_approve|none"
    }
    APPROVAL_REQUEST {
        bigint id PK
        bigint workflow_id FK
        string object_type
        bigint object_id
        int current_step
        string status "pending|approved|rejected|cancelled"
    }
    APPROVAL_ACTION {
        bigint id PK
        bigint request_id FK
        int step
        bigint actor_id FK
        string action
        text comment
        datetime acted_at
    }
    NOTIFICATION {
        bigint id PK
        bigint user_id FK
        string channel "in_app|email|sms|whatsapp"
        string template_code
        jsonb payload
        string status
        datetime read_at
    }
    AUDIT_LOG {
        bigint id PK
        bigint tenant_id
        bigint company_id
        bigint actor_id
        string object_type
        bigint object_id
        string action "create|update|delete|view_sensitive|login|..."
        jsonb before
        jsonb after
        inet ip
        string request_id
        datetime at
    }
```

Also in `core`: `ImportJob` (kind, file, status, row counts, first 200 row errors, error-report file) and `UserSession` (one per refresh-token family). Planned: per-tenant `NotificationTemplate` overrides, `DeviceApiKey` (biometric devices, Phase 2).

As built in Phase 1: `ApprovalRequest` stores the resolved chain in `steps` (JSON: sequence, approver type, approver user ids, SLA) plus `current_approver_ids`, and points at its subject through a content type + object id (D-017). Uploaded documents use a `FileField` on `EmployeeDocument` directly rather than a separate `FileObject` table.

---

## 2. Organisation and employee master

```mermaid
erDiagram
    COMPANY ||--o{ BRANCH : has
    COMPANY ||--o{ DEPARTMENT : has
    COMPANY ||--o{ DESIGNATION : has
    COMPANY ||--o{ GRADE : has
    COMPANY ||--o{ COST_CENTRE : has
    DEPARTMENT ||--o{ DEPARTMENT : parent_of
    STATE ||--o{ BRANCH : located_in
    COMPANY ||--o{ EMPLOYEE : employs
    EMPLOYEE ||--o{ EMPLOYEE : reports_to
    EMPLOYEE ||--o{ JOB_HISTORY : has
    EMPLOYEE ||--o{ EMPLOYEE_ADDRESS : has
    EMPLOYEE ||--o{ EMERGENCY_CONTACT : has
    EMPLOYEE ||--o{ EDUCATION : has
    EMPLOYEE ||--o{ EXPERIENCE : has
    EMPLOYEE ||--o{ FAMILY_MEMBER : has
    EMPLOYEE ||--o{ EMPLOYEE_DOCUMENT : has
    EMPLOYEE ||--o{ BANK_ACCOUNT : paid_to
    FAMILY_MEMBER ||--o{ NOMINATION : nominated_in

    COMPANY {
        bigint id PK
        bigint tenant_id FK
        string legal_name
        string pan_enc
        string tan
        string cin
        string gstin
        string pf_establishment_code
        string esi_employer_code
        string lwf_registration
        date fy_start "default 1 April"
        string default_tax_regime
    }
    STATE {
        string code PK "OD, MH, KA, WB, TN, DL, HR ..."
        string name
    }
    BRANCH {
        bigint id PK
        bigint company_id FK
        string name
        string state_code FK "drives PT, LWF, holidays"
        string pt_registration
        string esi_sub_code
        bool is_esi_covered
        jsonb address
    }
    DEPARTMENT {
        bigint id PK
        bigint company_id FK
        bigint parent_id FK
        string name
        bigint head_employee_id FK
    }
    DESIGNATION {
        bigint id PK
        bigint company_id FK
        string name
    }
    GRADE {
        bigint id PK
        bigint company_id FK
        string code
        int level
    }
    COST_CENTRE {
        bigint id PK
        bigint company_id FK
        string code
        string name
    }
    EMPLOYEE {
        bigint id PK
        bigint tenant_id FK
        bigint company_id FK
        bigint user_id FK "ESS login"
        string employee_code UK "unique per company"
        string first_name
        string middle_name
        string last_name
        date date_of_birth
        string gender
        date date_of_joining
        date date_of_confirmation
        date date_of_leaving
        string status "active|probation|notice|separated|inactive"
        string employment_type "permanent|contract|fixed_term|intern|consultant"
        bigint reporting_manager_id FK
        bigint branch_id FK "current, denormalised from job history"
        bigint department_id FK
        bigint designation_id FK
        bigint grade_id FK
        bigint cost_centre_id FK
        string pan_enc
        string pan_hash
        string aadhaar_last4
        string aadhaar_enc "optional"
        string uan_enc
        string esi_ip_number_enc
        string tax_regime "old|new for current FY"
        bool is_pf_applicable
        bool is_esi_applicable
        bool is_pt_applicable
        bool is_lwf_applicable
        bool is_international_worker
        bool is_disabled_person
    }
    JOB_HISTORY {
        bigint id PK
        bigint employee_id FK
        date effective_from
        date effective_to
        string event "join|transfer|promotion|redesignation|revision|confirmation"
        bigint branch_id FK
        bigint department_id FK
        bigint designation_id FK
        bigint grade_id FK
        bigint reporting_manager_id FK
        bigint cost_centre_id FK
        text remarks
    }
    BANK_ACCOUNT {
        bigint id PK
        bigint employee_id FK
        string account_number_enc
        string account_number_hash
        string ifsc
        string bank_name
        bool is_primary
        date effective_from
    }
    EMPLOYEE_DOCUMENT {
        bigint id PK
        bigint employee_id FK
        string doc_type
        bigint file_id FK
        date expiry_date
        string verification_status
    }
    FAMILY_MEMBER {
        bigint id PK
        bigint employee_id FK
        string name
        string relation
        date date_of_birth
        bool is_dependent
    }
    NOMINATION {
        bigint id PK
        bigint family_member_id FK
        string scheme "pf|gratuity|esi|insurance"
        decimal share_percent
    }
```

`EMPLOYEE.branch_id` etc. are a denormalised copy of the current `JOB_HISTORY` row for fast filtering; services keep them in sync and an hourly Celery beat job applies future-dated rows when their date arrives. `effective_to` is inclusive; overlaps are rejected by a trigger (D-014).

`PROFILE_CHANGE_REQUEST` (employee, changes JSON, previous JSON, reason, status) holds ESS-proposed changes until approved (D-018).

**Transfer module**: a `TransferRequest` (from/to branch, department, manager, effective date, workflow) that, on approval and on the effective date, closes the current `JOB_HISTORY` row and opens a new one. A state change of branch also changes PT/LWF jurisdiction from the effective date.

---

## 3. Time: shifts, attendance, holidays, leave

```mermaid
erDiagram
    SHIFT ||--o{ SHIFT_ASSIGNMENT : assigned_in
    EMPLOYEE ||--o{ SHIFT_ASSIGNMENT : works
    WEEKLY_OFF_POLICY ||--o{ SHIFT_ASSIGNMENT : uses
    EMPLOYEE ||--o{ PUNCH : records
    ATTENDANCE_DEVICE ||--o{ PUNCH : sends
    EMPLOYEE ||--o{ ATTENDANCE_DAY : has
    ATTENDANCE_DAY ||--o{ REGULARIZATION_REQUEST : corrected_by
    HOLIDAY_CALENDAR ||--|{ HOLIDAY : contains
    HOLIDAY_CALENDAR ||--o{ BRANCH : applies_to
    COMPANY ||--o{ ATTENDANCE_PERIOD_LOCK : locks
    LEAVE_TYPE ||--o{ LEAVE_POLICY : configured_by
    LEAVE_POLICY ||--o{ LEAVE_BALANCE : drives
    EMPLOYEE ||--o{ LEAVE_BALANCE : has
    LEAVE_BALANCE ||--o{ LEAVE_LEDGER : movements
    EMPLOYEE ||--o{ LEAVE_REQUEST : applies
    LEAVE_TYPE ||--o{ LEAVE_REQUEST : of_type

    SHIFT {
        bigint id PK
        bigint company_id FK
        string code
        time start_time
        time end_time
        bool crosses_midnight
        int grace_in_minutes
        int grace_out_minutes
        int half_day_min_minutes
        int full_day_min_minutes
        int late_marks_per_half_day
        int break_minutes
        bool ot_eligible
        int ot_after_minutes
    }
    SHIFT_ASSIGNMENT {
        bigint id PK
        bigint employee_id FK
        bigint shift_id FK
        bigint weekly_off_policy_id FK
        date effective_from
        date effective_to
    }
    WEEKLY_OFF_POLICY {
        bigint id PK
        bigint company_id FK
        jsonb pattern "e.g. all Sundays, 2nd+4th Saturday"
    }
    ATTENDANCE_DEVICE {
        bigint id PK
        bigint branch_id FK
        string serial
        string api_key_hash
    }
    PUNCH {
        bigint id PK
        bigint employee_id FK
        datetime punched_at
        string direction "in|out|unknown"
        string source "device|web|mobile|import|manual"
        bigint device_id FK
    }
    ATTENDANCE_DAY {
        bigint id PK
        bigint employee_id FK
        date work_date
        bigint shift_id FK
        datetime first_in
        datetime last_out
        int worked_minutes
        string status "P|A|HD|WO|H|L|LOP|OD|WFH"
        decimal paid_fraction "1, 0.5, 0"
        bool is_late
        int ot_minutes
        string source
        bool is_locked
    }
    REGULARIZATION_REQUEST {
        bigint id PK
        bigint attendance_day_id FK
        string reason
        datetime requested_in
        datetime requested_out
        string status
    }
    HOLIDAY_CALENDAR {
        bigint id PK
        bigint company_id FK
        int year
        string name
    }
    HOLIDAY {
        bigint id PK
        bigint calendar_id FK
        date date
        string name
        bool is_optional
    }
    ATTENDANCE_PERIOD_LOCK {
        bigint id PK
        bigint company_id FK
        date period_start
        date period_end
        datetime locked_at
        bigint locked_by_id FK
    }
    LEAVE_TYPE {
        bigint id PK
        bigint company_id FK
        string code "CL|SL|EL|ML|PL|CO|LOP"
        bool is_paid
        bool is_encashable
    }
    LEAVE_POLICY {
        bigint id PK
        bigint leave_type_id FK
        date effective_from
        date effective_to
        string accrual_frequency "monthly|quarterly|yearly|none"
        decimal accrual_amount
        decimal max_balance
        decimal carry_forward_cap
        decimal encash_cap
        bool sandwich_rule
        bool allowed_in_probation
        string gender_eligibility
        jsonb applicability "grades, employment types, branches"
        decimal min_days
        decimal max_days_per_request
        int notice_days
    }
    LEAVE_BALANCE {
        bigint id PK
        bigint employee_id FK
        bigint leave_type_id FK
        int leave_year
        decimal opening
        decimal accrued
        decimal availed
        decimal encashed
        decimal lapsed
        decimal closing "derived"
    }
    LEAVE_LEDGER {
        bigint id PK
        bigint balance_id FK
        date txn_date
        string txn_type "opening|accrual|availed|cancelled|encashed|lapsed|adjustment"
        decimal days
        string reference
    }
    LEAVE_REQUEST {
        bigint id PK
        bigint employee_id FK
        bigint leave_type_id FK
        date from_date
        date to_date
        string from_session "full|first_half|second_half"
        string to_session
        decimal days
        string status
        text reason
    }
```

As built in Phase 2 (differences from the diagram): punches are `Punch`; `AttendanceDay` carries `paid_days`, `lop_days`, `leave_days`, `leave_type`, `source` (computed / manual / import / regularized) and `is_locked`; months are `AttendancePeriod` (lock state, `consumed_by_payroll`) with one `AttendanceSummary` per employee; `RegularizationRequest` holds requested in/out times; `AttendanceDevice` stores a key prefix and SHA-256 hash. Leave policies use `balance_mode` (accrual / unlimited) plus caps and rules (D-028); `LeaveLedger` rows carry a unique `reference` per balance; `LeaveRequest.day_breakdown` stores the charged days (JSON). Holiday calendars have a many-to-many to branches (none = all branches). Overlap triggers guard `ShiftAssignment` and `LeavePolicy`; a trigger guards locked attendance days.

The **monthly attendance summary** handed to payroll is computed from `ATTENDANCE_DAY` after the period lock: `days_in_period`, `paid_days`, `lop_days`, `ot_hours` (by rate), `late_marks`. LOP from leave without balance is posted as `ATTENDANCE_DAY.status = LOP`.

---

## 4. Payroll

```mermaid
erDiagram
    SALARY_COMPONENT ||--o{ STRUCTURE_COMPONENT : used_in
    SALARY_STRUCTURE ||--|{ STRUCTURE_COMPONENT : defines
    SALARY_STRUCTURE ||--o{ EMPLOYEE_SALARY : template_for
    EMPLOYEE ||--o{ EMPLOYEE_SALARY : earns
    EMPLOYEE_SALARY ||--|{ EMPLOYEE_SALARY_LINE : breakup
    SALARY_COMPONENT ||--o{ EMPLOYEE_SALARY_LINE : of
    COMPANY ||--o{ PAYROLL_PERIOD : has
    PAYROLL_PERIOD ||--o{ PAYROLL_RUN : processed_by
    PAYROLL_RUN ||--o{ PAYROLL_EMPLOYEE : covers
    EMPLOYEE ||--o{ PAYROLL_EMPLOYEE : paid_in
    PAYROLL_EMPLOYEE ||--|{ PAYROLL_LINE : itemised
    SALARY_COMPONENT ||--o{ PAYROLL_LINE : of
    PAYROLL_EMPLOYEE ||--o| PAYSLIP : produces
    PAYROLL_RUN ||--o{ BANK_FILE : pays_via
    EMPLOYEE ||--o{ REIMBURSEMENT : claims
    EMPLOYEE ||--o{ LOAN : borrows
    LOAN ||--|{ LOAN_EMI : schedule
    EMPLOYEE ||--o{ OVERTIME_ENTRY : works
    EMPLOYEE ||--o{ BONUS_ENTRY : receives
    EMPLOYEE ||--o{ ARREAR : due
    EMPLOYEE ||--o{ SALARY_HOLD : held
    FBP_PLAN ||--|{ FBP_HEAD : contains
    EMPLOYEE ||--o{ FBP_ALLOCATION : chooses
    FBP_HEAD ||--o{ FBP_ALLOCATION : allocated_to

    SALARY_COMPONENT {
        bigint id PK
        bigint company_id FK
        string code UK "BASIC, DA, HRA, SPL, CONV, PF_EE, ..."
        string name
        string kind "earning|deduction|employer_contribution|reimbursement|info"
        string calc_type "fixed|percent_of|formula|slab|input"
        text formula "safe expression over other component codes"
        int calc_order
        string rounding "nearest_rupee|up|down|paise"
        bool is_taxable
        string tax_head "config label, e.g. salary/perquisite/allowance"
        bool in_pf_wage
        bool in_esi_wage
        bool in_pt_wage
        bool in_lwf_wage
        bool in_gratuity_wage
        bool in_bonus_wage
        bool in_labour_code_wage
        bool is_prorated
        bool is_arrear_applicable
        bool show_on_payslip
    }
    SALARY_STRUCTURE {
        bigint id PK
        bigint company_id FK
        string name
        bigint grade_id FK "optional default"
    }
    STRUCTURE_COMPONENT {
        bigint structure_id FK
        bigint component_id FK
        string calc_type
        decimal value
        text formula
    }
    EMPLOYEE_SALARY {
        bigint id PK
        bigint employee_id FK
        bigint structure_id FK
        date effective_from
        date effective_to
        decimal annual_ctc
        string reason "join|revision|promotion|correction"
        bigint revision_ref "appraisal id, optional"
    }
    EMPLOYEE_SALARY_LINE {
        bigint employee_salary_id FK
        bigint component_id FK
        decimal monthly_amount
        decimal annual_amount
    }
    PAYROLL_PERIOD {
        bigint id PK
        bigint company_id FK
        date start_date
        date end_date
        int fy_start_year
        int month_index
        bigint attendance_lock_id FK
    }
    PAYROLL_RUN {
        bigint id PK
        bigint period_id FK
        string run_type "regular|off_cycle|reversal|fnf|bonus|arrear"
        bigint reverses_run_id FK
        string status "draft|processing|processed|reviewed|locked|paid|failed"
        int total_employees
        int processed_employees
        decimal total_gross
        decimal total_net
        datetime locked_at
        bigint locked_by_id FK
    }
    PAYROLL_EMPLOYEE {
        bigint id PK
        bigint run_id FK
        bigint employee_id FK
        bigint employee_salary_id FK
        decimal days_in_period
        decimal paid_days
        decimal lop_days
        decimal gross
        decimal total_deductions
        decimal net_pay
        bool is_on_hold
        string inputs_hash
        jsonb input_snapshot
        jsonb rule_versions "pf, esi, pt, lwf, tax rule ids+versions"
        string status "ok|warning|error|skipped"
        jsonb messages
    }
    PAYROLL_LINE {
        bigint id PK
        bigint payroll_employee_id FK
        bigint component_id FK
        string kind
        decimal amount
        decimal arrear_amount
        decimal ytd_amount
        bigint rule_id "statutory rule used, if any"
        int rule_version
    }
    PAYSLIP {
        bigint id PK
        bigint payroll_employee_id FK
        bigint file_id FK
        datetime published_at
        datetime emailed_at
    }
    BANK_FILE {
        bigint id PK
        bigint run_id FK
        string format_code "generic_csv|hdfc|icici|sbi|..."
        bigint file_id FK
        decimal total_amount
        int record_count
    }
    REIMBURSEMENT {
        bigint id PK
        bigint employee_id FK
        string category
        date bill_date
        decimal claimed_amount
        decimal approved_amount
        bool is_taxable
        string status "draft|submitted|approved|rejected|paid"
        bigint paid_in_run_id FK
    }
    LOAN {
        bigint id PK
        bigint employee_id FK
        string loan_type "loan|salary_advance"
        decimal principal
        decimal interest_rate
        int tenure_months
        date disbursed_on
        date first_emi_period
        decimal outstanding
        string status "applied|approved|disbursed|closed|foreclosed|written_off"
        bool perquisite_applicable
    }
    LOAN_EMI {
        bigint id PK
        bigint loan_id FK
        date due_period
        decimal principal_part
        decimal interest_part
        decimal amount
        string status "due|deducted|skipped|prepaid"
        bigint deducted_in_run_id FK
    }
    OVERTIME_ENTRY {
        bigint id PK
        bigint employee_id FK
        date work_date
        decimal hours
        decimal rate_multiplier "e.g. 2x"
        string status
        bigint paid_in_run_id FK
    }
    BONUS_ENTRY {
        bigint id PK
        bigint employee_id FK
        string bonus_type "statutory|performance|joining|retention|festival"
        decimal amount
        bigint pay_period_id FK
        bigint paid_in_run_id FK
    }
    ARREAR {
        bigint id PK
        bigint employee_id FK
        bigint source_salary_id FK
        date from_period
        date to_period
        jsonb component_amounts
        bigint paid_in_run_id FK
    }
    SALARY_HOLD {
        bigint id PK
        bigint employee_id FK
        bigint period_id FK
        string reason
        datetime released_at
    }
    FBP_PLAN {
        bigint id PK
        bigint company_id FK
        int fy_start_year
        date window_open
        date window_close
    }
    FBP_HEAD {
        bigint id PK
        bigint plan_id FK
        string code "FUEL|TELEPHONE|MEAL|LTA|..."
        decimal annual_limit
        bool requires_bills
        bool carry_forward
    }
    FBP_ALLOCATION {
        bigint id PK
        bigint employee_id FK
        bigint head_id FK
        decimal annual_amount
        decimal claimed_amount
        decimal taxed_amount "unclaimed, taxed at year-end"
    }
```

`PAYROLL_EMPLOYEE.input_snapshot` + `rule_versions` make every number reproducible: the engine can be re-run on the stored snapshot and must produce identical lines (a CI property test does exactly this).

---

## 5. Tax (TDS on salary)

```mermaid
erDiagram
    TAX_REGIME ||--|{ TAX_SLAB : has
    TAX_REGIME ||--o{ TAX_REBATE : has
    TAX_REGIME ||--o{ TAX_SURCHARGE : has
    DEDUCTION_HEAD ||--o{ EXEMPTION_LIMIT : limited_by
    EMPLOYEE ||--o{ TAX_DECLARATION : files
    TAX_DECLARATION ||--|{ DECLARATION_ITEM : contains
    DEDUCTION_HEAD ||--o{ DECLARATION_ITEM : under
    DECLARATION_ITEM ||--o{ INVESTMENT_PROOF : evidenced_by
    EMPLOYEE ||--o{ TAX_COMPUTATION : has
    TAX_COMPUTATION ||--|{ TAX_COMPUTATION_LINE : details
    EMPLOYEE ||--o{ PREVIOUS_EMPLOYMENT_INCOME : declares
    EMPLOYEE ||--o{ OPENING_YTD : migrated_with
    EMPLOYEE ||--o{ FORM16 : receives

    TAX_REGIME {
        bigint id PK
        int fy_start_year
        string code "old|new"
        string act "IT_ACT_1961|IT_ACT_2025"
        string label
        decimal standard_deduction
        decimal cess_percent
        bool is_default
        date effective_from
    }
    TAX_SLAB {
        bigint id PK
        bigint regime_id FK
        string age_band "below_60|60_to_80|above_80|any"
        decimal income_from
        decimal income_to
        decimal rate_percent
    }
    TAX_REBATE {
        bigint id PK
        bigint regime_id FK
        string section_label "config, e.g. 87A"
        decimal income_ceiling
        decimal max_rebate
        bool marginal_relief
    }
    TAX_SURCHARGE {
        bigint id PK
        bigint regime_id FK
        decimal income_from
        decimal income_to
        decimal rate_percent
        bool marginal_relief
    }
    DEDUCTION_HEAD {
        bigint id PK
        string code "C80C, C80D, HRA, HOME_LOAN_INT, NPS_EE, NPS_ER, ..."
        string section_label "per-Act label from config"
        string allowed_regimes "old|new|both"
        string group_code "limit group, e.g. 80C aggregate"
    }
    EXEMPTION_LIMIT {
        bigint id PK
        bigint head_id FK
        int fy_start_year
        decimal max_amount
        jsonb params "e.g. HRA metro %, age-based limits"
    }
    TAX_DECLARATION {
        bigint id PK
        bigint employee_id FK
        int fy_start_year
        string regime_choice
        string status "draft|submitted|locked|proof_window|verified"
        datetime submitted_at
    }
    DECLARATION_ITEM {
        bigint id PK
        bigint declaration_id FK
        bigint head_id FK
        decimal declared_amount
        decimal verified_amount
        jsonb details "landlord PAN, lender, policy no."
    }
    INVESTMENT_PROOF {
        bigint id PK
        bigint item_id FK
        bigint file_id FK
        decimal amount
        string status "pending|accepted|rejected|partial"
        bigint reviewed_by_id FK
    }
    TAX_COMPUTATION {
        bigint id PK
        bigint employee_id FK
        int fy_start_year
        bigint payroll_run_id FK
        string regime
        decimal projected_gross
        decimal exemptions
        decimal deductions
        decimal taxable_income
        decimal tax_on_income
        decimal rebate
        decimal surcharge
        decimal cess
        decimal total_tax
        decimal tds_till_date
        decimal remaining_months
        decimal monthly_tds
        jsonb rule_versions
    }
    TAX_COMPUTATION_LINE {
        bigint computation_id FK
        string line_code
        string label
        decimal amount
    }
    PREVIOUS_EMPLOYMENT_INCOME {
        bigint id PK
        bigint employee_id FK
        int fy_start_year
        decimal gross
        decimal exemptions
        decimal pf
        decimal pt
        decimal tds
    }
    OPENING_YTD {
        bigint id PK
        bigint employee_id FK
        int fy_start_year
        bigint component_id FK
        decimal amount
    }
    FORM16 {
        bigint id PK
        bigint employee_id FK
        int fy_start_year
        bigint part_a_file_id FK "uploaded from TRACES"
        bigint part_b_file_id FK "generated"
        string signature_status
    }
```

Section numbers and form names are labels in `DEDUCTION_HEAD.section_label` / `TAX_REGIME.act`, because the Income-tax Act, 2025 renumbers them from tax year 2026-27 (see D-008).

**As built (Phase 4):** rebate fields live on `TaxRegime`; `EXEMPTION_LIMIT` is folded into per-FY `DeductionHead` rows (limit, senior limit, params) plus `DeductionGroup` for shared limits; `TAX_COMPUTATION_LINE` is a JSON `lines` column on `TaxComputation`; `OPENING_YTD` is `OpeningTaxBalance` (amounts by tax purpose, not per component). FBP adds `FBPHead` (claim category + yearly limit) and `FBPAllocation` (employee, FY, head, amount, effective month). See D-035 and D-036.

---

## 6. Statutory rule tables (global, effective-dated)

```mermaid
erDiagram
    STATE ||--o{ PT_SLAB : levies
    STATE ||--o{ LWF_RULE : levies
    PF_RULE {
        bigint id PK
        date effective_from
        date effective_to
        int version
        decimal employee_rate "12.00"
        decimal employer_epf_rate "3.67"
        decimal employer_eps_rate "8.33"
        decimal edli_rate "0.50"
        decimal admin_charge_rate "0.50"
        decimal edli_admin_rate
        decimal min_admin_charge
        decimal wage_ceiling "15000"
        decimal eps_wage_ceiling "15000"
        string default_wage_basis "ceiling|actual"
        int eps_age_limit "58"
        string rounding
        string source_note
        date verified_on
    }
    ESI_RULE {
        bigint id PK
        date effective_from
        date effective_to
        int version
        decimal employee_rate "0.75"
        decimal employer_rate "3.25"
        decimal wage_ceiling "21000"
        decimal disabled_wage_ceiling "25000"
        decimal employee_exempt_daily_wage "176"
        jsonb contribution_periods "Apr-Sep, Oct-Mar"
        string rounding "up to next rupee"
        string source_note
        date verified_on
    }
    PT_SLAB {
        bigint id PK
        string state_code FK
        date effective_from
        date effective_to
        int version
        string gender "any|male|female"
        string frequency "monthly|half_yearly|annual"
        decimal wage_from
        decimal wage_to
        decimal amount
        jsonb month_overrides "e.g. {2: 300} for February"
        string source_note
        date verified_on
    }
    LWF_RULE {
        bigint id PK
        string state_code FK
        date effective_from
        date effective_to
        int version
        decimal employee_amount
        decimal employer_amount
        string basis "fixed|percent"
        decimal wage_cap
        jsonb deduction_months "e.g. [6,12]"
        string frequency "monthly|half_yearly|annual"
        string source_note
        date verified_on
    }
    GRATUITY_RULE {
        bigint id PK
        date effective_from
        int version
        decimal min_years "5"
        decimal min_years_fixed_term "1"
        int days_numerator "15"
        int days_denominator "26"
        decimal max_amount "2000000"
        int rounding_months_threshold "6"
        string source_note
    }
    BONUS_RULE {
        bigint id PK
        date effective_from
        int version
        decimal eligibility_wage_ceiling "21000"
        decimal calculation_wage_ceiling "7000 or min wage"
        decimal min_percent "8.33"
        decimal max_percent "20"
        int min_days_worked "30"
        string source_note
    }
    WAGE_DEFINITION_RULE {
        bigint id PK
        date effective_from
        int version
        decimal exclusion_cap_percent "50, Labour Codes"
        string source_note
    }
    COMPLIANCE_DUE_DATE {
        bigint id PK
        string return_type "PF_ECR|ESI|PT|LWF|TDS_PAYMENT|TDS_24Q|FORM16"
        string state_code "nullable"
        string frequency
        jsonb rule "day of following month / quarter mapping"
        date effective_from
        date effective_to
    }
```

Statutory outputs reference rules by `(rule_id, version)`. Per-company overrides (e.g. PF on actual wage, voluntary PF rate, employer share of PF capped) live in `CompanyStatutorySetting` (tenant data), not in these tables.

---

## 7. Compliance outputs

```mermaid
erDiagram
    COMPANY ||--o{ COMPLIANCE_FILING : files
    PAYROLL_RUN ||--o{ COMPLIANCE_FILING : sourced_from
    COMPLIANCE_FILING ||--o{ COMPLIANCE_FILING_LINE : contains
    COMPLIANCE_FILING ||--o{ CHALLAN : paid_by
    COMPLIANCE_FILING ||--o| COMPLIANCE_FILING : revises

    COMPLIANCE_FILING {
        bigint id PK
        bigint company_id FK
        string return_type "PF_ECR|ESI|PT|LWF|TDS_24Q|BONUS_REGISTER|GRATUITY_PROVISION"
        string state_code
        date period_start
        date period_end
        date due_date
        string status "not_started|generated|filed|paid|overdue|revised"
        bigint file_id FK
        bigint revises_id FK
        string acknowledgement_no
    }
    COMPLIANCE_FILING_LINE {
        bigint filing_id FK
        bigint employee_id FK
        jsonb values
    }
    CHALLAN {
        bigint id PK
        bigint filing_id FK
        string challan_no
        decimal amount
        date paid_on
        bigint file_id FK
    }
```

**As built (Phase 5):** `Filing` adds `version`, `params`, `rule_versions`, `source_runs`, `warnings` and a "superseded" status for revisions; `FilingLine` keeps per-employee values (identifiers trimmed to the last four characters); `Challan` adds the BSR code; `Form16` holds Part A/Part B files, a summary, signature status and a published flag; `ComplianceSettings` holds the deductor's responsible person, LWF registrations and bonus choices. Gratuity and bonus rules are effective-dated rows rather than per-FY. See D-038 to D-040.

---

## 8. Lifecycle and engagement modules (Phases 6–7)

```mermaid
erDiagram
    JOB_OPENING ||--o{ APPLICATION : receives
    CANDIDATE ||--o{ APPLICATION : submits
    APPLICATION ||--o{ INTERVIEW : has
    INTERVIEW ||--o{ INTERVIEW_FEEDBACK : collects
    APPLICATION ||--o| OFFER : results_in
    OFFER ||--o| EMPLOYEE : converts_to
    EMPLOYEE ||--o{ ONBOARDING_TASK : completes
    ONBOARDING_TEMPLATE ||--|{ ONBOARDING_TASK : seeds
    EMPLOYEE ||--o{ EXIT_REQUEST : raises
    EXIT_REQUEST ||--|{ EXIT_CLEARANCE : needs
    EXIT_REQUEST ||--o| FNF_SETTLEMENT : settles
    FNF_SETTLEMENT ||--|{ FNF_LINE : itemised
    LETTER_TEMPLATE ||--o{ GENERATED_LETTER : renders
    EMPLOYEE ||--o{ GENERATED_LETTER : receives
    APPRAISAL_CYCLE ||--o{ APPRAISAL : contains
    EMPLOYEE ||--o{ APPRAISAL : appraised_in
    APPRAISAL ||--|{ GOAL : sets
    APPRAISAL ||--o{ REVIEW : reviewed_by
    TRAINING_PROGRAM ||--o{ TRAINING_SESSION : runs
    TRAINING_SESSION ||--o{ TRAINING_ATTENDANCE : tracks
    EMPLOYEE ||--o{ TRAVEL_REQUEST : raises
    TRAVEL_REQUEST ||--o{ CLAIM : settled_by
    CLAIM ||--|{ CLAIM_LINE : has
    ASSET ||--o{ ASSET_ASSIGNMENT : issued_as
    EMPLOYEE ||--o{ ASSET_ASSIGNMENT : holds
    POLICY ||--|{ POLICY_VERSION : versions
    POLICY_VERSION ||--o{ POLICY_ACKNOWLEDGEMENT : acknowledged
    EMPLOYEE ||--o{ TICKET : raises
    TICKET ||--o{ TICKET_COMMENT : thread

    FNF_SETTLEMENT {
        bigint id PK
        bigint exit_request_id FK
        date last_working_day
        decimal notice_shortfall_days
        decimal notice_recovery
        decimal leave_encashment
        decimal gratuity
        decimal bonus
        decimal pending_reimbursements
        decimal loan_recovery
        decimal asset_recovery
        decimal tds
        decimal net_payable
        string status "draft|computed|approved|paid"
        bigint payroll_run_id FK "fnf run"
    }
    LETTER_TEMPLATE {
        bigint id PK
        bigint company_id FK
        string letter_type "offer|appointment|confirmation|increment|transfer|experience|relieving|custom"
        int version
        text body "Jinja placeholders"
        bool is_active
    }
    GOAL {
        bigint id PK
        bigint appraisal_id FK
        string title
        decimal weightage
        decimal self_score
        decimal manager_score
    }
    TICKET {
        bigint id PK
        bigint employee_id FK
        string category
        string priority
        bigint assignee_id FK
        datetime sla_due_at
        string status
        int csat
    }
```

Details for these modules (columns, states) are added to this document at the start of their phase.

**As built (Phase 6):** letters (`LetterTemplate` versioned by type + name, `GeneratedLetter` with rendered context and a link to the document vault); recruitment (`JobOpening`, `Candidate`, `Application` with stage, `Interview` with interviewers, `Feedback`, `Offer` with response token and converted `employee`); onboarding (`OnboardingTemplate`/`TemplateTask`, `OnboardingTask` with owner and due date); `employees.TransferRequest`; exit (`ExitSettings`, `ExitRequest`, `Clearance`, `Settlement` + `SettlementLine`). The F&F settlement does not create a payroll run: the last salary comes from the regular run (D-044).

**As built (Phase 7):** assets (`AssetCategory`, `Asset` with status, `AssetAssignment` with condition out/in and recovery; one open assignment per asset); policies (`Policy`, `PolicyVersion` with PDF, `Acknowledgement` per version and employee); helpdesk (`HelpdeskSettings` with SLA hours and auto-close days, `Category` with default assignee, `Ticket` with stored response/resolution due times and CSAT, `Comment` with internal flag); training (`Program`, `Session` with capacity, `Enrollment` with attendance and feedback); travel (`TravelSettings` limits by grade, `TravelRequest` with advance, `Expense` linked to the payroll `ReimbursementClaim` or recovery `PayrollAdjustment` it produced, `ExpenseLine` with bill); performance (`Cycle` with distribution and increment matrix, `Appraisal` with stage, scores, final and normalised rating and the revised `EmployeeSalary`, `Goal` with weightage and scores); `Employee.show_birthday`. See D-045 to D-051.

**As built (Phase 8):** reports (`SavedReport`: report code, chosen columns and filters, owner, shared flag; `ReportExport`: one Excel/PDF file per request with status, row count and the requesting user). Report definitions live in code, not tables (D-052). `policies.Announcement` (title, body, optional branch, show-from and until dates, pinned). Run progress is published through the cache, not new columns (D-054).

---

## 9. Key constraints and indexes

- `employee (company_id, employee_code)` unique; `employee (tenant_id, pan_hash)` unique where not null.
- `job_history`, `employee_salary`, `shift_assignment`, `leave_policy`, all rule tables: no overlapping `[effective_from, effective_to)` per key (`btree_gist` exclusion constraint).
- `attendance_day (employee_id, work_date)` unique.
- `payroll_employee (run_id, employee_id)` unique; only one non-reversed `regular` run per `(company_id, period)` reaches `locked`.
- `leave_balance (employee_id, leave_type_id, leave_year)` unique.
- Locked rows (`attendance_day.is_locked`, `payroll_run.status in (locked, paid)`) are protected by a trigger that rejects updates.
- Partial indexes on `status` for open workflow items (pending approvals, open tickets).
