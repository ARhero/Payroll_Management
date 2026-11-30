# CLAUDE.md — project conventions

Multi-tenant HRMS + Payroll + Statutory Compliance + ESS platform for Indian employers.

- Product spec: `docs/PROMPT.md` (source of truth for scope and phases)
- Architecture: `docs/ARCHITECTURE.md` · Data model: `docs/DATA_MODEL.md` · Decisions: `docs/DECISIONS.md` · Changes: `docs/CHANGELOG.md`

## Non-negotiables

1. **No statutory numbers in code.** Rates, slabs, ceilings, limits, due dates, section numbers and form names come from effective-dated rule tables (`apps/statutory`, `apps/tax`). A literal like `Decimal("15000")` or `0.12` in calculation code is a bug. Test fixtures may contain numbers.
2. **Money is `Decimal`.** DB columns `NUMERIC(14,2)` via `apps.core.fields.MoneyField`. Never `float`, never `round()` on money — use `apps.core.money` helpers. Round once per component, with the component's rounding mode.
3. **Engines are pure.** `apps/*/engine/` must not import Django, models, settings or do I/O. Inputs and outputs are frozen dataclasses. `import-linter` enforces this.
4. **Every computed statutory amount stores the rule id + version** it used.
5. **Tenant scoping.** Tenant-owned models inherit `TenantScopedModel` (company-level data: `CompanyScopedModel`). Use the default manager; `Model.all_tenants` only in platform-admin code, with a comment explaining why. Every API test module includes a cross-tenant leakage test.
6. **Locked is locked.** Locked payroll runs and attendance periods are never edited; corrections are reversal / off-cycle runs.
7. **Audit.** All create/update/delete of HR, payroll and compliance data go through services that write `AuditLog`. Viewing unmasked PII writes an audit row.
8. **PII** (PAN, Aadhaar, bank a/c, UAN, ESI IP) uses encrypted fields + blind index, and is masked in API responses unless the caller has `view_sensitive`.
9. **No class-level `queryset` on tenant-scoped viewsets**: it freezes the tenant filter at import time (D-019). Declare `model` and build querysets in `get_queryset`.
10. **Company-level endpoints set `min_scope = "company"`** (D-033) so own-scope permissions do not expose company data.
11. **Config endpoints map writes to `<module>.edit`** (`CONFIG_WRITES` in `apps/attendance/api.py`): employees hold `create` on attendance/leave for their own punches and requests (D-025).
12. Ambiguity → choose the sensible option, record it in `docs/DECISIONS.md` (next D-number), continue. Stop and ask only for hard-to-reverse decisions.

## Backend layout (per app)

```
apps/<app>/
  models.py        persistence only (+ constraints)
  selectors.py     read queries (tenant-scoped)
  services.py      use cases: transactions, audit, events
  api/             serializers.py, views.py, urls.py, permissions
  engine/          pure calculations (payroll, statutory, tax only)
  tasks.py         Celery wrappers over services
  tests/           test_*.py; factories.py
```

Views call one service; no business logic in serializers or views. Cross-app access goes through the other app's `services`/`selectors`.

## Commands

Backend (from `backend/`):

```
uv sync                               # install deps
uv run python manage.py runserver     # dev server (needs Postgres; or use docker compose)
uv run pytest                         # tests (need PostgreSQL at DATABASE_URL; see config/settings/test.py)
uv run python manage.py seed_demo     # demo organisation + logins
uv run ruff check . && uv run black --check . && uv run mypy . && uv run lint-imports
```

Frontend (from `frontend/`):

```
npm install
npm run dev        # Vite, proxies /api to :8000
npm run test       # Vitest
npm run lint && npm run typecheck
```

Everything: `docker compose up --build` from the repo root (see README).

After changing API serializers: `npm run api:schema && npm run api:types` (in `frontend/`) and commit `openapi.yaml` + `src/lib/api-types.ts`.

## Style

- Python 3.12, Django 5.x, DRF. black (line length 100), ruff, mypy strict-ish (see `pyproject.toml`). Type-hint all service and engine functions.
- API: `/api/v1/<module>/...`, plural nouns, `public_id` (UUID) in URLs, never internal ids. Error envelope `{"error": {"code", "message", "fields"}}`. Document every endpoint with drf-spectacular (`@extend_schema` where inference is not enough).
- Names: Indian HR terms in code are spelled out (`professional_tax`, not `pt`) except in rule codes and file formats.
- Frontend: feature folders `src/features/<module>/`; server state only via TanStack Query; forms via React Hook Form + Zod; show money/dates only through `src/lib/format.ts` (₹, lakh grouping, DD-MM-YYYY); timezone Asia/Kolkata.
- Tests: pytest + factory_boy. Calculations need table-driven tests covering boundaries (ceilings, slab edges, pro-rata, rounding, mid-month join/exit). Calculation coverage ≥ 90%.

## Phase workflow

Build one phase at a time (`docs/PROMPT.md` §9). At the end of each phase: migrations clean, all tests and linters pass, `seed_demo` updated, OpenAPI updated, `docs/CHANGELOG.md` updated with a "how to try it" note. Commit after each meaningful step.
