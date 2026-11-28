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
