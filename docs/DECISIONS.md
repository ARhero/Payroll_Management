# Decisions

Each decision has an id, status and the reason. Statuses: **Proposed** (needs owner sign-off), **Accepted**, **Superseded**.

---

## D-001 Tenancy: shared schema with row-level `tenant_id` / `company_id` — Accepted (signed off 2026-11-28)

**Options considered**

| | Schema-per-tenant (`django-tenants`) | Shared schema, row-level scoping (chosen) |
|---|---|---|
| Isolation | Strong by construction | Enforced by app (scoped managers, RBAC) + Postgres RLS as backstop |
| Global statutory rule tables | Must live in `public` schema; cross-schema FKs awkward | Plain tables, normal FKs |
| Group with several legal companies | One schema per tenant still needs `company_id` inside it | Same model: tenant → companies |
| Platform-wide views (super admin, support, billing, rule-update impact) | Query every schema | Single query |
| Migrations | Run N times; slow and failure-prone at hundreds of tenants | Run once |
| Celery / reports / connection pooling | Must switch `search_path` per task; PgBouncer transaction mode complications | Normal |
| Per-tenant backup/restore, data residency | Easy | Needs export tooling (a tenant export command is planned) |

**Decision.** Shared schema. Each row carries `tenant_id`; company-level data also carries `company_id`. Isolation layers: tenant context middleware → default scoped manager → RBAC scope → Postgres RLS policies (Phase 8) → two-tenant leakage tests on every API module.

**Reason.** The product needs multi-company inside a tenant anyway, global rule tables shared by everyone, and cross-tenant platform operations. Row-level scoping handles all three with one model and keeps migrations and background jobs simple. The isolation risk is real and is addressed with RLS and tests rather than with schemas.

**Reversibility.** Hard to reverse after Phase 1. A customer that contractually requires physical isolation can be given a dedicated deployment (same code, own database) instead.

## D-002 Auth: SimpleJWT, access token in memory, refresh token in HttpOnly cookie — Accepted (signed off 2026-11-28)

Matches the requested stack. Keeping the refresh token out of `localStorage` removes the main XSS token-theft risk of SPAs. Refresh tokens rotate and are blacklisted; each refresh family is a visible, revocable session. TOTP 2FA via `django-otp`, enforced by policy for admin roles. SSO (SAML/OIDC) deferred; auth is behind a small interface so it can be added.

## D-003 Modular monolith, not microservices — Accepted

Payroll, tax, attendance and compliance share data and need transactional consistency. One Django project with strict app boundaries and an `import-linter` contract gives modularity without distributed-systems cost.

## D-004 Pure calculation engines — Accepted

`payroll/engine`, `statutory/engine`, `tax/engine` are plain Python with frozen dataclass inputs/outputs and `Decimal` maths, no Django imports (enforced by `import-linter`). Every computed line stores the rule id + version and the input snapshot so any month can be reproduced exactly.

## D-005 Field-level encryption with Fernet + HMAC blind index — Accepted

Use the `cryptography` package directly (custom `EncryptedCharField`) instead of unmaintained `django-fernet-fields` / `django-cryptography`. `MultiFernet` allows key rotation. Lookup/uniqueness on PAN and bank account through a separate HMAC-SHA256 column. Aadhaar: only last 4 digits stored by default (UIDAI storage restrictions); full value only if the client explicitly enables it.

## D-006 Tenant vs Company terminology — Accepted

"Tenant" = paying customer account; "Company" = legal employer entity with its own PAN/TAN/PF/ESI registrations. Users, roles and templates are tenant-level; payroll and compliance are company-level. The UI calls the tenant "Organisation".

## D-007 Mailpit instead of MailHog — Accepted

MailHog is no longer maintained. Mailpit is a drop-in replacement (same SMTP port 1025, web UI on 8025). The compose service is called `mail`.

## D-008 Income-tax Act, 2025 — labels in config — Accepted, items to verify

The Income-tax Act, 2025 replaces the 1961 Act for tax year 2026-27 onwards (from 1 April 2026). It renumbers sections and uses "tax year" instead of previous year / assessment year, and the TDS forms are renumbered under the new Rules.

- `TaxRegime.act`, `DeductionHead.section_label` and the names of the TDS return / certificate forms are configuration, seeded per FY. FY 2025-26 rows use 1961 labels (80C, 80D, 87A, 192, Form 16, Form 24Q); FY 2026-27 rows use the new Act's labels.
- **To verify before Phase 4/5 seeding:** the final section numbers for salary TDS, rebate, standard deduction and chapter-VI-A-equivalent deductions under the 2025 Act; the new form numbers replacing Form 16 and Form 24Q and their file-validation utility format; FY 2026-27 slabs (seed from the Finance Act in force).
- Internally the code uses stable codes (`REBATE`, `STD_DEDUCTION`, `C80C`, `TDS_SALARY_CERT`, `TDS_SALARY_RETURN`) and never section numbers.

## D-009 Labour Codes and the definition of "wages" — Accepted, items to verify

The four Labour Codes (Wages; Industrial Relations; Social Security; Occupational Safety, Health and Working Conditions) were brought into force in November 2025, with central and state rules still being notified. Impacts handled as configuration:

