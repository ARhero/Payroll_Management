# Payrolls

Multi-tenant HRMS, Payroll, Statutory Compliance (PF, ESI, PT, LWF, TDS) and Employee Self-Service platform for Indian employers.

- Scope and phases: [docs/PROMPT.md](docs/PROMPT.md)
- Architecture: [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)
- Data model (Mermaid ERDs): [docs/DATA_MODEL.md](docs/DATA_MODEL.md)
- Decisions: [docs/DECISIONS.md](docs/DECISIONS.md)
- Changelog: [docs/CHANGELOG.md](docs/CHANGELOG.md)
- Conventions for contributors and Claude Code: [CLAUDE.md](CLAUDE.md)

## Run everything with Docker

```
docker compose up --build
```

| Service | URL |
|---|---|
| Web (Vite) | http://localhost:5173 |
| API health | http://localhost:8000/api/v1/health/ |
| API docs (Swagger) | http://localhost:8000/api/v1/docs/ |
| Mailpit | http://localhost:8025 |
| MinIO console | http://localhost:9001 (minioadmin / minioadmin) |

Load demo data (prints a login for every role):

```
docker compose exec api uv run python manage.py seed_demo
```

Optional overrides: copy `.env.example` to `.env`.

## Run without Docker

Needs Python 3.12 + [uv](https://docs.astral.sh/uv/), Node 22+, and a local PostgreSQL 16 and Redis.

```
cd backend
cp .env.example .env        # then edit DATABASE_URL etc.
uv sync
uv run python manage.py migrate
uv run python manage.py runserver
uv run pytest
```

```
cd frontend
npm install
npm run dev
npm test
```

End-to-end test (Playwright; needs PostgreSQL on localhost:5432 and creates/resets a `payrolls_e2e` database, then starts its own API on :8001 and web server on :5174):

```
cd frontend
npx playwright install chromium
npm run e2e
```

Load test (5,000 employees in a separate `loadtest` tenant; see `docs/PERFORMANCE.md`):

```
cd backend
uv run python manage.py load_test --employees 5000 --month 2026-09
```

Security review and checks: `docs/SECURITY_REVIEW.md`.

> **Statutory rates are seeded for convenience only. Verify every rate, slab, ceiling and due date against current notifications before production use.**
