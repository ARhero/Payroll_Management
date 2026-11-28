# Build Prompt: Multi-Company HRMS + Payroll + Compliance + ESS Platform (India)

> Product brief this repository is built from. Kept verbatim (except this note) as the scope reference for every phase.

---

## 0. Your role and how to work

You are a senior full-stack engineer building a production-grade **HR, Payroll and Statutory Compliance platform for Indian companies**. It will be sold to many client companies, so it must be **multi-tenant (multi-company)** from day one.

How I want you to work:

1. **Start with Phase 0 only.** Produce `docs/ARCHITECTURE.md`, `docs/DATA_MODEL.md` (ERD in Mermaid), and a `CLAUDE.md` with project conventions. Stop and show me before writing feature code.
2. Build **one phase at a time** (Section 9). At the end of each phase: run migrations, run all tests, seed demo data, and give me a short summary of what works and how to try it.
3. **Never hardcode statutory rates, slabs, ceilings or due dates.** Everything goes in versioned rule tables with `effective_from` / `effective_to` (Section 6).
4. Write tests for every calculation (payroll, tax, PF, ESI, PT, LWF, gratuity, bonus, F&F). Calculations are the product; a wrong number is a critical bug.
5. If a requirement is ambiguous, pick the most sensible option, note it in `docs/DECISIONS.md`, and keep going. Only stop to ask for decisions that are hard to reverse (e.g. tenancy model, auth provider).
6. Commit after each meaningful step with clear messages.

---

## 1. Tech stack (default — change only if you note why in DECISIONS.md)

| Layer | Choice |
|---|---|
| Backend | Python 3.12, **Django 5 + Django REST Framework** |
| Async jobs | Celery + Redis (payroll runs, bulk imports, report generation, emails) |
| Database | **PostgreSQL 16** (schema-per-tenant via `django-tenants`, or `company_id` row-level scoping — decide in Phase 0) |
| Frontend | **React 18 + TypeScript + Vite**, TanStack Query, React Router, React Hook Form + Zod |
| UI | Tailwind CSS + shadcn/ui; Recharts for dashboards |
| Auth | JWT (access + refresh) with SimpleJWT; optional TOTP 2FA for admins |
| Files | S3-compatible storage (MinIO locally) |
| PDFs | WeasyPrint (payslips, Form 16, letters) |
| Excel/CSV | openpyxl / pandas for imports and statutory file exports |
| Dev env | Docker Compose: `api`, `web`, `db`, `redis`, `worker`, `minio`, `mailhog` |
| Tests | pytest + pytest-django + factory_boy; Vitest + Testing Library; Playwright for key E2E flows |
| Quality | ruff, black, mypy (backend); ESLint, Prettier, `tsc --noEmit` (frontend); pre-commit hooks |

---

## 2. Product scope (from the source slides, de-duplicated)

The product has **four pillars** plus a shared platform layer.

### A. HRMS (Core HR)
1. Recruitment Management
2. Employee On-Boarding
3. Employee Management / Employee Database
4. Organization Chart
5. Transfer Module
6. Leave Management
7. Attendance Management
8. Shift Management
9. Holiday Module
10. Training Management
11. Performance Management
12. Travel & Claim Management
13. Document Management
14. Assets Management
15. Company Policy management
16. HR Helpdesk (employee queries / tickets)
17. Employee Birthday / Work Anniversary
18. HR Letters & Reports (offer letter, appointment, experience, relieving, etc.)
19. Employee Exit Plan (separation / offboarding)

### B. PMS — Payroll Management System
1. Salary Calculation (salary structures, components, monthly payroll run)
2. Reimbursements
3. Overtime
4. Bonus
5. Gratuity
6. Investment Proofs
7. Tax Declarations
8. Leave & Attendance integration (LOP, paid days)
9. Payslips / Reimbursement slips
10. Loans & Advances (EMI recovery through payroll)
11. Full & Final Settlement
12. Various Reports
13. Flexible Benefit Plan (FBP)

### C. CMS — Compliance Management System
1. Form 16 generation (Part A + Part B)
2. Labour Welfare Fund (state-wise)
3. Statutory Bonus (Payment of Bonus Act)
4. ESI return & challan
5. PF return & challan (EPFO ECR file)
6. TDS return & revised return (24Q data, quarterly)
7. Professional Tax (state-wise slabs)

### D. ESS — Employee Self Service (web, mobile-responsive)
1. Unique login per employee
2. Profile — personal, organization, CTC
3. Reimbursement of bills (submit with attachments)
4. Income tax declaration + investment proof upload
5. Loan & advance application
6. View CTC, holidays, leave balance/status, payslips
7. HR Helpdesk (raise and track tickets)
8. Income tax calculator (old vs new regime comparison)
9. View company policies (with acknowledgement)
10. Reports (own payslips, tax computation, attendance)
11. **Manager view:** track subordinates' attendance, leave, approvals