- **Wage definition:** components have per-statute wage flags; a `WageDefinitionRule` holds the exclusion cap (excluded components above the cap % of total remuneration are added back to wages). Companies can switch between legacy-Act and Code behaviour by effective date.
- **Gratuity:** `GratuityRule.min_years_fixed_term` supports one-year eligibility for fixed-term employees.
- **To verify:** state-specific rules (PT, LWF, Shops & Establishments) and any change to PF/ESI wage ceilings or bonus calculation ceilings under the Social Security Code rules.

All seeded statutory values are marked `verified_on = NULL` until a person checks them against the current notification, and the admin UI shows "Verify rates before production use" while any row is unverified.

## D-010 Tooling: uv for Python dependencies — Accepted

`uv` with `pyproject.toml` + `uv.lock` (fast, reproducible, manages the Python version). Lint: ruff (lint rules) + black (formatting, as requested; ruff's formatter is disabled to avoid two formatters). mypy with `django-stubs` and `djangorestframework-stubs`.

## D-011 Frontend: Tailwind v4 + shadcn/ui, types from OpenAPI — Accepted

Tailwind v4 via `@tailwindcss/vite`. shadcn/ui components are added on demand into `src/components/ui` from Phase 1. API types are generated from the drf-spectacular schema with `openapi-typescript`.

## D-012 Primary keys: bigint internal + UUID public id — Accepted

Bigint keys keep joins and indexes small for payroll-scale tables; a `public_id` UUID is the only identifier exposed via the API, so ids are not enumerable across tenants.

## D-013 Financial year and payroll period — Accepted

Payroll period = calendar month by default (configurable cut-off later). Financial/tax year April–March, stored as `fy_start_year` (2026 = FY 2026-27). Pro-rata divisor is configurable per company: calendar days (default), fixed 30, or working days.

## D-014 Effective-date overlap enforced by a trigger, not `btree_gist` — Accepted

A reusable plpgsql trigger function `prevent_effective_overlap(key_column)` rejects overlapping `[effective_from, effective_to]` ranges per key, with a per-key advisory lock against concurrent writers. It needs no contrib extension (some managed/embedded Postgres builds lack `btree_gist`). `effective_to` is the **inclusive** last day; NULL means open-ended. Used by `employees_job_history` now and by every effective-dated table later.

## D-015 Refresh endpoint CSRF defence: SameSite=Strict + custom header — Accepted

The refresh cookie is `HttpOnly; SameSite=Strict; Path=/api/v1/auth/`. Cookie-authenticated endpoints (`refresh`, `logout`) also require an `X-Refresh` header, which a cross-site form cannot send and a cross-origin `fetch` cannot send without a CORS preflight we do not allow. Replaying an already-rotated refresh token revokes the whole session (token theft detection).

## D-016 Approval steps with no resolvable approver are skipped; an empty chain auto-approves — Accepted

E.g. the top of the org has no manager. Blocking such requests forever is worse than auto-approving; the auto-approval is recorded in the request's action history and the audit log. Companies that want a fallback approver add a role step.

## D-017 Workflow approver lists are resolved at submit / step entry — Accepted

`ApprovalRequest.steps` stores the resolved approver user ids per step. Later org changes (new manager) do not silently re-route in-flight requests; an admin "reassign" action can be added if needed.

## D-018 ESS profile changes go through approval; only a whitelisted set of fields — Accepted

Employees can request changes to personal email, mobile, marital status and blood group (`ProfileChangeRequest.EDITABLE_FIELDS`). Statutory identifiers and bank details are changed by HR (and, from Phase 7, via a helpdesk ticket), because they drive payroll and compliance outputs.

## D-019 Tenant-scoped viewsets never declare a class-level `queryset` — Accepted

A class attribute like `queryset = Branch.objects.all()` is evaluated once, at import time, under whatever tenant context was active then, freezing the filter. `AuditedModelViewSet` raises `TypeError` if a subclass sets one; viewsets declare `model` and build querysets per request. (Found during Phase 1 testing.)

## D-020 UI kit: shadcn-style components written in-repo — Accepted

`src/components/ui` holds small Tailwind components in the shadcn/ui style (copied source, no runtime dependency). Native `<dialog>` and `<select>` cover Phase 1; Radix-based shadcn primitives (combobox, date picker, dropdown menu) are added through the shadcn CLI when a screen needs them.

## D-021 Employees import: lookups by code, managers must precede reports — Accepted

Branch/department/grade/cost-centre are matched by code and designation by name; unknown values fail the row rather than creating masters silently. Managers are matched by employee code and must exist or appear in an earlier row. Each row runs in its own savepoint, so good rows are kept and failed rows go to a downloadable error workbook.

## D-022 Which work date a punch belongs to — Accepted

Each work date owns punches in a fixed 24-hour window starting 6 hours before its shift start. A night shift (22:00–06:00) therefore keeps both punches on the date it started; a day shift's late-evening punch cannot leak into the next day. Shifts that end at or before their start time cross midnight.

## D-023 Day status, paid days and LOP — Accepted

Precedence: not employed (`NA`) > holiday > weekly off > full-day leave > punches (plus any half-day leave). Holidays and weekly offs are paid. Working days: full-day minutes → present (1), half-day minutes → half day (0.5 paid, 0.5 LOP), less → absent (LOP). Half-day leave combines with half-day presence. Days before joining or after leaving are neither paid nor LOP, so payroll prorates by employment days. Optional holidays are listed but never applied automatically (an employee takes them as leave). A single punch is shown as absent with "missing punch" until regularised; the ESS calendar shows today as "in progress".

## D-024 Monthly attendance lock — Accepted

Only a month that has ended can be locked. Pending leave requests and regularisations block the lock unless HR chooses "lock anyway". Locking recomputes the month, stores a per-employee summary (present, paid/unpaid leave, absent, late marks and deduction, LOP, paid days, OT minutes) and freezes the days; a database trigger rejects changes to locked days. Leave approvals, cancellations, regularisations and manual edits that touch a locked month are refused. Unlocking needs `attendance.lock` and a reason, and is refused once payroll has consumed the month (Phase 3 sets that flag); after that, corrections go through payroll arrears.

## D-025 Configuration writes require `edit` — Accepted

Employees hold `attendance.create` (to punch) and `leave.create` (to apply). Config endpoints (shifts, weekly offs, holidays, devices, leave types, leave policies) therefore map create/update/delete to `<module>.edit`, which only HR/admin roles hold. Found by tests in Phase 2.

## D-026 Break deduction only on full-day spans — Accepted

The shift break is deducted from the punch span only when the span reaches the full-day threshold. Otherwise a half-day worker who skips lunch (e.g. 09:30–14:00) would be pushed below the half-day threshold.

## D-027 Organisation master lists are readable by any company member — Accepted

Branch, department, designation, grade and cost-centre names are needed for filters and forms across modules and are not sensitive. Reads need only membership of the company; writes still need `org.*`.

## D-028 Leave balances and accrual rules — Accepted

- The ledger (`LeaveLedger`) is the source of truth; `LeaveBalance` caches totals. Every job posts with a unique reference, so accruals, year end and cancellations are idempotent.
- Leave year start month is a company setting (`leave_year_start_month`, default January). A request cannot cross leave years.
- Monthly and quarterly accruals are credited at the end of the period; yearly grants at the start of the leave year. Joiners/leavers get a share of the period, rounded to the nearest half day. `max_balance` caps credits.
- Pending requests reserve balance (available = closing − pending).
- Notice period applies only to requests starting today or later; backdated requests are limited by `allow_backdated_days` instead.
- Year end: carry forward up to the cap, encash up to the encashment cap, lapse the rest. Encashment is recorded in days here; the payout is made by payroll (Phase 3) and in full & final settlement (Phase 6).
- A Loss of Pay type ("LOP", unpaid, not balance-tracked) is created for every company.

## D-029 Late-mark deduction — Accepted

Per shift: every N late marks in a month deduct half a day (moved from paid to LOP), never more than the days actually present. The shift on the employee's last employed day of the month decides N. 0 disables it.

## D-030 Approver resolution — Accepted

Nobody approves their own request: the requester is removed from every step. Leave and regularisation default to the reporting manager, falling back to the company's HR Managers when there is no manager (top of the org). Profile changes default to HR Managers.

## D-031 Locked payroll is frozen in the database — Accepted

Triggers block changes to `payroll_run_employee` and `payroll_line` once a run is locked, paid or reversed (only `hold_released` may change). A locked (not yet paid) run is corrected by a reversal run that mirrors every line and gives back loan EMIs, claims, overtime and adjustments; paid months are corrected through arrears or adjustments in a later run.

## D-032 PDF adapter — Accepted

`apps.core.pdf.render` uses WeasyPrint when `PDF_BACKEND="weasyprint"` and falls back to stored HTML (`"html"`, used in tests and on machines without GTK).

## D-033 `min_scope` for company-level data — Accepted

Viewsets can require a minimum role scope (`min_scope="company"`). Employees hold `payroll.view` for their own payslips, which must not let them list runs or totals. Payroll admin endpoints and the attendance period list require company scope.

## D-034 Payroll calculation choices — Accepted

- CTC includes employer PF (EPF + EPS) and ESI, not EDLI or PF admin charges.
- ESI coverage is fixed for each contribution period (Apr–Sep, Oct–Mar) based on the wage at its start.
- Arrears look back up to 24 months and cover salary heads, overtime, PF and ESI; PT, LWF and TDS are not recomputed.
- Reimbursement components in a structure are not paid monthly; they are paid through approved claims.
- Overtime comes from attendance (when enabled) plus manual entries; rate = overtime wage ÷ divisor days ÷ hours per day × multiplier.
- Loans use reducing balance with the EMI rounded up; an EMI is skipped (and flagged) when net pay would go negative.
- Finance reviews runs and marks them paid; the payroll admin processes and locks.
- Bank file formats are illustrative layouts; confirm with the bank before use.
- Proration is by calendar days or a fixed divisor (company setting). The employee's state for PT/LWF is taken from their current branch.

## D-035 Income-tax rules per financial year; FY 2026-27 labels to verify — Accepted, items to verify

- Tax rules live in `apps/tax` as per-FY tables: `TaxRegime` (standard deduction, cess, rebate ceiling/maximum and marginal relief, rounding multiples, senior-citizen ages), `TaxSlab` (per age band), `TaxSurcharge`, `DeductionGroup` (shared limits such as the 80C family) and `DeductionHead` (exemption / deduction / auto, limits, senior limits, params such as the HRA percentages). Rebate fields sit on the regime rather than a separate table. Every row is versioned and carries a verification date; the admin UI shows "Verify rates before production use" until checked.
- FY 2025-26 is seeded with Finance Act 2025 values and 1961-Act labels. FY 2026-27 falls under the Income-tax Act, 2025: slabs and limits are seeded **unchanged** from FY 2025-26 and section labels read "<old section> equivalent (verify)". **To verify:** FY 2026-27 slabs and limits under the Finance Act 2026, and the new section numbers for TDS on salary, rebate, standard deduction and each deduction.
- Engine: taxable income and tax rounded to ₹10 (configurable multiples); rebate marginal relief (new regime) and surcharge marginal relief; employee PF and professional tax are filled from payroll ("auto" heads) and PF fills the 80C group before declared investments; HRA exemption is the least of HRA received, rent less a % of salary, and a metro/non-metro % of salary, with rent prorated to the months HRA was received.
- Not yet modelled: employer NPS (80CCD(2)), perquisites, income from other sources and house-property loss beyond the home-loan-interest head, LTA block-year tracking. They are heads/config to add, not engine rewrites.

## D-036 Monthly TDS and flexible benefits — Accepted

- **Projection:** taxable pay already paid this FY (locked, paid and reversed runs, so reversals net out) + go-live opening balance + this month + the current month's recurring taxable pay × remaining months (shortened by a known exit). PF and PT are projected from this month. Monthly TDS = (annual tax − TDS already deducted by this and any previous employer) ÷ months left including this one, never negative. The run computes the month twice (without, then with TDS); each run stores a `TaxComputation` with the rule versions, and the TDS line references the regime row.
- **Go-live mid-year:** an `OpeningTaxBalance` per employee holds pay and TDS from this employer before payroll ran here. Runs warn when an employee has no earlier pay recorded for the FY. Bulk import of opening balances is a follow-up; the demo seeds them.
- **Declared vs verified:** declared amounts count until the company's "verified only from" month (default January); after that, or once HR marks a declaration verified, only accepted proof amounts count. Items that need no proof keep the declared amount on verification.
- **Regime:** the employee's declaration decides; otherwise the FY's default regime (new). Employees edit while the window is open and the declaration is not verified; payroll/HR can always edit.
- **FBP:** an FBP head is a non-taxable claim category with a yearly limit. An allocation starts next month and moves (allocation ÷ months left) per month out of the structure's balancing pay head into a non-paid `FBP` head, so gross, PF/ESI wages and taxable pay drop. Claims against the category are capped by the allocation (employees without an allocation claim under the category's normal rules). Year-end settlement pays unclaimed amounts as the taxable `FBP_TAXABLE` earning in March.

