"""Create an organisation with its first company and Company Admin from the command line.

For installs where self-service sign-up is off (SIGNUP_ENABLED=false), e.g. one company
running its own server. Prints a link for the admin to set their password (also emailed
unless --no-email).
"""

from __future__ import annotations

from typing import Any

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError, CommandParser

from apps.core import notifications
from apps.core.api.auth import password_set_link
from apps.core.organisations import create_organisation


class Command(BaseCommand):
    help = "Create an organisation, its first company and a Company Admin login."

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument("--company", required=True, help="Company legal name")
        parser.add_argument("--admin-email", required=True)
        parser.add_argument("--admin-name", required=True)
        parser.add_argument(
            "--organisation", help="Organisation name (defaults to the company name)"
        )
        parser.add_argument(
            "--no-email", action="store_true", help="Only print the set-password link"
        )

    def handle(self, *args: Any, **opts: Any) -> None:
        try:
            org = create_organisation(
                name=opts["organisation"] or opts["company"],
                company_name=opts["company"],
                admin_email=opts["admin_email"],
                admin_name=opts["admin_name"],
            )
        except ValueError as e:
            raise CommandError(str(e)) from e
        link = password_set_link(org.admin)
        if not opts["no_email"]:
            notifications.send_email_now(
                [org.admin.email],
                "Your Payrolls organisation is ready",
                f"Set your password to sign in:\n\n{link}",
            )
        self.stdout.write(self.style.SUCCESS(f"Created {org.company.legal_name}."))
        self.stdout.write(f"Company Admin: {org.admin.email}")
        hours = settings.PASSWORD_RESET_TIMEOUT // 3600
        self.stdout.write(f"Set-password link (valid {hours} hours):\n  {link}")