### E. Platform layer (shared)
- Multi-company tenancy, branches/locations, departments, designations, grades, cost centres
- Role-based access control (Section 3)
- Configurable approval workflows (multi-level, per module)
- Notifications: in-app + email (SMS/WhatsApp as pluggable providers later)
- Audit log on every create/update/delete of HR, payroll and compliance data
- Bulk import/export (Excel templates with validation and error report)
- Global search, dashboards per role

---

## 3. Roles and permissions

Seed these roles; permissions must be granular (module × action: view / create / edit / delete / approve / export) and scoped (own / team / department / branch / company).

| Role | Typical access |
|---|---|
| Super Admin (platform) | Manage tenants/companies, global rule tables |
| Company Admin | Everything within their company |
| HR Manager | All HRMS modules, letters, exits, reports |
| Payroll Admin | Salary structures, payroll runs, F&F, compliance outputs |
| Finance / Accounts | Approve reimbursements/loans, view payroll reports, bank files |
| Reporting Manager | Team attendance/leave, approvals, appraisals for subordinates |
| Employee | ESS only, own data |
| Recruiter / Interviewer | Recruitment pipeline, feedback |

Sensitive fields (PAN, Aadhaar, bank account, salary) must be **encrypted at rest** (field-level), masked in UI by default, and access-logged.

---

## 4. Core data model (expand in DATA_MODEL.md)

Minimum entities:

- `Company`, `Branch` (with **state** — drives PT/LWF), `Department`, `Designation`, `Grade`, `CostCentre`
- `Employee` (code, names, DOB, gender, DOJ, DOL, status, reporting manager, branch, dept, designation, grade, employment type, PAN, UAN, ESI IP no., Aadhaar (masked), bank details, tax regime)
- `EmployeeDocument`, `EmployeeAddress`, `EmergencyContact`, `Education`, `Experience`, `FamilyMember/Nominee`
- `JobHistory` (every transfer/promotion/salary revision as an effective-dated row)
- `SalaryComponent` (earning/deduction/employer contribution/reimbursement; taxable flag; PF-wage flag; ESI-wage flag; formula)
- `SalaryStructure` + `EmployeeSalary` (effective-dated, CTC breakup)
- `PayrollPeriod`, `PayrollRun` (states: Draft → Processed → Reviewed → Locked → Paid), `PayrollLine`
- `AttendanceRecord`, `Shift`, `ShiftAssignment`, `HolidayCalendar` (per branch), `LeaveType`, `LeavePolicy`, `LeaveBalance`, `LeaveRequest`
- `Reimbursement`, `Loan` + `LoanEMI`, `OvertimeEntry`, `BonusEntry`
- `TaxDeclaration`, `InvestmentProof`, `TaxComputation` (per employee per FY)
- `StatutoryRule` tables (Section 6)
- `Asset`, `AssetAssignment`
- `JobOpening`, `Candidate`, `Application`, `Interview`, `Offer`
- `OnboardingChecklist`, `ExitRequest`, `ExitChecklist`, `FnFSettlement`
- `TrainingProgram`, `TrainingSession`, `TrainingAttendance`
- `AppraisalCycle`, `Goal/KRA`, `Review`, `Rating`
- `TravelRequest`, `Claim`
- `Policy`, `PolicyAcknowledgement`
- `Ticket` (helpdesk), `TicketComment`
- `ApprovalWorkflow`, `ApprovalStep`, `ApprovalRequest`
- `Notification`, `AuditLog`

All money in **`Decimal` (NUMERIC(14,2))**, never float. Rounding rules configurable per component (nearest rupee is the common default).

---

## 5. Key module behaviour (acceptance criteria)

**Attendance & Shift**
- Sources: manual entry, Excel import, and a REST endpoint for biometric devices (API key per device).
- Shift rules: grace time, half-day threshold, late-mark rules, weekly offs, night-shift crossing midnight.
- Regularization requests with manager approval.
- Monthly attendance lock feeds payroll (paid days, LOP days, OT hours).

**Leave**
- Leave types with accrual (monthly/yearly), carry-forward caps, encashment, sandwich rule toggle, probation restrictions, gender/eligibility rules.
- Year-end processing job; balances visible in ESS.

