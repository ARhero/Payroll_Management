# Architecture

Multi-company HRMS, Payroll, Statutory Compliance and Employee Self-Service platform for Indian employers.

The product spec is in [PROMPT.md](PROMPT.md). Decisions and their reasons are in [DECISIONS.md](DECISIONS.md). The entity model is in [DATA_MODEL.md](DATA_MODEL.md).

---

## 1. System overview

```mermaid
flowchart LR
    subgraph Browser
        WEB[React SPA<br/>Admin + ESS]
        CAREERS[Public careers page]
    end
    BIO[Biometric devices] -->|API key| API
    WEB -->|JWT, /api/v1| API
    CAREERS -->|public endpoints| API

    subgraph Backend
        API[Django + DRF<br/>gunicorn]
        WORKER[Celery workers<br/>payroll, imports, PDFs, mail]
        BEAT[Celery beat<br/>accruals, reminders, calendar]
    end

    API --> DB[(PostgreSQL 16)]
    WORKER --> DB
    API --> REDIS[(Redis<br/>broker + cache)]
    WORKER --> REDIS
    BEAT --> REDIS
    API --> S3[(S3 / MinIO<br/>documents, payslips)]
    WORKER --> S3
    WORKER --> MAIL[SMTP<br/>Mailpit locally]
```

One deployable backend (a modular monolith) and one SPA. There are no microservices: payroll, tax and compliance read the same employee, attendance and salary data inside one transaction boundary, and splitting them would add consistency problems without any scaling benefit at the target size (thousands of employees per company, not millions).

| Process | Role |
|---|---|
| `api` | Django + DRF behind gunicorn. Stateless; scale horizontally. |
| `worker` | Celery. Queues: `default`, `payroll` (CPU heavy, isolated), `reports`, `mail`. |
| `beat` | Celery beat with a DB-backed schedule (`django-celery-beat`). Leave accruals, year-end jobs, compliance reminders, SLA timers. |
| `db` | PostgreSQL 16. Single database, shared schema, row-level tenancy (see §3). |
| `redis` | Celery broker, result backend, cache, login rate-limit counters. |
| `minio` | S3-compatible object store for every uploaded and generated file. |
| `mail` | Mailpit locally; any SMTP/SES provider in production. |

---

## 2. Backend layering

Each Django app under `backend/apps/` follows the same layers. Dependencies point downwards only.

```
api/          serializers, viewsets, permissions, filters        (HTTP only)
services/     use-cases: run_payroll(), approve_leave(), ...       (transactions, side effects, audit)
selectors/    read queries returning querysets / DTOs              (tenant-scoped, no writes)
models.py     Django models, constraints, managers                 (persistence)
engine/       pure calculation code (payroll, statutory, tax)      (no Django, no I/O)
tasks.py      Celery entry points; thin wrappers over services
```

Rules:

- Views never contain business logic. They validate input, call one service, serialize the result.
- Services own transactions (`transaction.atomic`), write the audit log, and emit domain events.
- **Calculation code is pure.** `apps/payroll/engine/`, `apps/statutory/engine/` and `apps/tax/engine/` take frozen dataclasses (employee snapshot, salary snapshot, attendance summary, rule snapshot) and return frozen dataclasses. They import nothing from Django. This is enforced by an `import-linter` contract in CI. That makes them fast to unit test, deterministic, and replayable from stored inputs.
- Cross-app calls go through the other app's `services` / `selectors`, never its models' internals.

### Domain events

Services publish in-process events after commit (`transaction.on_commit`), e.g. `employee.joined`, `leave.approved`, `payroll.locked`, `exit.initiated`. Subscribers (notifications, onboarding checklist, F&F creation, ledger sync) are registered in each app's `AppConfig.ready()`. Anything slow is handed to Celery. This keeps modules loosely coupled without a message bus.

---

## 3. Multi-tenancy

**Model: shared database, shared schema, row-level scoping.** See D-001 in DECISIONS.md for the comparison with schema-per-tenant.

Two levels:

- **Tenant** — the paying customer account (a client group). Owns users, roles, workflows, templates and settings.
- **Company** — a legal employer entity inside a tenant (its own PAN, TAN, PF establishment code, ESI code, PT registrations). A tenant usually has one company and sometimes several. Payroll, compliance and statutory registration are per company.

Every tenant-owned table carries `tenant_id` (and `company_id` where the data belongs to one legal entity). Enforcement is layered:

