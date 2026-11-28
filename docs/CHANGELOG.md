# Changelog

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
