"""Seed gratuity, bonus and compliance due-date rules.

VERIFY BEFORE PRODUCTION USE. Values reflect the builder's best knowledge as of Nov 2026 and
are all left unverified. Due dates for state PT/LWF vary by state notification and employer
category; check each state before relying on the calendar.
"""

import datetime as dt
from decimal import Decimal as D

from django.db import migrations

NOTE = "Seeded default - verify against the current Act / notification before use"

# return_type, label, state, frequency, rule
DUE = [
    ("PF_ECR", "EPF ECR and challan", None, "monthly", {"day": 15}),
    ("ESI", "ESI monthly contribution", None, "monthly", {"day": 15}),
    (
        "TDS_PAYMENT",
        "TDS deposit on salary",
        None,
        "monthly",
        {"day": 7, "month_overrides": {"3": "04-30"}},
    ),
    (
        "TDS_24Q",
        "Quarterly TDS return on salary (24Q)",
        None,
        "quarterly",
        {"quarters": {"1": "07-31", "2": "10-31", "3": "01-31", "4": "05-31"}},
    ),
    ("FORM16", "Form 16 to employees", None, "annual", {"period": "fy", "due": "06-15"}),
    ("BONUS", "Statutory bonus payment", None, "annual", {"period": "fy", "due": "11-30"}),
    # professional tax
    ("PT", "Professional tax (Maharashtra)", "MH", "monthly", {"day": "last"}),
    ("PT", "Professional tax (Karnataka)", "KA", "monthly", {"day": 20}),
    ("PT", "Professional tax (West Bengal)", "WB", "monthly", {"day": 21}),
    ("PT", "Professional tax (Odisha)", "OD", "monthly", {"day": 10}),
    (
        "PT",
        "Professional tax (Tamil Nadu)",
        "TN",
        "half_yearly",
        {
            "periods": [
                {"months": [4, 5, 6, 7, 8, 9], "due": "10-31"},
                {"months": [10, 11, 12, 1, 2, 3], "due": "04-30"},
            ]
        },
    ),
    # labour welfare fund
    (
        "LWF",
        "Labour welfare fund (Maharashtra)",
        "MH",
        "half_yearly",
        {
            "periods": [
                {"months": [1, 2, 3, 4, 5, 6], "due": "07-15"},
                {"months": [7, 8, 9, 10, 11, 12], "due": "01-15"},
            ]
        },
    ),
    (
        "LWF",
        "Labour welfare fund (Karnataka)",
        "KA",
        "annual",
        {"period": "calendar", "due": "01-15"},
    ),
    (
        "LWF",
        "Labour welfare fund (West Bengal)",
        "WB",
        "half_yearly",
        {
            "periods": [
                {"months": [1, 2, 3, 4, 5, 6], "due": "07-15"},
                {"months": [7, 8, 9, 10, 11, 12], "due": "01-15"},
            ]
        },
    ),
    (
        "LWF",
        "Labour welfare fund (Tamil Nadu)",
        "TN",
        "annual",
        {"period": "calendar", "due": "01-31"},
    ),
    (
        "LWF",
        "Labour welfare fund (Delhi)",
        "DL",
        "half_yearly",
        {
            "periods": [
                {"months": [1, 2, 3, 4, 5, 6], "due": "07-15"},
                {"months": [7, 8, 9, 10, 11, 12], "due": "01-15"},
            ]
        },
    ),
    ("LWF", "Labour welfare fund (Haryana)", "HR", "monthly", {"day": 15}),
    (
        "LWF",
        "Labour welfare fund (Odisha)",
        "OD",
        "half_yearly",
        {
            "periods": [
                {"months": [1, 2, 3, 4, 5, 6], "due": "07-15"},
                {"months": [7, 8, 9, 10, 11, 12], "due": "01-15"},
            ]
        },
    ),
]


def seed(apps, schema_editor):
    Gratuity = apps.get_model("statutory", "GratuityRule")
    Bonus = apps.get_model("statutory", "BonusRule")
    Due = apps.get_model("statutory", "ComplianceDueDate")
    common = {
        "days_numerator": 15,
        "days_denominator": 26,
        "max_amount": D("2000000"),
        "round_up_after_months": 6,
        "min_years": D("5"),
        "source_note": NOTE,
    }
    Gratuity.objects.create(
        effective_from=dt.date(2018, 3, 29), effective_to=dt.date(2025, 11, 20), **common
    )
    # Code on Social Security: fixed-term employees qualify after one year
    Gratuity.objects.create(
        effective_from=dt.date(2025, 11, 21), min_years_fixed_term=D("1"), **common
    )
    Bonus.objects.create(
        effective_from=dt.date(2015, 4, 1),
        eligibility_wage_ceiling=D("21000"),
        calculation_wage_ceiling=D("7000"),
        min_percent=D("8.33"),
        max_percent=D("20"),
        min_days_worked=30,
        source_note=NOTE,
    )
    for return_type, label, state, frequency, rule in DUE:
        Due.objects.create(
            effective_from=dt.date(2020, 4, 1),
            return_type=return_type,
            label=label,
            state_id=state,
            frequency=frequency,
            rule=rule,
            source_note=NOTE,
        )


def unseed(apps, schema_editor):
    for table in (
        "statutory_gratuity_rule",
        "statutory_bonus_rule",
        "statutory_compliance_due_date",
    ):
        schema_editor.execute(f"DELETE FROM {table}")


class Migration(migrations.Migration):
    dependencies = [
        ("statutory", "0003_bonusrule_complianceduedate_gratuityrule"),
        ("org", "0002_seed_states"),
    ]
    operations = [
        migrations.RunPython(seed, unseed),
        migrations.RunSQL(
            """
            CREATE TRIGGER statutory_gratuity_rule_no_overlap
                BEFORE INSERT OR UPDATE ON statutory_gratuity_rule
                FOR EACH ROW EXECUTE FUNCTION prevent_effective_overlap('jurisdiction');
            CREATE TRIGGER statutory_bonus_rule_no_overlap
                BEFORE INSERT OR UPDATE ON statutory_bonus_rule
                FOR EACH ROW EXECUTE FUNCTION prevent_effective_overlap('jurisdiction');
            """,
            """
            DROP TRIGGER IF EXISTS statutory_gratuity_rule_no_overlap ON statutory_gratuity_rule;
            DROP TRIGGER IF EXISTS statutory_bonus_rule_no_overlap ON statutory_bonus_rule;
            """,
        ),
    ]