**Payroll run**
- Steps: pick period → pull locked attendance, LOP, OT, arrears, reimbursements, loan EMIs, bonus → compute gross → compute statutory deductions (PF, ESI, PT, LWF) and TDS → net pay → review screen with variance vs last month → lock → generate payslips (PDF, emailed + in ESS) → bank transfer file (generic CSV + configurable bank formats).
- Support arrears (back-dated revisions), mid-month joiners/leavers (pro-rata), salary hold, and re-run before lock.
- Payroll calculation must be a **pure, testable engine** (`payroll/engine/`) separate from Django views.

**TDS / Income tax**
- Per FY: projected annual income, regime choice (old vs new), declared vs proof-verified exemptions, monthly TDS spread, re-computation each month.
- ESS calculator shows old vs new regime side by side.
- Note: the **Income-tax Act, 2025 replaces the 1961 Act from FY 2026-27**, so section numbers and form names may differ from older guides. Keep section labels, form names and slabs in config, not code, and flag in DECISIONS.md anything you were unsure about.

**Flexible Benefit Plan**
- Admin defines FBP basket (e.g. fuel, telephone, meal, LTA) with limits; employee allocates within CTC in ESS during a window; unclaimed amount becomes taxable at year-end.

**Loans & Advances**
- Application in ESS → approval workflow → disbursement → EMI schedule → auto-deduction in payroll → prepayment/foreclosure → balance recovered in F&F.

**Full & Final**
- On exit: last working day, notice period shortfall/buyout, leave encashment, gratuity (if eligible), pending reimbursements, bonus, loan recovery, asset recovery, final TDS → F&F statement PDF + relieving/experience letters.

**Gratuity**
- Eligibility years and formula configurable (commonly 15/26 × last drawn basic+DA × completed years, with a statutory cap). Monthly provision report + payout in F&F.

**Statutory Bonus**
- Eligibility wage ceiling, calculation ceiling, min/max % — all configurable. Annual computation + register.

**Compliance outputs (CMS)**
- **PF:** monthly ECR text file in EPFO format, challan summary, employee/employer split (EPF/EPS/EDLI/admin charges).
- **ESI:** monthly contribution file + challan summary, contribution-period logic.
- **PT:** state-wise slab deduction + monthly/annual return summary per state.
- **LWF:** state-wise contribution and periodicity (half-yearly/annual etc.).
- **TDS:** quarterly 24Q data export (in a format ready for the return-preparation utility), revised return support.
- **Form 16:** Part A data placeholder (from TRACES upload) + Part B auto-generated PDF per employee, bulk generation, digital-signature hook.
- Compliance calendar dashboard with due dates (from config) and status per month.

**Recruitment → Onboarding**
- Job openings, public careers page, candidate pipeline (Kanban), interview scheduling + feedback, offer letter from template → on acceptance convert candidate to employee → onboarding checklist (documents, assets, accounts, induction training).

**Performance**
- Appraisal cycles, goals/KRAs with weightage, self → manager → reviewer flow, ratings normalization (optional), outcome feeds salary revision.

**Documents & Letters**
- Template engine (Jinja-style placeholders) for offer, appointment, confirmation, increment, transfer, experience, relieving letters; versioned; generate PDF; store in employee's document vault.

**Org chart**
- Interactive tree from reporting-manager relationships; search, expand/collapse, export PNG.

**Helpdesk**
- Tickets with category, priority, SLA timers, assignment to HR, internal notes, employee-visible replies, CSAT on close.

**Dashboards**
- HR: headcount, joiners/leavers, attrition, birthdays/anniversaries this week, pending approvals.
- Payroll: monthly cost trend, component breakup, variance.
- Compliance: due/overdue filings.
- Employee: leave balance, latest payslip, pending requests, announcements.

**Reports**
- Report builder with filters and Excel/PDF export: salary register, bank statement, PF/ESI/PT/LWF registers, attendance muster, leave register, headcount, attrition, CTC report, TDS projection, loan outstanding, asset register.

---

## 6. Statutory rules engine (critical)

Create a `statutory` app with effective-dated, admin-editable tables:

- `PFRule` — employee %, employer EPF/EPS split, EDLI %, admin charges %, wage ceiling, options for "restrict to ceiling" vs "actual wage"
- `ESIRule` — employee %, employer %, wage eligibility ceiling, contribution periods
- `PTSlab` — **per state**, per gender if applicable, monthly slabs, special month (e.g. February adjustment)
- `LWFRule` — per state, employee/employer amounts, deduction months
- `TaxSlab` — per FY, per regime, slabs, rebate, surcharge, cess, standard deduction
- `ExemptionLimit` — per FY (HRA rules, 80C-type limits, etc., labelled by config)
- `GratuityRule`, `BonusRule`
- `ComplianceDueDate` — per return type

