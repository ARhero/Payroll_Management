"""Exemptions used by full & final settlement: gratuity and leave encashment on leaving.

VERIFY BEFORE PRODUCTION USE (seeded unverified). `params.system` keeps them out of employee
declarations; full & final fills them from the computed amounts.
"""

from decimal import Decimal as D

from django.db import migrations

NOTE = "Seeded default - verify against the Act / notification before use"
HEADS = [
    ("GRATUITY_EXEMPT", "Gratuity received on leaving", "10(10)", "2000000"),
    ("LEAVE_ENCASH_EXEMPT", "Leave encashment on leaving", "10(10AA)", "2500000"),
]


def seed(apps, schema_editor):
    Head = apps.get_model("tax", "DeductionHead")
    for fy in (2025, 2026):
        for i, (code, name, label, cap) in enumerate(HEADS):
            Head.objects.get_or_create(
                fy_start_year=fy,
                code=code,
                defaults={
                    "name": name,
                    "section_label": label if fy == 2025 else f"{label} equivalent (verify)",
                    "kind": "exemption",
                    "allowed_regimes": "both",
                    "max_amount": D(cap),
                    "params": {"system": True},
                    "requires_proof": False,
                    "order": 200 + i,
                    "source_note": NOTE,
                },
            )


def unseed(apps, schema_editor):
    schema_editor.execute(
        "DELETE FROM tax_deductionhead WHERE code IN ('GRATUITY_EXEMPT', 'LEAVE_ENCASH_EXEMPT')"
    )


class Migration(migrations.Migration):
    dependencies = [("tax", "0002_seed_rules")]
    operations = [migrations.RunPython(seed, unseed)]
