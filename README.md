# Payrolls

Multi-tenant HRMS, Payroll, Statutory Compliance (PF, ESI, PT, LWF, TDS) and Employee Self-Service platform for Indian employers.

- Scope and phases: [docs/PROMPT.md](docs/PROMPT.md)
- Architecture: [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)
- Data model (Mermaid ERDs): [docs/DATA_MODEL.md](docs/DATA_MODEL.md)
- Decisions: [docs/DECISIONS.md](docs/DECISIONS.md)
- Changelog: [docs/CHANGELOG.md](docs/CHANGELOG.md)
- Conventions for contributors and Claude Code: [CLAUDE.md](CLAUDE.md)

## Quick start on Windows (no Docker)

| | Do this | You get |
|---|---|---|
| **Your PC, for development or a trial** | Double-click **`setup-local.bat`** | Everything installed and started at http://localhost:5173 |
| **A Windows server, for production** | Clone to `C:\Payrolls`, double-click **`setup-prod.bat`** | The app at `https://your-domain` as Windows services, with nightly backups |

Both ask for administrator rights, install only what is missing using winget, and are safe to run again.

**`setup-local.bat`** installs Git, uv + Python 3.12, Node.js LTS, PostgreSQL 16, Memurai (Redis for Windows) and Mailpit. It then:
- creates the database and `backend\.env`;
- installs the packages and creates the tables;
- offers to load demo data;
- opens the app.

Later, start everything with **`start-local.bat`**. Each part runs in its own window; close the windows to stop it.

| Service | URL |
|---|---|
| App | http://localhost:5173 |
| API docs (Swagger) | http://localhost:8000/api/v1/docs/ |
| Emails (Mailpit: sign-up and password links) | http://localhost:8025 |

**`setup-prod.bat`** asks for your domain, SMTP details, company and admin login. It installs PostgreSQL 16, Memurai, Caddy (automatic HTTPS), NSSM and the PDF libraries, then runs the API, background worker, scheduler and Caddy as services that start at boot. To update, run `git pull`, then `setup-prod.bat` again. Full guide: **[docs/DEPLOY_WINDOWS.md](docs/DEPLOY_WINDOWS.md)**.

Without Docker, uploaded and generated files are kept in a folder and downloaded through signed links that expire after 5 minutes (`FILE_STORAGE=local`, D-058). Docker setups use MinIO.

## Run it on your own Linux server (Docker)

For production on your own hardware, with HTTPS on your domain via Caddy, backups and updates, follow **[docs/DEPLOY_ONPREM.md](docs/DEPLOY_ONPREM.md)** (`docker-compose.prod.yml`, `deploy/`).

## Run everything with Docker (development)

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

## Demo logins

After loading demo data (`seed_demo`, or the demo option in `setup-local.bat`), every login uses the password **`Demo@Pass2026`**.

| Login | Email |
|---|---|
| Platform admin (all organisations) | `superadmin@payrolls.demo` |
| Company admin, Kalinga Tech | `admin@kalingatech.demo` |
| Company admin, Utkal Precision | `admin@utkalprecision.demo` |

The HR manager, payroll admin, finance, reporting manager, employee and recruiter logins are generated employees (`firstname.lastname@kalingatech.demo`); `seed_demo` prints them all when it finishes. Every demo employee can sign in to self-service with their work email and the same password.

> This password is public. Load demo data only on your own PC, never on a server other people can reach.

## Set up your own company

Demo data is optional. On an empty database there are two ways in:

- **Sign up in the app** (when `SIGNUP_ENABLED=true`, the default in dev): open the sign-in page, choose **Create your organisation**, and confirm the emailed link (in Mailpit at http://localhost:8025). You are signed in as the Company Admin, and a **Getting started** checklist on Home walks you through company details, branches, departments, leave and holidays, payroll settings and adding employees.
- **From the command line** (for a single-company server with sign-up off; `setup-prod.bat` asks and runs this for you):

  ```
  uv run python manage.py create_organisation --company "Your Company Private Limited" \
      --admin-email you@yourcompany.in --admin-name "Your Name"
  ```

  It prints a link to set the admin's password (and emails it unless `--no-email`).

Indian statutory rules (PF, ESI, PT, LWF, income tax, bonus, gratuity, due dates) are loaded by the migrations and shared by every organisation.

## Run without Docker (manual, any OS)

On Windows, `setup-local.bat` does all of this for you. Elsewhere you need Python 3.12 + [uv](https://docs.astral.sh/uv/), Node 22+, and a local PostgreSQL 16 and Redis. Set `FILE_STORAGE=local` in `backend/.env` unless you run MinIO or S3.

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