Seed realistic **current** values for at least Odisha, Maharashtra, Karnataka, West Bengal, Tamil Nadu, Delhi and Haryana, but add a visible "**Verify rates before production use**" banner in the admin UI. India's four Labour Codes and the new Income-tax Act change definitions (e.g. what counts as "wages"); keep the wage-definition flags per component configurable so a company can adjust without code changes.

Every computed statutory amount must store **which rule version** it used (for audit and re-computation).

---

## 7. Non-functional requirements

- **Security:** OWASP top-10 safe; rate-limited login; password policy; session/device list; field-level encryption for PII; signed URLs for files; CSRF/CORS correctly configured; no secrets in repo (`.env.example` only).
- **Audit:** immutable audit log (who, what, before/after, IP, timestamp); locked payroll runs cannot be edited, only reversed with a new run.
- **Performance:** payroll run for 5,000 employees should finish in under 2 minutes as a background job with progress shown in UI.
- **Data import:** Excel templates for employees, salary structures, attendance, opening leave balances, opening YTD tax figures (for mid-year migration).
- **i18n-ready** (English first), **Indian formatting** (₹, lakh/crore grouping, DD-MM-YYYY), timezone Asia/Kolkata.
- **Accessibility:** keyboard navigable, proper labels, WCAG AA contrast.
- **Responsive:** ESS must work well on mobile browsers.
- **API:** versioned (`/api/v1/`), OpenAPI docs via drf-spectacular.

---

## 8. Project structure

```
/backend
  /config            # settings (base/dev/prod), urls, celery
  /apps
    /core            # tenancy, users, roles, permissions, audit, notifications, workflows
    /org             # company, branch, dept, designation, grade, org chart
    /employees       # employee master, documents, job history, transfers
    /attendance      # shifts, attendance, regularization, holidays
    /leave
    /recruitment
    /onboarding
    /exit
    /performance
    /training
    /travel          # travel & claims
    /assets
    /helpdesk
    /policies
    /letters         # templates + generation
    /payroll         # structures, runs, payslips, loans, reimbursements, FBP, F&F
      /engine        # pure calculation code, heavily unit-tested
    /tax             # declarations, proofs, computation, Form 16
    /statutory       # rule tables + PF/ESI/PT/LWF/bonus/gratuity calculators
    /compliance      # ECR, ESI file, 24Q export, PT/LWF returns, calendar
    /reports
/frontend
  /src
    /app             # routing, layout, auth guard
    /features/<module>
    /components/ui
    /lib             # api client, formatters (₹, dates), permissions hook
/docs
docker-compose.yml
CLAUDE.md
```

---

## 9. Build phases

**Phase 0 — Foundations (stop for review after this)**
Architecture doc, ERD, tenancy decision, CLAUDE.md, Docker Compose, CI lint/test config, empty apps.

**Phase 1 — Platform + Org + Employee master**
Auth, RBAC, multi-company, audit log, workflows engine, notifications, org setup, employee master with documents and job history, bulk import, org chart, ESS login + profile.

**Phase 2 — Time: Attendance, Shifts, Holidays, Leave**
Including manager approvals and ESS views, monthly attendance lock.

**Phase 3 — Payroll core**
Salary components/structures, payroll engine, PF/ESI/PT/LWF, payroll run lifecycle, payslips, bank file, reimbursements, overtime, loans & advances.

**Phase 4 — Tax**
Declarations, proofs, regime comparison, monthly TDS, ESS tax calculator, FBP.

**Phase 5 — Compliance (CMS)**
ECR, ESI file, PT/LWF returns, 24Q export, Form 16 Part B, statutory bonus, gratuity, compliance calendar.

**Phase 6 — Lifecycle modules**
Recruitment, onboarding, transfers, exit + full & final, letters.

**Phase 7 — Engagement & operations**
Performance, training, travel & claims, assets, helpdesk, policies + acknowledgement, birthdays/anniversaries.

**Phase 8 — Reports, dashboards, hardening**
Report builder, role dashboards, performance test with 5,000 seeded employees, security review, Playwright E2E for: onboard employee → run payroll → generate payslip → exit with F&F.

---

## 10. Seed / demo data

A management command `seed_demo` that creates:
- 2 companies, 3 branches in different states (one in Odisha), 6 departments
- ~150 employees with realistic Indian names, varied salaries (some under ESI ceiling, some above PF ceiling), mixed tax regimes
- 3 months of attendance and leave, a few loans, reimbursements, one exit in progress
- Demo logins for each role, printed at the end of the command

---

## 11. Definition of done (every phase)

- Migrations clean, `docker compose up` works from scratch
- Backend and frontend tests pass; calculation coverage ≥ 90%
- Lint and type checks pass
- OpenAPI docs updated
- `docs/CHANGELOG.md` updated and a short "how to try it" note for me
