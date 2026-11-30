"""Rebuild the end-to-end test database: drop, create, migrate, seed demo data with the last
completed month left open (so the browser test can lock it and run payroll).

    DATABASE_URL=postgresql://payrolls@localhost:5432/payrolls_e2e \
        uv run python scripts/e2e_reset.py

Refuses to touch a database whose name does not end in "_e2e".
"""

from __future__ import annotations

import os
import sys
from pathlib import Path
from urllib.parse import urlparse

BACKEND = Path(__file__).resolve().parent.parent


def main() -> None:
    url = os.environ.get("DATABASE_URL", "")
    name = urlparse(url).path.lstrip("/")
    if not name.endswith("_e2e"):
        sys.exit(f"Refusing to reset {name!r}: the end-to-end database name must end in _e2e.")

    import psycopg

    admin = url[: url.rfind("/") + 1] + "postgres"
    with psycopg.connect(admin, autocommit=True) as conn:
        conn.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')
        conn.execute(f'CREATE DATABASE "{name}"')

    sys.path.insert(0, str(BACKEND))
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings.test")
    import django

    django.setup()
    from django.core.management import call_command

    call_command("migrate", verbosity=0)
    call_command("seed_demo", open_last_month=True)


if __name__ == "__main__":
    main()
