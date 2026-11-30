"""Seed income-tax rules for FY 2025-26 and FY 2026-27.

VERIFY BEFORE PRODUCTION USE. FY 2025-26 values follow the Finance Act, 2025 as known to the
builder. FY 2026-27 falls under the Income-tax Act, 2025: slabs and limits are seeded unchanged
from FY 2025-26 and section labels are placeholders to be replaced with the official ones
(D-008, D-035). Every row is left unverified so the admin UI shows a warning.
"""

from decimal import Decimal as D

from django.db import migrations

NOTE = "Seeded default - verify against the Finance Act / notifications before use"

NEW_SLABS = [
    ("0", "400000", "0"),
    ("400000", "800000", "5"),
    ("800000", "1200000", "10"),
    ("1200000", "1600000", "15"),
    ("1600000", "2000000", "20"),
    ("2000000", "2400000", "25"),
    ("2400000", None, "30"),
]
OLD_SLABS = {
    "below_60": [
        ("0", "250000", "0"),
        ("250000", "500000", "5"),
        ("500000", "1000000", "20"),
        ("1000000", None, "30"),
    ],
    "60_to_80": [
        ("0", "300000", "0"),
        ("300000", "500000", "5"),
        ("500000", "1000000", "20"),
        ("1000000", None, "30"),
    ],
    "above_80": [("0", "500000", "0"), ("500000", "1000000", "20"), ("1000000", None, "30")],
}
NEW_SURCHARGE = [
    ("5000000", "10000000", "10"),
    ("10000000", "20000000", "15"),
    ("20000000", None, "25"),
]
OLD_SURCHARGE = [
    ("5000000", "10000000", "10"),
    ("10000000", "20000000", "15"),
    ("20000000", "50000000", "25"),
    ("50000000", None, "37"),
]

# code, name, 1961-Act label, kind, group, max, senior max, senior basis, params, proof, help
HEADS = [
    (
        "HRA",
        "House rent (HRA exemption)",
        "10(13A)",
        "exemption",
        None,
        None,
        None,
        "none",
        {"rent_excess_over_salary_rate": 10, "metro_rate": 50, "non_metro_rate": 40},
        True,
        "Annual rent paid. Landlord PAN is needed when rent is above the limit set by the rules.",
    ),
    (
        "LTA",
        "Leave travel allowance",
        "10(5)",
        "exemption",
        None,
        None,
        None,
        "none",
        {},
        True,
        "Travel cost for the block year, up to the LTA you receive.",
    ),
    (
        "PF_EE",
        "Employee provident fund",
        "80C",
        "auto",
        "G80C",
        None,
        None,
        "none",
        {},
        False,
        "Taken from payroll.",
    ),
    (
        "C80C",
        "Life insurance, PPF, ELSS, tuition fees, home loan principal",
        "80C",
        "deduction",
        "G80C",
        None,
        None,
        "none",
        {},
        True,
        "",
    ),
    (
        "C80CCD1B",
        "Additional NPS contribution",
        "80CCD(1B)",
        "deduction",
        None,
        "50000",
        None,
        "none",
        {},
        True,
        "",
    ),
    (
        "C80D_SELF",
        "Health insurance: self, spouse, children",
        "80D",
        "deduction",
        None,
        "25000",
        "50000",
        "self",
        {},
        True,
        "",
    ),
    (
        "C80D_PARENTS",
        "Health insurance: parents",
        "80D",
        "deduction",
        None,
        "25000",
        "50000",
        "parents",
        {},
        True,
        "Tick 'parents are senior citizens' for the higher limit.",
    ),
    (
        "C80E",
        "Interest on education loan",
        "80E",
        "deduction",
        None,
        None,
        None,
        "none",
        {},
        True,
        "",
    ),
    (
        "C80G",
        "Donations (eligible amount)",
        "80G",
        "deduction",
        None,
        None,
        None,
        "none",
        {},
        True,
        "Enter the deductible amount after the qualifying percentage.",
    ),
    (
        "C80TTA",
        "Savings account interest",
        "80TTA",
        "deduction",
        None,
        "10000",
        None,
        "none",
        {},
        False,
        "",
    ),
    (
        "HOME_LOAN_INT",
        "Interest on home loan (self-occupied)",
        "24(b)",
        "deduction",
        None,
        "200000",
        None,
        "none",
        {},
        True,
        "",
    ),
    (
        "PT",
        "Professional tax",
        "16(iii)",
        "auto",
        None,
        "2500",
        None,
        "none",
        {},
        False,
        "Taken from payroll.",
    ),
]

