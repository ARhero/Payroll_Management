# Changelog

## Manual attendance (2026-12-18)

### Added
- **Mark several employees at once.** In the attendance register, tick employees (or the whole page) and choose **Mark selected**. Pick a date range, a status and a reason. Weekly offs, holidays and leave are left alone unless you untick "Only working days" (D-060).
- **Enter in/out times** when you click a day in the register: choose **In / out times**, and the shift rules work out Present, Half day, late and overtime. The times replace that day's punches.
- **Import from Excel** button on the register, which opens Bulk import with the Attendance template selected.

### Fixed
- Forms showed only "Please correct the errors." when the problem was in a field the form does not show (for example the missing reason when overriding a register day). The actual reason is now shown, and the register dialog marks Reason as required.

### How to try it
Sign in as `admin@utkalprecision.demo`, open **Attendance register**, tick two employees and choose **Mark selected**; then click a single day and use **In / out times**.

## Windows setup without Docker (2026-12-07)

### Added
- **`setup-local.bat`** installs and sets up a developer PC: Git, uv + Python 3.12, Node.js LTS, PostgreSQL 16, Memurai (Redis), Mailpit, the database, `backend\.env`, packages, migrations and optional demo data. It then starts the app. **`start-local.bat`** starts it again later.
- **`setup-prod.bat`** installs a production server on Windows: PostgreSQL 16, Memurai, Caddy with automatic HTTPS, the PDF libraries (MSYS2 + Pango), and the API (waitress), Celery worker and scheduler as auto-start Windows services. It also adds a nightly backup task and creates your company. Re-run it after `git pull` to update (D-059). Guide: `docs/DEPLOY_WINDOWS.md`.
- **Local file storage** (`FILE_STORAGE=local`, D-058). Files are kept in a folder and downloaded through signed links that expire after `S3_SIGNED_URL_TTL`, like S3 pre-signed URLs. It is used by the Windows installs, because MinIO no longer publishes server downloads. The Docker setups are unchanged.
- `python -m config.waitress_serve`: the Windows production web server. It trusts the proxy headers from Caddy on 127.0.0.1 only.

### Fixed
- A leave test picked dates in the next leave year when run in December.

### How to try it
1. On a Windows PC, double-click `setup-local.bat` and accept the prompts. The app opens at http://localhost:5173. Emails are at http://localhost:8025.
2. Upload an employee document, then download it: the link is `/api/v1/files/...` and stops working after 5 minutes.

## Self-service sign-up (2026-12-05)

### Added
- **Create your organisation** from the sign-in page (D-057). Enter the company name, your name, email and password, and confirm the emailed link. You are signed in as Company Admin of a new, empty organisation. Off in production unless `SIGNUP_ENABLED=true`.
- **`manage.py create_organisation`** for servers with sign-up off. It prints a set-password link for the admin.
- **Company tab** on Organisation: legal name, PAN, TAN, CIN, GSTIN, registered address and state, PF and ESI codes, employee code prefix.
- **Getting started checklist** on Home for Company Admins, until the company is set up.
- New organisations start with system pay heads, a Standard salary structure, a general shift, Leave without pay, letter templates and an onboarding checklist.

### Changed
- Signing in after someone else used the same browser no longer fails with "You have no access to that company"; the remembered company is dropped.
- `EMAIL_BACKEND` can be set from the environment.

