"""Seed statutory rules.

VERIFY BEFORE PRODUCTION USE. Values reflect the builder's best knowledge as of Nov 2026 and
are all left unverified (verified_on = NULL); the admin UI shows a warning until a person
checks each row against the official notification. Rates are percentages.
"""

import datetime as dt
from decimal import Decimal as D

from django.db import migrations

NOTE = "Seeded default - verify against the current notification before use"

# state, gender, basis, from, to, monthly amount, month overrides, deduction months
PT = [
    # Maharashtra (Feb deduction is higher so the year totals 2,500)
    ("MH", "male", "monthly", "0", "7500", "0", {}, []),
    ("MH", "male", "monthly", "7500.01", "10000", "175", {}, []),
    ("MH", "male", "monthly", "10000.01", None, "200", {"2": "300"}, []),
    ("MH", "female", "monthly", "0", "25000", "0", {}, []),
    ("MH", "female", "monthly", "25000.01", None, "200", {"2": "300"}, []),
    # Karnataka
    ("KA", "any", "monthly", "0", "24999.99", "0", {}, []),
    ("KA", "any", "monthly", "25000", None, "200", {"2": "300"}, []),
    # West Bengal
    ("WB", "any", "monthly", "0", "10000", "0", {}, []),
    ("WB", "any", "monthly", "10000.01", "15000", "110", {}, []),
    ("WB", "any", "monthly", "15000.01", "25000", "130", {}, []),
    ("WB", "any", "monthly", "25000.01", "40000", "150", {}, []),
    ("WB", "any", "monthly", "40000.01", None, "200", {}, []),
    # Odisha
    ("OD", "any", "monthly", "0", "13333", "0", {}, []),
    ("OD", "any", "monthly", "13333.01", "25000", "125", {}, []),
    ("OD", "any", "monthly", "25000.01", None, "200", {"2": "300"}, []),
    # Tamil Nadu: half-yearly income slabs, deducted twice a year
    ("TN", "any", "half_yearly", "0", "21000", "0", {}, [9, 3]),
    ("TN", "any", "half_yearly", "21000.01", "30000", "180", {}, [9, 3]),
    ("TN", "any", "half_yearly", "30000.01", "45000", "425", {}, [9, 3]),
    ("TN", "any", "half_yearly", "45000.01", "60000", "930", {}, [9, 3]),
    ("TN", "any", "half_yearly", "60000.01", "75000", "1025", {}, [9, 3]),
    ("TN", "any", "half_yearly", "75000.01", None, "1250", {}, [9, 3]),
    # Delhi and Haryana levy no professional tax.
]

# state, wage_from, wage_to, basis, employee, employer, employee cap, employer cap, months
LWF = [
    ("MH", "0", "3000", "fixed", "6", "18", None, None, [6, 12]),
    ("MH", "3000.01", None, "fixed", "12", "36", None, None, [6, 12]),
    ("KA", "0", None, "fixed", "50", "100", None, None, [12]),
    ("WB", "0", None, "fixed", "3", "15", None, None, [6, 12]),
    ("TN", "0", None, "fixed", "20", "40", None, None, [12]),
    ("DL", "0", None, "fixed", "0.75", "2.25", None, None, [6, 12]),
    ("HR", "0", None, "percent", "0.2", "0.4", "31", "62", []),
    ("OD", "0", None, "fixed", "20", "40", None, None, [6, 12]),
]


def seed(apps, schema_editor):
    PFRule = apps.get_model("statutory", "PFRule")
    ESIRule = apps.get_model("statutory", "ESIRule")
    PTSlab = apps.get_model("statutory", "PTSlab")
    LWFRule = apps.get_model("statutory", "LWFRule")
    WageDefinitionRule = apps.get_model("statutory", "WageDefinitionRule")
    PFRule.objects.create(
        effective_from=dt.date(2018, 6, 1),
        employee_rate=D("12"),
        employer_epf_rate=D("3.67"),
        employer_eps_rate=D("8.33"),
        edli_rate=D("0.5"),
        admin_charge_rate=D("0.5"),
        edli_admin_rate=D("0"),
        wage_ceiling=D("15000"),
        eps_wage_ceiling=D("15000"),
        eps_age_limit=58,
        rounding="nearest_rupee",
        source_note=NOTE,
    )
    ESIRule.objects.create(
        effective_from=dt.date(2019, 7, 1),
        employee_rate=D("0.75"),
        employer_rate=D("3.25"),
        wage_ceiling=D("21000"),
        disabled_wage_ceiling=D("25000"),
        employee_exempt_daily_wage=D("176"),
        contribution_period_start_months=[4, 10],
        rounding="up_rupee",
        source_note=NOTE,
    )
    WageDefinitionRule.objects.create(
        effective_from=dt.date(2025, 11, 21),
        exclusion_cap_percent=D("50"),
        source_note="Code on Wages, 2019 - " + NOTE,
    )
    start = dt.date(2024, 4, 1)
    for state, gender, basis, lo, hi, amount, overrides, months in PT:
        PTSlab.objects.create(
            effective_from=start,
            state_id=state,
            gender=gender,
            basis=basis,
            wage_from=D(lo),
            wage_to=D(hi) if hi else None,
            amount=D(amount),
            month_overrides=overrides,
            deduction_months=months,
            source_note=NOTE,
        )
    for state, lo, hi, basis, ee, er, ee_cap, er_cap, months in LWF:
        LWFRule.objects.create(
            effective_from=start,
            state_id=state,
            wage_from=D(lo),
            wage_to=D(hi) if hi else None,
            basis=basis,
            employee_value=D(ee),
            employer_value=D(er),
            employee_cap=D(ee_cap) if ee_cap else None,
            employer_cap=D(er_cap) if er_cap else None,
            deduction_months=months,
            source_note=NOTE,
        )


class Migration(migrations.Migration):
    dependencies = [("statutory", "0001_initial"), ("org", "0002_seed_states")]

    operations = [
        migrations.RunPython(seed, migrations.RunPython.noop),
        migrations.RunSQL(
            """
            CREATE TRIGGER statutory_pf_rule_no_overlap BEFORE INSERT OR UPDATE ON statutory_pf_rule
                FOR EACH ROW EXECUTE FUNCTION prevent_effective_overlap('jurisdiction');
            CREATE TRIGGER statutory_esi_rule_no_overlap BEFORE INSERT OR UPDATE ON statutory_esi_rule
                FOR EACH ROW EXECUTE FUNCTION prevent_effective_overlap('jurisdiction');
            CREATE TRIGGER statutory_wage_rule_no_overlap
                BEFORE INSERT OR UPDATE ON statutory_wage_definition_rule
                FOR EACH ROW EXECUTE FUNCTION prevent_effective_overlap('jurisdiction');
            """,
            """
            DROP TRIGGER IF EXISTS statutory_pf_rule_no_overlap ON statutory_pf_rule;
            DROP TRIGGER IF EXISTS statutory_esi_rule_no_overlap ON statutory_esi_rule;
            DROP TRIGGER IF EXISTS statutory_wage_rule_no_overlap ON statutory_wage_definition_rule;
            """,
        ),
    ]