1. **Request context.** Middleware resolves the user's tenant from the JWT and the active company from the `X-Company-Id` header (validated against the user's role assignments) into a context variable.
2. **Default manager.** `TenantScopedModel.objects` filters by the current tenant automatically. Unscoped access requires the explicit `Model.all_tenants` manager, and that name is grep-able in review.
3. **Permission scope.** RBAC narrows further to company / branch / department / team / own (see §5).
4. **PostgreSQL Row-Level Security (defence in depth, Phase 8).** Policies on tenant tables compare `tenant_id` with `current_setting('app.tenant_id')`, set per transaction. A forgotten filter then returns nothing instead of another customer's payroll.
5. **Tests.** A shared pytest fixture creates two tenants; every API test module includes a "cannot see the other tenant" case.

Celery tasks carry `tenant_id` explicitly and set the same context before running.

Global (non-tenant) data: statutory rule tables, Indian states, banks/IFSC, platform settings. Only Super Admin edits them. A tenant may add **overrides** (e.g. a company that pays PF on actual wages) that live in tenant-scoped config, never by editing the global rule rows.

---

## 4. Authentication

- Email (or employee code) + password. `argon2` password hashing, configurable password policy, login rate limiting per IP and per account (Redis), lockout after repeated failures.
- **SimpleJWT**: short-lived access token (10 min) kept in memory by the SPA; rotating refresh token (7 days) in an `HttpOnly; Secure; SameSite=Strict` cookie scoped to `/api/v1/auth/`. Refresh tokens are blacklisted on rotation and logout. The refresh endpoint requires a CSRF token because it is cookie-authenticated.
- Each refresh token family is a **session row** (device, IP, user agent, last seen). Users see and revoke their sessions; admins can revoke all sessions for a user.
- **TOTP 2FA** (`django-otp`), required by policy for Super Admin, Company Admin and Payroll Admin; optional for others.
- Biometric devices authenticate with a per-device API key (hashed at rest, rotatable, IP allow-list optional).
- SSO (SAML/OIDC) is not in scope now; the auth layer keeps a provider interface so it can be added later.

---

## 5. Authorization (RBAC)

```
Permission  = (module, action)            e.g. ("payroll", "approve")
Role        = named set of permissions    seeded system roles + tenant custom roles
RoleAssignment = user × role × scope      scope = company | branch | department | team | own
```

- Actions: `view`, `create`, `edit`, `delete`, `approve`, `export`. Some modules add specific actions (`payroll.lock`, `payroll.reverse`, `employee.view_sensitive`).
- A user can hold several assignments (an HR Manager for Branch A who is also an employee is `HR Manager@branch:A` + `Employee@own`).
- `team` scope resolves through the reporting-manager tree (direct and indirect reports, depth configurable).
- DRF permission class `HasModulePermission(module, action)` checks the action; `ScopedQuerysetMixin` narrows the queryset to the scope. The frontend receives the user's effective permissions at login and hides what the user cannot do, but the backend is the authority.
- Seeded roles: Super Admin (platform), Company Admin, HR Manager, Payroll Admin, Finance, Reporting Manager, Employee, Recruiter/Interviewer.

---

## 6. Sensitive data

| Data | Treatment |
|---|---|
| PAN, Aadhaar, bank account no., passport, UAN, ESI IP no. | Field-level encryption (AES via `cryptography` Fernet; MultiFernet for key rotation). Keys from env/KMS, never in DB. |
| Lookups / uniqueness on encrypted fields | Separate HMAC-SHA256 **blind index** column (e.g. `pan_hash`) with a unique constraint per tenant. |
| Aadhaar | Store only the last 4 digits plus an encrypted copy if the client opts in; default is last 4 only. |
| Salary figures | Not encrypted (needed for SQL aggregation and reports) but gated by the `payroll.view` / `employee.view_sensitive` permission and masked by default in UI. |
| Display | APIs return masked values (`XXXXXX1234F`). Unmasking is a separate endpoint call that requires `view_sensitive` and writes an access-log row. |
| Files | Private bucket. Downloads via short-lived pre-signed URLs issued after a permission check. |

---

## 7. Statutory rules engine

The core design principle: **no rate, slab, ceiling, percentage or due date in code.**

