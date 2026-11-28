# Changelog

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
