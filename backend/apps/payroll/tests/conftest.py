import datetime as dt
from decimal import Decimal

import pytest

from apps.attendance import services as attendance
from apps.attendance.models import AttendanceSummary
from apps.employees.services import save_bank_account
from apps.payroll import services
from apps.payroll.models import SalaryStructure


def close_month(org, year, month, paid=None, lop=Decimal("0"), ot_minutes=0):
    """Lock attendance for a month and set everyone's paid days (tests don't create punches)."""
    period = attendance.lock_period(org.company, year, month, force=True)
    days = (period.period_end - period.period_start).days + 1
    AttendanceSummary.objects.filter(period=period).update(
        paid_days=Decimal(days) - lop if paid is None else paid, lop_days=lop, ot_minutes=ot_minutes
    )
    return period


@pytest.fixture
def payroll_org(org_a):
    services.ensure_setup(org_a.company)
    structure = SalaryStructure.objects.get(company=org_a.company, name="Standard")
    org_a.structure = structure
    # everyone gets a salary from joining; dev1 is low paid (ESI), boss is high paid
    for key, ctc in {
        "boss": "2400000",
        "mgr": "1200000",
        "dev1": "216000",
        "dev2": "600000",
        "fin1": "480000",
        "hr": "720000",
    }.items():
        e = org_a.employees[key]
        e.date_of_birth = dt.date(1990, 5, 1)
        e.save()
        services.assign_salary(e, structure, Decimal(ctc), e.date_of_joining, "join")
        save_bank_account(
            e, {"account_number": f"5000{e.pk:08d}", "ifsc": "HDFC0001234", "is_primary": True}
        )
    return org_a