## D-037 Landlord PAN and tax proofs — Accepted

Landlord PAN is stored encrypted and masked for admins (the employee sees their own). Proof files get the same type/size checks as claim bills; opening one writes an audit row.

## D-038 Compliance file layouts — Accepted, items to verify

- Portal layouts live in `apps/compliance/formats.py` with a version label stored on each filing: PF ECR 2.0 text (11 fields separated by `#~#`, whole rupees: UAN, name, gross, EPF/EPS/EDLI wages, EE share, EPS, ER share, NCP days, refunds); ESIC monthly upload (IP number, name, days, wages, reason code for zero days, last working day); PT and LWF as summary + employee workbooks; 24Q as a workbook with Deductor, Challans, Annexure I and (Q4) Annexure II sheets to key into the return-preparation utility. Layouts are file formats, not statutory numbers, so they stay in code. **To verify:** current ECR/ESIC/RPU specifications and the 24Q/Form 16 replacements under the Income-tax Act, 2025 before filing.
- Arrear PF/ESI paid in a month is included in that month's ECR/ESI file (no separate arrear ECR yet). NCP days are the month's LOP days.
- UAN, ESI IP and PAN appear in full only inside the generated files (needed by the portals). API rows show at most the last four characters; downloads write an audit row and need `compliance.export`.