FY = {
    2025: {"act": "Income-tax Act, 1961", "tds": "192", "rebate": "87A", "label": lambda s: s},
    2026: {
        "act": "Income-tax Act, 2025",
        "tds": "TDS on salary (verify section)",
        "rebate": "Rebate (verify section)",
        "label": lambda s: f"{s} equivalent (verify)",
    },
}


def money(v):
    return None if v is None else D(v)


def seed(apps, schema_editor):
    Regime = apps.get_model("tax", "TaxRegime")
    Slab = apps.get_model("tax", "TaxSlab")
    Surcharge = apps.get_model("tax", "TaxSurcharge")
    Group = apps.get_model("tax", "DeductionGroup")
    Head = apps.get_model("tax", "DeductionHead")
    for fy, cfg in FY.items():
        new = Regime.objects.create(
            fy_start_year=fy,
            code="new",
            label="New regime",
            act_label=cfg["act"],
            tds_section_label=cfg["tds"],
            standard_deduction=D("75000"),
            cess_rate=D("4"),
            rebate_section_label=cfg["rebate"],
            rebate_income_ceiling=D("1200000"),
            rebate_max=D("60000"),
            rebate_marginal_relief=True,
            surcharge_marginal_relief=True,
            taxable_rounding_multiple=10,
            tax_rounding_multiple=10,
            is_default=True,
            source_note=NOTE,
        )
        old = Regime.objects.create(
            fy_start_year=fy,
            code="old",
            label="Old regime",
            act_label=cfg["act"],
            tds_section_label=cfg["tds"],
            standard_deduction=D("50000"),
            cess_rate=D("4"),
            rebate_section_label=cfg["rebate"],
            rebate_income_ceiling=D("500000"),
            rebate_max=D("12500"),
            rebate_marginal_relief=False,
            surcharge_marginal_relief=True,
            taxable_rounding_multiple=10,
            tax_rounding_multiple=10,
            senior_age=60,
            super_senior_age=80,
            source_note=NOTE,
        )
        for a, b, r in NEW_SLABS:
            Slab.objects.create(
                regime=new, age_band="any", income_from=D(a), income_to=money(b), rate=D(r)
            )
        for band, rows in OLD_SLABS.items():
            for a, b, r in rows:
                Slab.objects.create(
                    regime=old, age_band=band, income_from=D(a), income_to=money(b), rate=D(r)
                )
        for regime, rows in ((new, NEW_SURCHARGE), (old, OLD_SURCHARGE)):
            for a, b, r in rows:
                Surcharge.objects.create(
                    regime=regime, income_from=D(a), income_to=money(b), rate=D(r)
                )
        group = Group.objects.create(
            fy_start_year=fy,
            code="G80C",
            label=f"{cfg['label']('80C')} aggregate",
            max_amount=D("150000"),
            source_note=NOTE,
        )
        for order, (
            code,
            name,
            label,
            kind,
            grp,
            mx,
            smx,
            basis,
            params,
            proof,
            help_text,
        ) in enumerate(HEADS):
            Head.objects.create(
                fy_start_year=fy,
                code=code,
                name=name,
                section_label=cfg["label"](label),
                kind=kind,
                allowed_regimes="old",
                group=group if grp else None,
                max_amount=money(mx),
                senior_max_amount=money(smx),
                senior_basis=basis,
                params=params,
                requires_proof=proof,
                order=(order + 1) * 10,
                help_text=help_text,
                source_note=NOTE,
            )


def unseed(apps, schema_editor):
    for table in (
        "tax_taxslab",
        "tax_taxsurcharge",
        "tax_deductionhead",
        "tax_deductiongroup",
        "tax_taxregime",
    ):
        schema_editor.execute(f"DELETE FROM {table}")


class Migration(migrations.Migration):
    dependencies = [("tax", "0001_initial")]
    operations = [migrations.RunPython(seed, unseed)]