- `apps/statutory` holds effective-dated rule tables: `PFRule`, `ESIRule`, `PTSlab`, `LWFRule`, `GratuityRule`, `BonusRule`, `MinimumWage` (later), `ComplianceDueDate`. `apps/tax` holds `TaxRegime`, `TaxSlab`, `TaxRebate`, `Surcharge`, `ExemptionLimit`, `DeductionHead`.
- Every rule row has `effective_from`, `effective_to` (nullable = open-ended), `jurisdiction` (country / state code), `version`, `source_note` (notification reference), `verified_by`, `verified_on`. A database exclusion constraint prevents overlapping effective ranges for the same key.
- A **rule resolver** loads the applicable rows for a given date and jurisdiction and returns immutable **rule snapshots** (dataclasses). The engines only see snapshots.
- Every computed statutory line stores the `rule_id` + `version` it used. Re-running an old month uses the rules effective then.
- The admin UI shows a persistent **"Verify rates before production use"** banner on rule screens and on any rule row whose `verified_on` is empty.
- **Wage definitions are data.** Each `SalaryComponent` has flags (`in_pf_wage`, `in_esi_wage`, `in_gratuity_wage`, `in_bonus_wage`, `in_labour_code_wage`, `taxable`, ...). The Labour Codes' "wages" test (exclusions above a % of total remuneration are added back to wages) is a configurable rule (`WageDefinitionRule`), not code.

---

## 8. Payroll engine and run pipeline

```mermaid
flowchart TD
    A[Pick period + company] --> B[Gather inputs<br/>locked attendance, LOP, OT,<br/>arrears, reimbursements, loans,<br/>bonus, FBP, tax declarations]
    B --> C[Build frozen snapshots<br/>per employee]
    C --> D[Engine: earnings + pro-rata + arrears]
    D --> E[Engine: statutory<br/>PF, ESI, PT, LWF]
    E --> F[Engine: TDS<br/>annual projection / remaining months]
    F --> G[Engine: other deductions<br/>loan EMI, advances, recoveries]
    G --> H[Net pay + rounding]
    H --> I[Persist PayrollLines<br/>with inputs hash + rule versions]
    I --> J[Review: variance vs last month]
    J -->|re-run| B
    J --> K[Lock]
    K --> L[Payslips PDF + email + ESS]
    K --> M[Bank file]
    K --> N[Compliance data<br/>ECR, ESI, PT, LWF, 24Q]
```

- Run states: `DRAFT → PROCESSING → PROCESSED → REVIEWED → LOCKED → PAID`, plus `FAILED`. Allowed transitions live in one state-machine module. Locked runs are immutable (DB trigger + model guard); corrections are made by a **reversal run** or an **off-cycle run**, never by editing.
- Per-employee results store: input snapshot (JSON), computed lines, rule versions, and an `inputs_hash`. Re-processing skips employees whose inputs did not change.
- **Performance target: 5,000 employees in < 2 minutes.** Inputs are bulk-loaded per chunk (no per-employee queries), chunks of ~250 employees run in parallel as a Celery chord on the `payroll` queue, results are written with `bulk_create`. Progress (`processed/total`) is written to the run row and polled by the UI (Server-Sent Events can replace polling later).
- Salary hold, mid-month join/exit pro-rata, back-dated revisions (arrears computed as the difference between the re-computed past months and what was paid) are engine features with tests.

---

## 9. Money, dates and rounding

- All money is `Decimal`, stored as `NUMERIC(14,2)`. Floats are banned (ruff rule + review). Intermediate engine values keep full precision; rounding happens once per component.
- Rounding mode per component: `NEAREST_RUPEE` (ROUND_HALF_UP to 0 dp, default), `UP_RUPEE`, `DOWN_RUPEE`, `PAISE` (2 dp). Statutory rules carry their own rounding (e.g. PF and ESI rounding as per their rule row).
- Dates are `date`; timestamps are timezone-aware, stored UTC, displayed in `Asia/Kolkata`. Financial year helper: FY 2026-27 = 2026-04-01 to 2027-03-31.
- UI formatting: `₹1,23,45,678.00` (Indian grouping), `DD-MM-YYYY`.

---

## 10. Workflows, notifications, audit