## D-039 Form 16 — Accepted

- Part B is generated per employee from locked payroll and the FY's latest tax computation (HTML/PDF via the PDF adapter). Part A is uploaded as a zip of TRACES PDFs named by PAN and matched through the PAN blind index.
- Digital-signature hook: `FORM16_SIGNER` names a callable `sign(content, content_type) -> (bytes, status)`. The default leaves documents unsigned; a failing signer marks the document "failed" and keeps the unsigned copy.
- Employees see Form 16 in My tax only after payroll publishes it; publishing marks the FORM16 calendar item filed.

## D-040 Filings, revisions, calendar, bonus and gratuity — Accepted

- Every output is a `Filing` (return type, state, period, due date, totals, rows, rule versions, source runs, warnings). Regenerating an unfiled return replaces it; a filed/paid return can only be replaced by an explicit revision (new version, `revises` link, old one "superseded"); a revised 24Q carries the original token number.
- Returns need a locked payroll for every month of the period; 24Q instead warns for months with no payroll on this system (mid-year go-live) so the earlier rows can be added in the utility. Calendar periods that end before the company's first payroll run show "before go-live" rather than overdue.
- Status: generated → filed (acknowledgement no.) → paid (challans covering the amount due). TDS deposits are recorded per month with challan serial and BSR code and feed the 24Q challan sheet.
- Due dates come from `ComplianceDueDate` rules (monthly / quarterly / half-yearly / annual JSON rules, per state for PT/LWF); seeded values are unverified, especially state dates.
- **Bonus:** a month counts when the monthly bonus-wage rate is within the eligibility ceiling; the counted wage is capped at the calculation ceiling (or the company's minimum wage when higher) and pro-rated by what was earned; employees need the minimum days worked in the year. The percentage is chosen per run between the rule's minimum and maximum. Posting adds a `STAT_BONUS` one-time earning in a chosen payroll month, once.
- **Gratuity:** service counts a part year of more than the rule's months as a full year; eligibility uses actual service (fixed-term employees use the shorter period from the Code on Social Security rule). The monthly provision shows the capped liability for everyone and the change since the previous provision; payout belongs to full & final (Phase 6).

## D-041 Letter templates — Accepted

- Templates are HTML with `{{ placeholders }}` rendered by a restricted Django template engine: only `if`/`for` blocks (no load/include/extends/now), autoescaping on, and a context of plain values only (never model instances), so a template cannot reach data it was not given. Saving a template with the same type and name creates a new version; the newest active version is used and every generated letter records the version and the values it was rendered with.
- Generated letters are stored as PDF (HTML where the PDF backend is unavailable) and also filed in the employee's document vault. Defaults are seeded per company for offer, appointment, confirmation, increment, transfer, experience, relieving and F&F statement.
- The admin preview renders template HTML in a sandboxed iframe (no scripts), because templates are authored by admins.

## D-042 Recruitment and onboarding — Accepted

- Pipeline stages: applied → screening → interview → offer → hired (plus rejected/withdrawn). "Hired" is only reached by converting an accepted offer. Rejection needs a reason.
- Candidates are de-duplicated by email within a company. The public careers page lists open, public openings by the company's public id; applying needs a resume (PDF/Word, content-sniffed, 5 MB) and data-processing consent; public endpoints are throttled. Internal budget is never shown publicly.
- Interviewers are users (picked as employees with a login); they see only their interviews and the candidate's resume for them, and give one feedback each.
- Offers generate the offer letter from the salary structure breakup; the candidate accepts or declines through an unguessable link (or HR records the answer). Converting creates the employee (probation), assigns the offered salary from the joining date, starts the default onboarding checklist, files the resume and an appointment letter, and closes the opening when all positions are filled.
- Onboarding tasks have an owner (HR, IT, payroll, manager, employee) and a due date relative to joining. Employees complete their own tasks in ESS; managers complete manager tasks for their team; HR can update any task.

## D-043 Transfers — Accepted

A transfer is proposed by HR/admin (`job_history.create`) and approved by the employee's current manager and then HR; the requesting user never approves their own request. Approval writes a job-history row (event "transfer") from the effective date and issues a transfer letter. Approver resolution uses the transferred employee as the subject.

## D-044 Exit and full & final settlement — Accepted

- Employees resign in ESS (manager → HR approval); HR can record other separations (termination, retirement, end of contract, death, absconding), which are approved straight away. Notice days come from the grade override in exit settings, else the employee's notice period. Approval sets the last working day and status "notice" and creates the clearance checklist.
- Settlement (pure engine `apps/exit/engine`): notice shortfall recovery (resignations only, unless waived; monthly gross or basic ÷ a company divisor, 0 = calendar days), leave encashment of encashable balances (basic or gross ÷ divisor), gratuity via the compliance engine when eligible, optional year-to-date statutory bonus, approved but unpaid claims, loan outstanding, clearance recoveries, manual items, and final TDS: tax for the year on everything paid plus taxable settlement items, with gratuity and leave encashment exemptions (new system-only tax heads, unverified caps), less TDS already deducted. Notice recovery reduces net pay but not taxable salary.
- The last month's salary is paid by the regular payroll run (pro-rated to the leaving date); a settlement can only be approved once that month is locked and clearance is complete, and approval recomputes against final data. Marking paid closes loans, marks claims paid, posts leave encashment to the ledger, closes job history, marks the employee separated, deactivates the login and issues the F&F statement, experience and (for resignations) relieving letters.
- Not yet: asset recovery from the asset register (Phase 7 — use clearance recoveries for now); post-exit access to payslips/Form 16 for separated employees.

## D-045 Assets and exit clearance — Accepted

- Assets belong to a company, with a tag unique per company, a category (laptop, phone, ID card, monitor, other by default) and a status (in stock, assigned, in repair, lost, retired). An asset has at most one open assignment (database constraint).
- Returning an asset records its condition; "damaged" moves it to in repair, "lost" marks it lost, and either can carry a recovery amount.
- Exit link: when an exit is approved, every asset the employee holds becomes a clearance item ("Return <tag> (<name>)"). Returning the asset clears that item and copies the recovery into the clearance, so the F&F settlement picks it up through the existing clearance recoveries (D-044). An asset issued during the notice period is added to the open clearance too.
- Employees see their own assets on Home; the asset register exports to Excel.

## D-046 Policies and acknowledgement — Accepted

Policies are versioned: publishing uploads a new PDF version (content-sniffed) and notifies employees. Acknowledgement is per version, records the time and IP, and is only possible on the newest version, so a new version needs a fresh acknowledgement. HR sees who has and has not acknowledged the current version.

## D-047 Helpdesk SLA — Accepted

- Tickets are numbered per company (HD-00001). Each category may have a default assignee; otherwise the ticket waits in the unassigned queue.
- SLA targets (first response and resolution, by priority) default to low 48/120 h, medium 24/72 h, high 8/24 h and urgent 2/8 h, and are editable per company. They are **calendar hours**, and the clock does **not** pause while waiting on the employee. Business-hours SLAs and pausing are deferred; the due times are stored on the ticket, so changing settings does not move existing tickets.
- The first public staff reply sets the first-response time and moves the ticket to in progress; an employee reply on a waiting or resolved ticket reopens it. Internal notes are never shown to the employee.
- The employee closes a resolved ticket with a 1–5 satisfaction rating, or reopens it. Resolved tickets close automatically after the company's auto-close days (default 5) through a scheduled Celery task.

## D-048 Training — Accepted

Programmes are either open for sign-up or by nomination only. Sessions have a capacity that applies to sign-ups and nominations alike. Managers nominate within their team scope and HR nominates anyone. After the session starts, HR marks attendance (everyone not ticked becomes absent), and attendees can give a 1–5 rating with feedback. Mandatory programmes are flagged; compliance tracking for them is deferred to reports (Phase 8).

## D-049 Travel and expense settlement — Accepted

- A trip request goes to the reporting manager. Finance records the advance (amount, date, reference) once the trip is approved.
- After the trip, the employee adds expense lines with bills (PDF or image, content-sniffed; dates must fall within the trip) and submits the claim, which the manager and then finance approve.
- Per-day limits by grade ("*" for everyone else) are **soft**: going over a limit, or a missing bill (local conveyance excepted), shows a warning to the approvers but does not block the claim.
- Settlement goes through payroll and moves no money directly. Net = approved total − advance. A positive net becomes an approved reimbursement claim (category "TRIP", created on demand) that the next payroll run pays. A negative net becomes a RECOVERY deduction in the next open payroll month. The trip is then marked settled.

## D-050 Performance appraisal — Accepted

- Cycle: draft → goal setting → review → calibration → closed. HR moves it one step at a time, and launching creates an appraisal for every active employee with their current manager (and that manager's manager as reviewer).
- Appraisal stages: goals → goals submitted (manager approves or sends back) → self review → manager review → reviewer → completed. Goal weightages must add up to 100. The score is the weighted average of goal scores; the rating is the score rounded half-up and kept within the scale (default 1–5). The reviewer may change the manager's rating only with a comment. The employee does not see manager scores or comments until the appraisal is completed.
- Calibration: with "normalise" on, completed appraisals are ranked by score and given ratings to match the target distribution, with counts split by largest remainder; ties keep their order. HR can then adjust any final rating.
- Increments: the cycle's increment matrix maps rating → %. The new CTC is rounded to the nearest ₹100, which is a company convention, not a statute, so it is not a rule-table value. Applying revisions is only possible once the cycle is closed. It assigns the new salary from the revision date and issues an increment letter. It is idempotent: already-revised appraisals are skipped.

## D-051 Birthdays and work anniversaries — Accepted

The celebrations card shows birthdays and work anniversaries in the next N days (default 14) for active employees in the company. Birthdays show the day and month only, never the year or age. Employees can opt out with "show birthday" on their profile (default on). Anniversaries count completed years from the joining date.

## D-052 Report builder — Accepted

- Reports are a catalogue defined in code (`apps/reports/sources_*.py`), not user-written queries. The "builder" lets users pick columns and filters, run a preview, export, and save the result as a named report (private, or shared with colleagues who can run that report). This keeps every report tenant-scoped, permission-checked and testable; free-form SQL or a generic query builder over models would not be.
- The reports app reads other apps' models directly and read-only, like a selector. It never writes to them.
- Access: `report.view` plus the source permission (for example `payroll.view` for the salary register), held at **team scope or wider**. Holding a permission only for one's own record (self-service) does not open a report. Rows are limited to the employees that source permission covers, so a manager's attendance muster lists their team only. Reporting managers now hold `report.view` and `report.export`.
- Personal identifiers (bank account, UAN, ESI IP number, PAN) are masked unless the caller has `employee.view_sensitive` at company scope. Viewing or exporting them unmasked writes an audit row.
- Payroll registers use regular runs that are locked or paid. "Include processed" adds runs not yet locked. A reversed run and its reversal cancel out, so both are left out.
- Exports (Excel, PDF) run as a Celery task. The file belongs to the person who asked, and is returned through a pre-signed URL. Every export is audited. PDFs are capped at 3,000 rows; larger reports go to Excel. Previews show 500 rows; totals always cover all rows.
- Money in report JSON is a string, never a float. Excel cells hold exact decimals with Indian digit grouping.
- Headcount and attrition use each employee's current department, branch and grade, not their history. Attrition % = leavers ÷ average of opening and closing headcount, for the chosen period, not annualised.

## D-053 Dashboards, announcements and search — Accepted

- Home shows role dashboards as tabs: My day (employee), People (`employee.view`, team or company scope), Payroll and Compliance (company scope).
- The payroll dashboard uses locked and paid regular runs. It shows the last 12 months of cost, pay heads against the previous month, and the ten biggest changes in net pay.
- The compliance dashboard lists overdue returns and those due in the next 30 days. From April to June it also includes the previous financial year's annual returns.
- Announcements (policies app) have a title, a body, an optional branch, a show-from date, an optional end date and a pin. They notify employees in-app when published. Managing them needs `policy` permissions at company scope.
- Global search (Ctrl+K) covers employees in the caller's `employee.view` scope, plus candidates and helpdesk tickets for those with company-wide access to them. It needs at least two characters.

## D-054 Payroll at scale — Accepted

- Target (PROMPT.md §7): a 5,000-employee run in under 2 minutes. Measured: **14.7 s** (about 340 employees a second) on a developer laptop with local PostgreSQL. `manage.py load_test` reproduces it; see `docs/PERFORMANCE.md`.
- Run progress: a run is computed inside one database transaction, so counters written to its row are invisible until it commits. Progress (processed and total) now goes through the shared cache (Redis in production), and the run API reads it while the run is processing.
- Payslips: generation fans out into Celery tasks of 250 payslips each, so several workers render PDFs in parallel. Rendering, not computing, is the slow part of a large run.

## D-055 Hardening — Accepted

- API responses carry `Cache-Control: no-store`, a deny-all CSP with `frame-ancestors 'none'`, `nosniff` and `same-origin` referrer policy. In production the OpenAPI schema and docs need a signed-in user.
- The production web image serves the SPA through nginx with:
  - a fallback to `index.html` for client routes;
  - an `/api/` proxy;
  - a strict CSP (scripts, fonts and connections from this origin only; inline styles allowed for charts);
  - X-Frame-Options DENY, a Permissions-Policy and long caching of hashed assets.
- After sign-in, only same-site paths are followed (no `//host` or backslash tricks).
- Dependency audit:
  - zod is upgraded to 4.6.7 (memory-exhaustion advisory).
  - The React Router advisories are accepted for now, with a mitigation:
    - The server-rendering one does not apply, because the app has no SSR.
    - The open-redirect one is covered by the sign-in guard; the app never navigates to URLs taken from input.
    - Upgrading to React Router 7 is a separate piece of work.
- HSTS preload is left to the operator: it commits the whole domain to HTTPS.
- Findings and checks are listed in `docs/SECURITY_REVIEW.md`.

## D-056 End-to-end tests — Accepted

Playwright runs one journey: HR onboards an employee, then payroll assigns salary, locks attendance, runs, reviews and locks payroll, and checks the payslip, then HR records the exit and settles full & final.
- **Setup:** it uses its own database (`payrolls_e2e`), rebuilt before each run with `seed_demo --open-last-month`, which leaves the last completed month without locked attendance or payroll. It also starts its own API and Vite servers.
- **API exception:** the new joiner's attendance is entered through the attendance API, as a device or import would. Every other step goes through the UI.
- **Running against an existing app:** set `E2E_BASE_URL` to use a running app with no reset and no servers.

## D-057 Self-service sign-up — Accepted

Organisations could only be created by a platform admin through the API. Anyone setting the product up for their own company had no way in without demo data.
- **Sign-up page** (`/signup`, linked from sign-in): company legal name, your name, work email and password. The person becomes the Company Admin of a new organisation with one company.
- **Nothing is created until the email is verified.** A `SignupRequest` holds the details (password already hashed, only a SHA-256 of the link token) for `SIGNUP_LINK_TTL_HOURS` (24). Opening the link creates the organisation and signs the admin in. The link works once; the row is locked while it is used, and the stored password hash is cleared afterwards.
- **No account discovery:** signing up with an email that already has an account returns the same response; that address gets a "you already have an account" email instead of a link.
- **Switch:** `SIGNUP_ENABLED`, off by default in production settings (a single-company install does not want strangers creating organisations on its server) and on in dev. Throttled at 10 per hour per IP.
- **One code path:** sign-up, the platform admin API and the new `create_organisation` command all call `apps.core.organisations.create_organisation`, which also applies starter configuration (system pay heads and a "Standard" salary structure, general shift and weekly-off policy, Leave without pay, letter templates, onboarding checklist) inside the new tenant's context.
- **Company details screen:** the Organisation page gains a Company tab (legal name, PAN, TAN, CIN, GSTIN, address and state, PF/ESI codes, employee code prefix). The API existed; there was no screen.
- **Getting started checklist** on Home for Company Admins, computed from live data and hidden once every step is done.
- Not done: billing, plans, or a platform admin screen for suspending organisations.

## D-058 Local file storage with signed links — Accepted

The open-source MinIO server is archived and its Windows binaries are no longer downloadable (dl.min.io answers 410 Gone). Installs without Docker need another place for payslips, exports and documents.
- **`FILE_STORAGE=local`** stores files in a folder (`FILE_STORAGE_ROOT`; `backend/media` in dev, `C:\ProgramData\Payrolls\files` on a Windows server). The default stays `s3` (MinIO/S3, pre-signed URLs) for the Docker setups.
- **Links work like S3 pre-signed URLs.** `url()` returns `/api/v1/files/<token>/`, where the token is the file name signed with `SECRET_KEY` and a timestamp (`django.core.signing`, salt `payrolls.files.v1`). The API hands a link out only after its own permission checks, and it expires after `S3_SIGNED_URL_TTL` seconds (300). No session is needed to open it, so `window.open` keeps working.
- **Same origin, so content is restricted.** Files are served from the app's own domain, not a separate files domain. Only PDFs, images, plain text and HTML render in the browser. The HTML (payslip/letter fallback when WeasyPrint is missing) and plain text get `Content-Security-Policy: sandbox` with no scripts. Everything else, including SVG and JavaScript, is sent as `application/octet-stream` attachments with `nosniff`. PDFs get only `frame-ancestors 'none'`, because a stricter policy can stop Chrome's PDF viewer.
- **Benefit for small installs:** one domain, no object store to run, and backups are a folder copy.
- **Follow-up:** the Docker setups still pin 2025 MinIO images. They keep working, but get no security fixes. Moving them to `FILE_STORAGE=local` (on a volume) or another S3-compatible store is open.

## D-059 Windows installs without Docker — Accepted

Requested: one script to set up a developer PC and one to set up a production server, both on Windows without Docker.
- **Scripts:** `setup-local.bat`, `start-local.bat` and `setup-prod.bat` in the repository root are thin wrappers around `deploy/windows/*.ps1` (Windows PowerShell 5.1). Batch alone is too fragile for secrets, `.env` files and service configuration. Every script is idempotent: re-running keeps data, settings and keys, and `setup-prod.bat` after `git pull` is the update procedure.
- **Packages from winget:** Git, uv (which installs Python 3.12), Node.js LTS, PostgreSQL 16 (EDB installer, unattended, generated admin password), Memurai (Redis-compatible), Mailpit (dev) and NSSM (prod). Caddy is downloaded from caddyserver.com.
- **Production on Windows:**
  - **Web server:** waitress replaces gunicorn, which does not run on Windows. It runs through `python -m config.waitress_serve` and trusts `X-Forwarded-For`/`-Proto` from 127.0.0.1 only. Waitress drops those headers by default, which would cause a redirect loop behind Caddy.
  - **Background jobs:** the Celery worker uses `-P threads -c 4`, because Windows has no `fork()`.
  - **Services:** NSSM runs the API, worker, scheduler and Caddy as auto-start Windows services, with rotating logs in `C:\ProgramData\Payrolls\logs`.
  - **Front door:** Caddy serves `frontend/dist` and Django's static files itself and proxies `/api` and `/django-admin`, with the same security headers as the nginx image.
  - **Access and backups:** `C:\ProgramData\Payrolls` and `backend\.env` are readable only by Administrators and SYSTEM. A scheduled task runs `backup.ps1` nightly.
- **PDFs:** WeasyPrint needs Pango. The production script installs MSYS2 and `mingw-w64-x86_64-pango` and points `WEASYPRINT_DLL_DIRECTORIES` at it. If a test render fails, it sets `PDF_BACKEND=html` and says so. Dev PCs use the existing HTML fallback.
- **Redis on Windows:** Memurai Developer is free for development and testing. For production, buy a Memurai licence, or set `REDIS_URL` to a Redis server elsewhere.
- **Not verified end to end:** the installers were not run on this machine, because that would install system software. The Caddy → waitress → Django chain (prod settings, local storage, signed downloads, SPA routes, admin static files, HTTP→HTTPS redirect) was run here with the same Caddyfile on local certificates.

## D-060 Manual attendance by HR: in/out times and bulk marking — Accepted

- **In/out times entered by HR** are stored as an *approved* `RegularizationRequest` (no approval workflow, since HR is the approver), not as extra punches. That way the entered times *replace* the day's punches, including a wrong one, and the shift rules decide Present / Half day / late / overtime as for any regularisation. The day shows as `regularized`. If several approved regularisations exist for one day, the newest wins (they are loaded in id order).
- **Bulk marking** (`POST /attendance/days/bulk/`) applies `set_day_manually` to each employee/day, so every cell gets its own audit row. It is all or nothing, limited to 31 days and 5,000 cells per request, and never covers future dates or locked months. By default it skips weekly offs, holidays, leave and days outside employment, so marking "Present" for a week does not erase a Sunday or approved leave.
- **Excel/CSV import** already existed (Bulk import → Attendance, in/out times or a status); the register now links to it.
- `ErrorMessage` now lists an API error's field messages, so a form that has no input for the failing field still says what is wrong instead of only "Please correct the errors."