### Deployment
- **On-premises guide** (`docs/DEPLOY_ONPREM.md`) with `docker-compose.prod.yml`: Caddy for HTTPS (automatic Let's Encrypt certificates) on your domain, plus a files subdomain for downloads, gunicorn, Celery worker and beat, PostgreSQL, Redis and MinIO. Migrations and static files run on every start, and `deploy/backup.sh` makes nightly database and file backups.
- nginx in the web image keeps the proxy's `X-Forwarded-Proto`, so Django sees HTTPS behind Caddy (no redirect loop).

### How to try it
1. Open http://localhost:5173/login and choose **Create your organisation**.
2. Fill in the form. Under Docker, open the link from Mailpit (http://localhost:8025). Without Docker, run the API with `EMAIL_BACKEND=django.core.mail.backends.console.EmailBackend` and copy the link from its log.
3. You land on Home with the checklist. Start with **Add company details**.
## Phase 8 — Reports, dashboards, hardening (2026-11-30)

### Added
- **Report builder** (D-052): 15 reports with filters, a column picker, a 500-row preview with totals, Excel/PDF export in the background, and saved reports (private or shared). Personal identifiers are masked unless you hold `view_sensitive`, and unmasked access is audited. Rows follow your scope.
  - Payroll: salary register (one column per pay head), bank statement, CTC (optional breakup), loan outstanding.
  - Statutory: PF, ESI, professional tax and LWF registers.
  - Tax: TDS projection.
  - Time: attendance muster (day by day), leave register.
  - People: headcount, attrition, mandatory training.
  - Assets: asset register.
- **Role dashboards on Home** (D-053):
  - My day: announcements, latest payslip, leave balances, policies to acknowledge, requests awaiting approval.
  - People: headcount trend, joiners and leavers, attrition, departments, confirmations due, approvals, helpdesk.
  - Payroll: 12-month cost, pay heads against last month, biggest changes in net pay, current run.
  - Compliance: overdue returns and those due in the next 30 days.
- **Announcements**: company-wide or per branch, with dates and pinning; employees are notified.
- **Global search** (Ctrl+K): people in your scope, candidates and helpdesk tickets.
- **Load test**: `manage.py load_test --employees 5000` (results in `docs/PERFORMANCE.md`).
- **End-to-end test** (Playwright): onboard → assign salary → lock attendance → run, review and lock payroll → payslip → exit with full & final settlement (D-056). `seed_demo --open-last-month` leaves the last completed month open for it.
- **Security review** (`docs/SECURITY_REVIEW.md`) and an automated sweep over every API endpoint for anonymous access, cross-tenant leaks and employee-to-employee leaks.

### Changed
- Payroll runs publish live progress through the cache, so the progress bar moves while a run is computed (it only updated at the end before). Payslips are generated in parallel chunks of 250 (D-054).
- Fixed a race in "Process": the endpoint queued the task before marking the run as processing, so a fast worker's result could be overwritten and the run left showing "processing". Found by the end-to-end test.
- Security headers on API responses (no-store, CSP, nosniff). The production web image now has an nginx config with CSP, SPA routing and an `/api` proxy. In production the API schema needs a signed-in user. Sign-in redirects only to same-site paths. zod is upgraded to 4.6.7 (D-055).
- Reporting managers can run and export reports for their team.
- OpenAPI: no more operationId collisions (exits, Form 16, payslips, declarations).

### Tests
- **Backend:** 461 tests, including:
  - reports: catalogue by permission, totals against payroll, masking and audit, filter validation, team scope, headcount and attrition, CTC/TDS/loans, Excel and PDF exports, saved reports, cross-tenant isolation;
  - people reports, dashboards, announcements and search;
  - live progress and chunked payslips;
  - the endpoint security sweep.
- **Frontend:** 42 tests (new: report cells and filters, report page run, safe redirect).
- **End-to-end:** 1 Playwright journey (`npm run e2e`), passing (onboard to F&F in about 15 s after seeding).
- **Load:** 5,000-employee run in 14.7 s (target under 2 minutes).

### How to try it
```
docker compose up --build
docker compose exec api uv run python manage.py seed_demo
```
- **Payroll Admin:** Home → Payroll tab for the cost chart and pay-head changes. Workplace → Reports → Salary register for last month: tick columns, Run, then Excel or PDF; the file appears under My exports. Save it as a report.
- **HR Manager:** People tab; Reports → Attrition and Headcount; Announcements → publish one, then sign in as the **Employee** to see it on Home (My day). Press Ctrl+K and search for a colleague.
- **Reporting Manager:** Reports → Attendance muster lists only their team.

To run the end-to-end test (needs PostgreSQL on localhost:5432; creates and resets `payrolls_e2e`):
```
cd frontend && npx playwright install chromium && npm run e2e
```
To repeat the load test:
```
cd backend && uv run python manage.py load_test --employees 5000 --month 2026-09
```

### Not yet
- React Router 7 upgrade (clears the remaining moderate advisories).
- Scheduled report delivery by email.
- Report history (headcount by past department) from job history.

## Phase 7 — Workplace: performance, training, travel, assets, helpdesk, policies (2026-11-30)

### Added
- **Assets**: register with categories, issue and return with condition and recovery, status changes, Excel export; assets held become exit clearance items and returning them clears the item with any recovery (D-045). Employees see their assets on Home.
- **Policies**: versioned PDF policies, publish with notification, per-version acknowledgement with IP, acknowledgement report (D-046).
- **Helpdesk**: tickets with categories and default assignees, priorities and SLA targets, public replies and internal notes, attachments, assignment, status changes, breach flags, satisfaction rating on close, reopen, and auto-close of resolved tickets by a scheduled task (D-047).
- **Training**: programmes (sign-up or nomination), sessions with capacity, manager/HR nominations, attendance, feedback (D-048).
- **Travel & expenses**: trip requests with manager approval, advances recorded by finance, expense lines with bills and soft per-day limits, claim approval by manager and finance, and settlement through payroll as a reimbursement or a recovery (D-049).
- **Performance**: appraisal cycles, weighted goals, self, manager and reviewer reviews, a pure engine for scoring, normalisation to a target distribution and increments, calibration, salary revision proposals, and applying revisions with increment letters (D-050).
- **Celebrations**: birthdays (no year shown, opt-out) and work anniversaries on Home (D-051).
- **Screens**: Workplace menu (Appraisal cycles and cycle detail, Training, Travel, Helpdesk queue and ticket, Assets, Policies); ESS pages Performance (mine/team), appraisal detail by role, My training, My travel, Helpdesk, Policies; Home cards for celebrations and assets.
- `seed_demo`: 40 laptops issued and spare monitors, four policies about 60% acknowledged, six helpdesk tickets in mixed states, three training sessions (one past with attendance), three trips (pending; approved with advance; claim waiting for finance), and an appraisal cycle in review (30 with approved goals, 12 self-reviewed).

### Changed
- Roles: employees can view their assets and sign up for training; managers nominate their team for training and see team appraisals; finance views and approves travel.
- Import-linter purity contracts now also cover the performance engine.
- `CardHeader` takes an optional description.

### Tests
- Backend: performance engine (weights, weighted score, rating bounds, largest-remainder targets, normalisation ties, increments, ₹100 rounding), and integration tests for assets and exit clearance, policy versions and acknowledgement, helpdesk SLA/notes/CSAT/auto-close, training capacity and attendance, travel claim net payout and recovery through payroll, appraisal to salary revision, normalisation, celebrations privacy, permissions and tenant isolation.
- Frontend: 38 tests (new: SLA badges, goal weightage validation, My training).

### How to try it
```
docker compose up --build
docker compose exec api uv run python manage.py seed_demo
```
Sign in as the **HR Manager**: Workplace → Appraisal cycles → open the cycle, check the distribution and increment matrix, move it to Calibration, Normalise, then Closed and Apply revisions. Helpdesk → reply to a ticket, add an internal note, resolve it. Assets → issue a monitor. Policies → publish a new version. Sign in as the **Employee**: Performance (self review), Helpdesk (raise a ticket, rate a resolved one), Policies (acknowledge), My training (sign up), My travel (request a trip). Sign in as the **Reporting Manager** for team appraisals and Approvals (trip requests and claims), and as **Finance** for Travel → record an advance and Approvals → approve the waiting claim; it is paid in the next payroll run.

### Not yet
- Business-hours SLAs and pausing the clock while waiting on the employee.
- Mandatory-training compliance and other cross-module reports (Phase 8).

## Phase 6 — Lifecycle: recruitment, onboarding, transfers, exits, letters (2026-11-30)

### Added
- **Letters**: versioned templates with placeholders (restricted engine, sandboxed preview), defaults for offer, appointment, confirmation, increment, transfer, experience, relieving and F&F statement; generated letters filed in the employee's documents (D-041).
- **Recruitment**: openings, public careers page with applications (resume + consent), pipeline board with drag-and-drop stages, interviews with notifications and interviewer feedback, offers with letter and candidate accept/decline link, conversion of an accepted offer into an employee with salary, onboarding checklist, resume and appointment letter (D-042).
- **Onboarding**: checklist templates; tasks for HR, IT, payroll, manager and employee; employee checklist on Home.
- **Transfers**: approval by the current manager and HR, then a job-history change and transfer letter (D-043).
- **Exits**: ESS resignation and withdrawal, HR-recorded separations, clearance with recoveries, full & final settlement (notice recovery, leave encashment, gratuity, bonus, claims, loans, manual items, final TDS with gratuity/leave-encashment exemptions), approval gated on clearance and locked final payroll, payment closing loans/claims/leave and issuing F&F, experience and relieving letters (D-044).
- **Screens**: Recruitment, pipeline and candidate detail, My interviews, Careers and Offer pages (public), Onboarding, Transfers, Exits and exit detail, Resignation (ESS), Letters.
- `seed_demo`: three openings per company with candidates across stages, interviews and feedback, a sent offer, a converted joiner in onboarding, a transfer awaiting approval, a resignation awaiting approval and an approved exit with a draft settlement.

### Changed
- Roles: employees can resign and complete their own onboarding tasks; managers see team exits and onboarding; finance can approve settlements. `EffectivePermissions.at_least(code, scope)` added.
- Import-linter purity contracts now also cover the compliance and exit engines.
- Tax: system-only exemption heads for gratuity and leave encashment (hidden from declarations).

### Tests
- Backend: 406 tests; exit engine 100%, calculation engines 98%.
- Integration: restricted templates and versions, careers page and public apply, pipeline rules, interviews and feedback, offer send/accept/convert, onboarding by owner, transfers approve/reject, resignation → approval → clearance → settlement → payment side effects, terminations, final TDS, permissions and tenant isolation.
- Frontend: 34 tests.
- Clicked through in the browser: pipeline board, candidate detail and scheduling an interview, exit with draft settlement, template editor preview, careers page.

### How to try it
```
docker compose up --build
docker compose exec api uv run python manage.py seed_demo
```
Sign in as the **HR Manager**: Recruitment → open an opening, drag a candidate, schedule an interview, make and send an offer; open the careers link shown at the top of Recruitment in a private window. Exits → open the approved exit, clear the checklist, Calculate, Approve, Mark paid. Letters → edit a template and watch the preview. Sign in as the **Reporting Manager** for My interviews, Approvals (resignation and transfer) and Onboarding; as the **Employee** for Resignation.

### Not yet
- Asset recovery from an asset register (Phase 7); access for separated employees to past payslips/Form 16.
- Verify the gratuity/leave-encashment exemption caps (seeded unverified).

## Phase 5 — Compliance (2026-11-30)

### Added
- **Rule tables** (statutory app, effective-dated, unverified): gratuity (years, 15/26 style formula, cap, round-up, fixed-term years), statutory bonus (eligibility and calculation ceilings, minimum and maximum %, minimum days), compliance due dates for PF, ESI, TDS deposits, 24Q, Form 16, bonus and state PT/LWF.
- **Pure compliance engine** (`apps/compliance/engine`): due-date calendar for monthly, quarterly, half-yearly and annual returns; bonus; gratuity and length of service.
- **Returns from locked payroll**: PF ECR text file with A/c 1/2/10/21 challan split; ESI monthly upload; PT per state with slab summary; LWF per state and period; TDS deposits with challan and BSR; quarterly 24Q workbook (Annexure II in Q4); revised returns with the original token number; acknowledgement and challan tracking (generated → filed → paid).
- **Registers**: statutory bonus register with "pay through payroll" (STAT_BONUS), monthly gratuity provision with the change since last month.
- **Form 16**: Part B PDF per employee from payroll and the final tax computation, Part A zip upload matched by PAN, digital-signature hook, publish to ESS (My tax → Form 16).
- **Compliance calendar** per FY with due dates, status (not due / due / overdue / generated / filed / paid / before go-live) and amounts; only the company's branch states for PT/LWF.
- **Screens**: Payroll → Compliance (calendar, filings with detail/download/file/challan/revise, bonus and gratuity, Form 16, settings); Django admin for the new rules with the verification banner.
- `seed_demo`: TAN/PF/ESI codes, PT registrations and ESI IP numbers; PF, ESI and PT returns for August–October (August and September filed and paid), TDS deposits, a filed Q2 24Q and an October gratuity provision.

### Changed
- Payroll system head `STAT_BONUS`; internal callers may post system pay heads as adjustments.
- Payroll, tax and compliance settings serializers renamed so the OpenAPI schema no longer merges them.

### Tests
- Backend: 377 tests; compliance engine 100%, all calculation engines 98% (calendar edge cases, last-day and override rules, bonus ceilings/minimum wage/eligibility/days, gratuity rounding, fixed term, cap).
- Integration: ECR content against payroll, missing UAN, ESI/PT totals, period locking, TDS deposits, 24Q sheets, filing and revision, challans and paid status, bonus register and posting, gratuity change, calendar statuses, Form 16 generation/Part A/publish/ESS, signer hook, permissions and tenant isolation.
- Frontend: 32 tests.
- Clicked through in the browser: calendar, PF ECR reconciliation and marking it filed, Form 16 generation.

### How to try it
```
docker compose up --build
docker compose exec api uv run python manage.py seed_demo
```
Sign in as the **Payroll Admin** → Compliance. On the calendar, open October's EPF ECR (download the text file, mark it filed, add a challan) and generate any open return. Filings → open the Q2 24Q and "Generate revised return". Bonus & gratuity → generate a bonus register (8.33%) and pay it through payroll. Form 16 → Generate Part B, then Publish; the **Employee** sees it under My tax → Form 16.

### Not yet
- Verify due dates (especially state PT/LWF), the bonus/gratuity rules and the portal layouts before filing (D-038).
- Separate arrear ECR; ESI/PF return acknowledgements by API; e-filing integrations.
- Gratuity payout and final TDS come with full & final settlement (Phase 6).

## Phase 4 — Income tax, declarations, TDS, FBP (2026-11-30)

### Added
- **Tax rules per financial year** (`apps/tax`): regimes with slabs by age band, rebate and surcharge with marginal relief, cess, standard deduction; deduction groups and heads (HRA, LTA, 80C family with PF, 80CCD(1B), 80D self/parents with senior limits, 80E, 80G, 80TTA, home-loan interest, professional tax). FY 2025-26 and FY 2026-27 seeded, all unverified (D-035).
- **Pure tax engine** (`apps/tax/engine`): projection, exemptions, deductions with limits and group caps, rebate/surcharge relief, cess, ₹10 rounding, monthly TDS spread, old vs new comparison.
- **TDS in payroll runs**: every run computes monthly TDS from year-to-date pay, opening balances, the current month and the projection, and stores a tax computation with rule versions (D-036). Runs warn when earlier months of the FY are missing.
- **Declarations and proofs**: regime choice, investments, rent with metro flag and landlord details, previous-employer income and TDS; declaration and proof windows; proof upload, partial acceptance or rejection with a reason, verification.
- **ESS**: My tax (declaration, proofs, old vs new regime calculator with what-if amounts, flexible benefits). The run breakdown shows each employee's annual tax, TDS so far and this month's TDS.
- **Flexible benefits**: FBP heads on claim categories, employee allocation during a window (from next month, out of the balancing allowance), claim cap, year-end settlement of unclaimed amounts as taxable pay.
- **Admin**: Income tax page (declarations with a pending-proof filter and review, windows, FBP heads and settlement, rules with the verification banner); Django admin for tax rules.
- `seed_demo`: opening balances for April–July, 60 declarations in Kalinga Tech and 40 in Utkal Precision (about a third old regime with 80C/80D/HRA/home loan), proofs accepted or pending, verified declarations, FBP heads and allocations, TDS in the August–October runs.

### Changed
- New payroll system heads `FBP` and `FBP_TAXABLE`; Basic and HRA carry tax heads for the HRA exemption.
- Reimbursement claims on an FBP category are capped by the employee's allocation.

### Tests
- Backend: 334 tests; tax engine coverage 97% (table-driven: rebate edge and marginal relief, old-regime rebate edge, age bands, 80C group with PF, senior 80D, surcharge relief, HRA cases including part year, monthly spread with a previous employer, overpaid TDS).
- Integration: TDS with rule versions, regime change, year-to-date and opening balance, reversal netting, declaration → proofs → review → verify, windows, projection and what-if, FBP split, claim cap and settlement, permissions and cross-tenant isolation.
- Frontend: 30 tests.
- Clicked through in the browser: employee declaration and regime calculator with what-if; payroll admin reviews proofs (partial acceptance) and sees TDS in the run breakdown.

### How to try it
```
docker compose up --build
docker compose exec api uv run python manage.py seed_demo
```
Sign in as the **Employee**: My tax → Declaration, then "Old vs new regime" and type amounts on the right. Sign in as the **Payroll Admin**: Income tax → tick "Proofs waiting for review", open a declaration, accept or reject proofs and mark it verified; Payroll runs → October → click an employee to see the tax summary.

### Not yet
- Verify FY 2026-27 slabs and the Income-tax Act, 2025 section labels before production (D-035).
- Bulk import of opening tax balances; employer NPS, perquisites and other income heads.
- 24Q and Form 16 come in Phase 5.

## Phase 3 — Payroll core (2026-11-30)

### Added
- **Statutory rule tables** (effective-dated, versioned, verification flag): PF, ESI, PT (MH, KA, WB, OD, TN), LWF (MH, KA, WB, TN, DL, HR, OD), Labour Code wage definition. All seeded rows are marked *unverified* until checked against official notifications.
- **Pay heads and structures**: system and custom heads with wage flags, structures with fixed / % of CTC / % of head / formula / balancing rows, live breakup preview.
- **Pure payroll engine** (`apps/payroll/engine`): proration, mid-month revisions, overtime, one-time items, PF/ESI/PT/LWF, arrears, loan EMIs, net-pay rounding; every statutory line stores its rule id + version.
- **Run lifecycle**: draft → process (Celery, live progress) → review → lock (payslips) → paid; reversal of locked runs; salary holds and release; variance against last month; salary register (Excel); bank transfer files.
- **Inputs**: one-time pay/deductions, overtime, reimbursement claims (manager → finance approval, bills, monthly limits), loans and salary advances (approval, disbursal, schedule, prepay, foreclose, skip EMI).
- **Screens**: Payroll runs and run detail, Payroll inputs, Payroll setup (settings, pay heads, structures, claim categories, statutory rules), employee Salary tab, ESS My pay (payslips, salary, claims, loans).
- `seed_demo`: salaries for every employee, loans, claims, incentives, a Diwali bonus, back-dated revisions (arrears) and three months of runs (Aug–Sep paid, Oct locked).

### Tests
- Backend: 295 tests, 96.9% calculation coverage. Frontend: 28 tests.
- Clicked through in the browser: runs list and detail, employee breakdown, structure editor preview, statutory rules, loans, salary revision preview, ESS My pay.

### How to try it
```
docker compose up --build
docker compose exec api uv run python manage.py seed_demo
```
Sign in as the **Payroll Admin**: Payroll runs → October 2026 (breakdown, register, bank file), Payroll setup, Payroll inputs. Create a November run after locking November attendance. Sign in as **Finance** to approve the pending claim/advance and mark October paid. Sign in as the **Employee**: My pay.

### Not yet
- TDS is zero until Phase 4. Statutory rule rows need verification by a platform admin.
- Docker Compose was not run on the build machine; locally payslip files live in in-memory storage, so payslip links only open under Docker/MinIO.


## Phase 2 — Attendance, shifts, holidays, leave (2026-11-30)

### Added
- **Shifts and weekly offs**: shifts with grace, half/full-day thresholds, break, late-mark deduction, overtime, night shifts across midnight; weekly-off policies such as "Sundays + 2nd/4th Saturdays"; effective-dated shift assignment (bulk).
- **Holidays**: yearly calendars for all branches or for specific branches (state holidays).
- **Punches**: biometric device API with per-device keys (shown once, rotatable), ESS punch in/out, Excel/CSV import (times or status). Days are computed in bulk by a pure engine (`apps/attendance/engine`), recalculated when punches, leave or regularisations change, and hourly by a scheduled job.
- **Regularisation**: employees correct a day (in/out times + reason); the manager approves; the day is recalculated.
- **HR overrides**: set a day manually with a reason (audited), or return it to automatic.
- **Monthly lock**: lock an ended month, see per-employee payroll summaries (paid days, LOP, late deduction, OT), unlock with a reason until payroll uses it.
- **Leave**: leave types and effective-dated policies (accrual monthly/quarterly/yearly, caps, carry forward, encashment, sandwich rule, probation, gender, employment type, notice, backdating, negative balance), ledger-backed balances, half-day sessions, live preview of days and rule checks, apply → manager approval → attendance marked, cancel (returns days), accrual and year-end jobs, manual adjustments, opening-balance import.
- **Screens**: My attendance (calendar, punch, regularise), My leave (balances, apply with preview, requests, holidays), Attendance register (monthly muster with HR edit), Team leave, Attendance lock, Time & attendance settings, Leave settings.
- `seed_demo` now adds shifts (incl. a night shift), weekly offs, 2026 national and state holidays, five leave types, accruals for the year, ~4 months of punches with lates/absences/half days/missed punches, approved and pending leave, pending regularisations, and locks every completed month.

### Changed
- Approvals: requesters never approve their own requests; a step with no approver can fall back to a role (D-030).
- Organisation master lists are readable by every company member (D-027).
- Dialogs: fixed centring and background (Tailwind reset had removed them).

### Fixed during this phase
- Employees could create leave types/shifts because config writes used the `create` permission employees hold (D-025).
- Backdated leave failed the notice-period rule.
- Half-day workers who skipped lunch were marked absent (D-026).

### Tests
- Backend: 193 tests (93 calculation tests: attendance engine 100%, leave engine 98% coverage; plus devices, processing, night shifts, regularisation, locks and the DB guard, register scope, imports, accruals, apply/approve/cancel, sandwich rule, year end, tenant isolation).
- Frontend: 25 tests (calendar layout, leave preview with rule errors, formatters).
- Clicked through in the browser against PostgreSQL: employee punches in, regularises an absent day and applies for earned leave (sandwich + notice rule shown live); manager approves both from Approvals and sees the change in the team register; HR views the locked month's payroll summary and the settings screens.

### How to try it
```
docker compose up --build
docker compose exec api uv run python manage.py seed_demo
```
`seed_demo` also upgrades an organisation created by Phase 1. Sign in as the **Employee** login: My attendance (punch in, click an absent day → Regularise) and My leave (apply). Sign in as the **Reporting Manager**: Approvals, Attendance register, Team leave. Sign in as the **HR Manager**: Attendance lock (October is locked; see the summary), Time & attendance and Leave settings (Jobs → run an accrual).

### Not yet
- Payroll consumes the locked summaries in Phase 3; leave encashment payouts come with payroll and full & final.
- Holiday dates in the demo are illustrative: verify against official state lists.
- Docker Compose was not run on the build machine (no Docker there); backend tests ran against a local PostgreSQL 16.


## Phase 1 — Platform, organisation and employee master (2026-11-28)

### Added
- **Tenancy**: `Tenant` (customer organisation) → `Company` (legal employer). Request/task context, tenant-filtered default manager, `X-Company-Id` company switching validated against role assignments.
- **Auth**: email login with account lockout, optional TOTP two-factor, short-lived access token + rotating HttpOnly refresh cookie with replay detection, signed-in device list with revoke, password change and reset by email.
- **RBAC**: permission catalogue (module × action, all phases), 7 seeded system roles, role assignments scoped to company / branch / department / team (reporting tree) / own. `/auth/me/` returns effective permissions; the UI hides what you cannot do and the API enforces it.
- **Audit log**: append-only (model guard + database trigger), before/after diffs, actor, IP, request id; unmasked PII views and downloads are logged.
- **PII**: encrypted PAN / UAN / ESI IP / bank account numbers with blind indexes; masked in every response; explicit "reveal" endpoint.
- **Workflows**: configurable multi-step approvals (reporting manager, skip-level, role, user), inbox, approve/reject with comments, cancel; module handlers. First user: ESS profile-change requests.
- **Notifications**: in-app + email (Celery), unread counter.
- **Bulk import**: Excel/CSV template download, per-row validation in savepoints, error-report workbook. Employee importer.
- **Org setup**: companies, branches (with state), departments (tree), designations, grades, cost centres; all 36 states/UTs seeded.
- **Employee master**: personal, job and statutory flags; effective-dated job history (transfer, promotion, manager change …) with a DB overlap guard and future-dated changes applied by a scheduled job; addresses, emergency contacts, education, experience, family/nominations, bank accounts, documents (type + content sniffing, signed download URLs, verification).
- **Org chart**: flat API + interactive tree with search, expand/collapse, PNG export.
- **ESS**: unique login per employee (invite link), My profile (personal, masked IDs, job history, documents), change requests with status.
- **Frontend**: login / forgot / reset password, app shell with permission-based navigation and company switcher, employees list/create/detail, organisation masters, org chart, bulk import, approvals, notifications, users & roles, audit log, security settings (password, 2FA with QR, sessions). ESS works on phone-sized screens.
- `seed_demo`: 2 companies, 3 branches (Odisha, Maharashtra, Karnataka), 6 departments, 150 employees with a reporting tree, bank accounts, and logins for every role.

### Tests
- Backend: 90 tests (auth flows, two-tenant isolation, RBAC scopes, audit immutability, encryption, workflows, employees, imports, seed). Coverage 89%.
- Frontend: 20 tests (API client refresh/retry and error envelope, auth flow incl. 2FA prompt, permission-based navigation, formatters, org-chart tree).
- Clicked through in a real browser against PostgreSQL: HR sign-in → employees → reveal IDs → org chart; employee on a phone-sized screen → request a change; HR approves; the audit log shows each step.

### How to try it
```
docker compose up --build
docker compose exec api uv run python manage.py seed_demo
```
Open http://localhost:5173 and sign in with any login printed by `seed_demo` (all share the printed demo password). Try: Employees → open someone → Bank & IDs → Reveal; record a transfer under Job history; Bulk import → download the template; sign in as the Employee → My profile → Request a change, then approve it as the HR Manager under Approvals; check the Audit log.

### Not yet
- PostgreSQL row-level security policies (Phase 8, per D-001). TOTP is optional for every role; an enforcement policy for admin roles comes later.
- Docker Compose was not run on the build machine (no Docker there); backend tests ran against a local PostgreSQL 16.


## Phase 0 — Foundations (2026-11-28)

### Added
- `docs/ARCHITECTURE.md`, `docs/DATA_MODEL.md` (Mermaid ERDs for all domains), `docs/DECISIONS.md` (D-001 … D-013), `CLAUDE.md`, `docs/PROMPT.md` (product brief).
- Backend: Django 5.2 + DRF project (`backend/config`, settings `dev` / `test` / `prod`), Celery app, 20 empty apps under `backend/apps/`, custom `core.User` (email login, created now because it cannot be swapped later), `/api/v1/health/`, OpenAPI at `/api/v1/schema/` and `/api/v1/docs/`.
- `apps.core.money`: Decimal-only rounding modes and pro-rata helper, with tests.
- Empty pure-engine packages `payroll/engine`, `statutory/engine`, `tax/engine`, guarded by `import-linter` contracts (no Django imports).
- Frontend: React 18 + TypeScript + Vite + Tailwind v4 + TanStack Query + React Router; `src/lib/format.ts` (₹ lakh/crore, DD-MM-YYYY, IST, FY labels) with tests; home page showing API health.
- Docker Compose: `api`, `worker`, `beat`, `web`, `db` (Postgres 16), `redis`, `minio` (+ bucket init), `mail` (Mailpit).
- GitHub Actions CI (ruff, black, mypy, import-linter, migration check, pytest on Postgres, calc coverage gate; eslint, prettier, tsc, vitest, build) and pre-commit hooks.

### How to try it
- `docker compose up --build`, open http://localhost:5173 (shows "API ok, database ok") and http://localhost:8000/api/v1/docs/.
- Without Docker: `cd backend && uv run pytest`; `cd frontend && npm test`.