- **Approval workflows** are configured per module and per company: ordered steps, each resolving approvers by rule (reporting manager, manager's manager, role holder in scope, specific user), with conditions (amount > X, leave days > N), SLA and escalation. Modules call `workflows.services.submit(obj)` and react to `approved` / `rejected` events.
- **Notifications**: a `Notification` row per recipient + channel adapters (in-app, email now; SMS/WhatsApp later behind the same interface). Templates are per tenant with defaults.
- **Audit log**: append-only table written by services (and a model-signal fallback for admin edits) capturing actor, tenant, company, object, action, before/after diff, IP, user agent, request id, timestamp. The DB role used by the app has no `UPDATE`/`DELETE` grant on it in production. Sensitive-field views are logged here too.

---

## 11. Files and documents

- Storage via `django-storages` S3 backend (MinIO locally). Object key: `tenant/<id>/company/<id>/<module>/<uuid>.<ext>`.
- Uploads: type and size validation, content sniffing, filename sanitising; an antivirus hook (ClamAV) is an optional adapter.
- Generated PDFs (payslips, Form 16 Part B, letters, F&F statement) are rendered by WeasyPrint from Jinja2/Django templates in Celery and stored with a content hash.
- Letter templates are versioned; each generated letter records the template version used.

---

## 12. API

- REST under `/api/v1/`, OpenAPI 3 via `drf-spectacular` (`/api/v1/schema/`, Swagger UI at `/api/v1/docs/`).
- Cursor pagination for large lists, `django-filter` for filters, consistent error envelope `{ "error": { "code", "message", "fields" } }`.
- The frontend API client types are generated from the OpenAPI schema (`openapi-typescript`) so backend and frontend cannot silently drift.
- Idempotency key header supported on payroll-run, payment-file and import endpoints.

---

## 13. Frontend

- React 18 + TypeScript + Vite. TanStack Query for server state; no global client store beyond auth/session context.
- Routing: `/admin/*` (HR, payroll, compliance, settings) and `/me/*` (ESS) share one app shell; the menu is built from the user's permissions. ESS screens are designed mobile-first.
- Feature folders `src/features/<module>/` containing `api.ts` (query hooks), `routes.tsx`, components, and `schemas.ts` (Zod).
- UI kit: Tailwind CSS + shadcn/ui components in `src/components/ui`. Recharts for dashboards.
- Formatters in `src/lib/format.ts` (₹ with lakh/crore grouping, DD-MM-YYYY) are the only way numbers and dates are shown.
- Accessibility: Radix-based shadcn primitives, labelled inputs, focus management, WCAG AA contrast checked in CI with `axe` on key pages (Phase 8).

---

## 14. Environments and delivery

- Local: `docker compose up` brings up everything; backend hot-reloads, Vite dev server proxies `/api` to Django.
- Settings modules: `config.settings.dev`, `.test`, `.prod`; all secrets from environment (`.env.example` lists them).
- CI (GitHub Actions): backend lint (ruff, black, mypy, import-linter) + pytest against a Postgres service; frontend lint, typecheck, vitest; Playwright E2E from Phase 8.
- Production target (not built here): containers on any orchestrator, managed Postgres with PITR backups, managed Redis, S3, secrets in a KMS-backed store.

---

## 15. App map

| App | Owns |
|---|---|
| `core` | Tenant, User, roles/permissions, sessions, audit log, workflows, notifications, imports framework, encryption fields, base models |
| `org` | Company, Branch, Department, Designation, Grade, CostCentre, org chart |
| `employees` | Employee master and sub-records, documents vault, job history, transfers |
| `attendance` | Shifts, rosters, punches, attendance days, regularisation, holidays, monthly lock |
| `leave` | Leave types, policies, balances, ledger, requests, year-end |
| `recruitment` | Openings, careers page, candidates, pipeline, interviews, offers |
| `onboarding` | Checklists and tasks for joiners |
| `exit` | Resignation/termination, exit checklist, clearance |
| `performance` | Cycles, goals/KRAs, reviews, ratings |
| `training` | Programmes, sessions, attendance, feedback |
| `travel` | Travel requests and claims |
| `assets` | Asset register and assignments |
| `helpdesk` | Tickets, SLA, CSAT |
| `policies` | Policy documents and acknowledgements |
| `letters` | Templates and generated letters |
| `payroll` | Components, structures, employee salary, runs, payslips, reimbursements, OT, loans, FBP, bonus entries, F&F |
| `tax` | Tax rules, declarations, proofs, computation, Form 16 data |
| `statutory` | PF/ESI/PT/LWF/gratuity/bonus rule tables and calculators |
| `compliance` | ECR, ESI file, PT/LWF returns, 24Q export, compliance calendar |
| `reports` | Report definitions, builder, exports, dashboards |
