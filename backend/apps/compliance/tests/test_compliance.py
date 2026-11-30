"""Compliance outputs end to end: PF ECR, ESI, PT, LWF, TDS deposits and 24Q (with revision),
bonus, gratuity, calendar, Form 16 (admin + ESS), permissions and tenant isolation."""

from __future__ import annotations

import datetime as dt
import io
import zipfile
from decimal import Decimal as D

import pytest
from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from openpyxl import load_workbook

from apps.compliance import services
from apps.compliance.models import Filing, Form16
from apps.employees.services import update_employee
from apps.payroll import services as payroll
from apps.payroll.models import PayrollAdjustment, PayrollLine
from apps.payroll.tests.conftest import close_month
from apps.tax import services as tax
from conftest import client_for, grant

pytestmark = pytest.mark.django_db

PANS = {
    "boss": "ABCPB1234A",
    "mgr": "ABCPM1234B",
    "dev1": "ABCPD1234C",
    "dev2": "ABCPE1234D",
    "fin1": "ABCPF1234E",
    "hr": "ABCPH1234F",
}


@pytest.fixture
def org(payroll_org):
    for i, (key, pan) in enumerate(PANS.items()):
        update_employee(
            payroll_org.employees[key],
            {
                "pan": pan,
                "uan": f"10012345678{i}",
                "esi_ip_number": f"310000000{i}",
            },
        )
    payroll_org.company.tan = "BBSA12345B"
    payroll_org.company.pf_establishment_code = "ORBBS0012345000"
    payroll_org.company.save()
    tax.save_opening_balance(
        payroll_org.employees["boss"], 2026, {"months": 3, "taxable_salary": D("600000")}
    )
    return payroll_org


@pytest.fixture
def admin(org):
    user = get_user_model().objects.create_user("comp@alpha.test", "x", tenant=org.tenant)
    grant(user, "payroll_admin", org.company)
    return user


@pytest.fixture
def finance(org):
    user = get_user_model().objects.create_user("fin@alpha.test", "x", tenant=org.tenant)
    grant(user, "finance", org.company)
    return user


def lock(org, year, month):
    close_month(org, year, month)
    run = payroll.process_run(payroll.create_run(org.company, year, month))
    assert run.status == "processed", run.error
    return payroll.lock_run(payroll.review_run(run))


def amounts(run, code):
    return sum(
        PayrollLine.objects.filter(payroll_employee__run=run, code=code).values_list(
            "amount", flat=True
        ),
        D("0"),
    )


def read(filing):
    filing.file.open("rb")
    try:
        return filing.file.read()
    finally:
        filing.file.close()


# ---------------------------------------------------------------------------- PF / ESI / PT / LWF
def test_pf_ecr_matches_payroll(org, admin):
    run = lock(org, 2026, 8)
    res = client_for(admin).post(
        "/api/v1/compliance/filings/generate/",
        {"return_type": "PF_ECR", "month": "2026-08"},
        format="json",
    )
    assert res.status_code == 201, res.json()
    data = res.json()
    assert data["due_date"] == "2026-09-15"
    assert D(data["totals"]["ee_share"]) == amounts(run, "PF_EE")
    assert D(data["totals"]["amount_due"]) == sum(
        (amounts(run, c) for c in ("PF_EE", "PF_EPF_ER", "PF_EPS_ER", "PF_EDLI_ER", "PF_ADMIN_ER")),
        D("0"),
    )
    assert data["rule_versions"]["PF_EE"]["table"] == "pf"
    text = read(Filing.objects.get(public_id=data["public_id"])).decode()
    lines = text.strip().splitlines()
    assert len(lines) == int(data["totals"]["members"])
    fields = lines[0].split("#~#")
    assert len(fields) == 11 and fields[0].startswith("1001234567")
    assert all(f.isdigit() for f in fields[2:])  # whole rupees
    # UAN is not exposed in the API lines
    assert all(len(ln["uan"]) <= 4 for ln in data["lines"])


def test_pf_needs_locked_payroll_and_warns_without_uan(org, admin):
    res = client_for(admin).post(
        "/api/v1/compliance/filings/generate/",
        {"return_type": "PF_ECR", "month": "2026-08"},
        format="json",
    )
    assert res.status_code == 400 and "Lock payroll" in str(res.json())
    update_employee(org.employees["dev2"], {"uan": ""})
    lock(org, 2026, 8)
    filing = services.generate_pf(org.company, dt.date(2026, 8, 1))
    assert any("no UAN" in w for w in filing.warnings)


def test_esi_pt_lwf(org, admin):
    run = lock(org, 2026, 8)
    esi = services.generate_esi(org.company, dt.date(2026, 8, 1))
    assert D(esi.totals["employee"]) == amounts(run, "ESI_EE") > 0
    ws = load_workbook(io.BytesIO(read(esi))).active
    assert ws.cell(1, 1).value == "IP Number" and ws.max_row == 1 + int(esi.totals["members"])
    pt = services.generate_pt(org.company, "OD", dt.date(2026, 8, 1))
    assert pt.state_id == "OD" and pt.due_date == dt.date(2026, 9, 10)
    od_pt = sum(
        PayrollLine.objects.filter(
            payroll_employee__run=run, code="PT", payroll_employee__employee__branch__state_id="OD"
        ).values_list("amount", flat=True),
        D("0"),
    )
    assert D(pt.totals["amount_due"]) == od_pt
    assert pt.warnings  # no PT registration on the branch


def test_generate_mh_lwf_requires_whole_period(org):
    lock(org, 2026, 8)
    with pytest.raises(Exception, match="Lock payroll"):
        services.generate_lwf(org.company, "MH", dt.date(2026, 8, 1))


# ---------------------------------------------------------------------------- TDS and 24Q
def test_tds_deposit_24q_and_revision(org, admin):
    for m in (7, 8, 9):
        lock(org, 2026, m)
    client = client_for(admin)
    for m in (7, 8):
        tds = sum(
            PayrollLine.objects.filter(
                payroll_employee__run__company=org.company,
                payroll_employee__run__period_start=dt.date(2026, m, 1),
                code="TDS",
            ).values_list("amount", flat=True),
            D("0"),
        )
        res = client.post(
            "/api/v1/compliance/filings/tds-payment/",
            {
                "month": f"2026-{m:02d}",
                "challan_no": f"0000{m}",
                "bsr_code": "0510001",
                "amount": str(tds or 1),
                "paid_on": f"2026-{m + 1:02d}-05",
            },
            format="json",
        )
        assert res.status_code == 201, res.json()
        assert res.json()["status"] == "paid"
    res = client.post(
        "/api/v1/compliance/filings/generate/",
        {"return_type": "TDS_24Q", "month": "2026-07"},
        format="json",
    )
    assert res.status_code == 201, res.json()
    q2 = res.json()
    assert q2["due_date"] == "2026-10-31" and q2["params"] == {"fy": 2026, "quarter": 2}
    assert any("Sep 2026" in w for w in q2["warnings"])  # September challan not recorded
    wb = load_workbook(io.BytesIO(read(Filing.objects.get(public_id=q2["public_id"]))))
    assert wb.sheetnames == ["Deductor", "Challans", "Annexure I"]
    deductor = {r[0].value: r[1].value for r in wb["Deductor"].iter_rows(min_row=2)}
    assert deductor["TAN"] == "BBSA12345B" and deductor["Return type"] == "Regular"
    pans = {r[3].value for r in wb["Annexure I"].iter_rows(min_row=2)}
    assert "ABCPB1234A" in pans

    # file it, then a regeneration must be an explicit revision
    res = client.post(
        f"/api/v1/compliance/filings/{q2['public_id']}/filed/",
        {"acknowledgement_no": "TOKEN12345", "filed_on": "2026-10-20"},
        format="json",
    )
    assert res.json()["status"] == "filed"
    res = client.post(
        "/api/v1/compliance/filings/generate/",
        {"return_type": "TDS_24Q", "month": "2026-07"},
        format="json",
    )
    assert res.status_code == 400
    res = client.post(
        "/api/v1/compliance/filings/generate/",
        {"return_type": "TDS_24Q", "month": "2026-07", "revise": True},
        format="json",
    )
    assert res.status_code == 201
    revised = res.json()
    assert revised["version"] == 2 and revised["revises"] == q2["public_id"]
    assert Filing.objects.get(public_id=q2["public_id"]).status == "superseded"
    wb = load_workbook(io.BytesIO(read(Filing.objects.get(public_id=revised["public_id"]))))
    deductor = {r[0].value: r[1].value for r in wb["Deductor"].iter_rows(min_row=2)}
    assert (
        deductor["Return type"] == "Correction"
        and deductor["Original token number"] == "TOKEN12345"
    )
    # a generated (unfiled) return is simply regenerated in place
    again = services.generate_24q(org.company, 2026, 2)
    assert again.version == 2 and Filing.objects.filter(return_type="TDS_24Q").count() == 2


def test_challan_and_paid_status(org, admin):
    lock(org, 2026, 8)
    f = services.generate_pf(org.company, dt.date(2026, 8, 1))
    client = client_for(admin)
    half = (D(f.totals["amount_due"]) / 2).quantize(D("0.01"))
    res = client.post(
        f"/api/v1/compliance/filings/{f.public_id}/challans/",
        {"challan_no": "TRRN1", "amount": str(half), "paid_on": "2026-09-10"},
        format="json",
    )
    assert res.json()["status"] == "generated"
    res = client.post(
        f"/api/v1/compliance/filings/{f.public_id}/challans/",
        {
            "challan_no": "TRRN2",
            "amount": str(D(f.totals["amount_due"]) - half),
            "paid_on": "2026-09-11",
        },
        format="json",
    )
    assert res.json()["status"] == "paid" and len(res.json()["challans"]) == 2
    assert client.get(f"/api/v1/compliance/filings/{f.public_id}/download/").status_code == 200


# ---------------------------------------------------------------------------- bonus / gratuity
def test_bonus_register_and_posting(org, admin):
    for m in (4, 5):
        lock(org, 2026, m)
    client = client_for(admin)
    res = client.post(
        "/api/v1/compliance/filings/generate/",
        {"return_type": "BONUS", "month": "2026-04"},
        format="json",
    )
    assert res.status_code == 400  # no percent configured
    res = client.post(
        "/api/v1/compliance/filings/generate/",
        {"return_type": "BONUS", "month": "2026-04", "percent": "25"},
        format="json",
    )
    assert res.status_code == 400  # above the maximum
    res = client.post(
        "/api/v1/compliance/filings/generate/",
        {"return_type": "BONUS", "month": "2026-04", "percent": "8.33"},
        format="json",
    )
    assert res.status_code == 201, res.json()
    data = res.json()
    lines = {ln["employee_code"]: ln for ln in data["lines"]}
    dev1 = lines[org.employees["dev1"].employee_code]
    boss = lines[org.employees["boss"].employee_code]
    assert dev1["eligible"] is True and D(dev1["amount"]) > 0  # low paid
    assert boss["eligible"] is False
    assert data["rule_versions"]["bonus"]["table"] == "bonus_rule"
    res = client.post(
        f"/api/v1/compliance/filings/{data['public_id']}/post-bonus/",
        {"month": "2026-06"},
        format="json",
    )
    assert res.json()["employees"] == int(data["totals"]["eligible"])
    adj = PayrollAdjustment.objects.get(
        employee=org.employees["dev1"], component__code="STAT_BONUS"
    )
    assert adj.amount == D(dev1["amount"])
    res = client.post(
        f"/api/v1/compliance/filings/{data['public_id']}/post-bonus/",
        {"month": "2026-06"},
        format="json",
    )
    assert res.status_code == 400  # not twice


def test_gratuity_provision_tracks_change(org):
    first = services.gratuity_provision(org.company, dt.date(2026, 8, 1))
    boss = org.employees["boss"]
    line = first.lines.get(employee=boss)
    assert line.values["eligible"] is False and D(line.values["liability"]) > 0
    second = services.gratuity_provision(org.company, dt.date(2026, 10, 1))
    again = second.lines.get(employee=boss)
    assert D(again.values["change"]) == D(again.values["liability"]) - D(line.values["liability"])
    assert second.rule_versions["gratuity"]["table"] == "gratuity_rule"


# ---------------------------------------------------------------------------- calendar
def test_calendar_status(org, admin):
    lock(org, 2026, 8)
    services.generate_pf(org.company, dt.date(2026, 8, 1))
    res = client_for(admin).get("/api/v1/compliance/calendar/", {"fy": 2026})
    items = res.json()["items"]
    pf_aug = next(
        i for i in items if i["return_type"] == "PF_ECR" and i["period_start"] == "2026-08-01"
    )
    assert pf_aug["due_date"] == "2026-09-15" and pf_aug["filing"]
    assert pf_aug["status"] in ("generated", "overdue")
    pf_apr = next(
        i for i in items if i["return_type"] == "PF_ECR" and i["period_start"] == "2026-04-01"
    )
    assert pf_apr["status"] == "before_go_live"  # earlier months were not run on this system
    states = {i["state"] for i in items if i["state"]}
    assert states <= {"OD", "MH"}  # only branch states
    assert any(i["return_type"] == "TDS_24Q" for i in items)
    assert res.json()["unverified"]["due_dates"] > 0


# ---------------------------------------------------------------------------- Form 16
def test_form16_generate_part_a_publish_and_ess(org, admin):
    lock(org, 2026, 8)
    client = client_for(admin)
    assert (
        client.post("/api/v1/compliance/form16/generate/", {"fy": 2026}, format="json").status_code
        == 202
    )
    rows = client.get("/api/v1/compliance/form16/", {"fy": 2026}).json()["results"]
    assert len(rows) == 6 and all(
        r["has_part_b"] and r["signature_status"] == "unsigned" for r in rows
    )
    boss = next(
        r for r in rows if r["employee"]["employee_code"] == org.employees["boss"].employee_code
    )
    f16 = Form16.objects.get(public_id=boss["public_id"])
    html = read_part(f16)
    assert "Form 16" in html and "ABCPB1234A" in html and "BBSA12345B" in html

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("ABCPB1234A_2026-27.pdf", b"%PDF-1.4 part a")
        z.writestr("ZZZZZ9999Z.pdf", b"%PDF-1.4 unknown")
        z.writestr("notes.txt", b"ignored")
    res = client.post(
        "/api/v1/compliance/form16/part-a/",
        {"fy": 2026, "file": SimpleUploadedFile("a.zip", buf.getvalue())},
    )
    assert res.json() == {"matched": 1, "unmatched": ["ZZZZZ9999Z.pdf"]}

    me = client_for(org.employees["boss"].user)
    assert me.get("/api/v1/me/form16/").json() == []  # not published yet
    assert (
        client.post("/api/v1/compliance/form16/publish/", {"fy": 2026}, format="json").json()[
            "published"
        ]
        == 6
    )
    mine = me.get("/api/v1/me/form16/").json()
    assert len(mine) == 1 and mine[0]["has_part_a"]
    assert me.get(f"/api/v1/me/form16/{mine[0]['public_id']}/", {"part": "a"}).status_code == 200
    other = client_for(org.employees["dev1"].user)
    assert other.get(f"/api/v1/me/form16/{mine[0]['public_id']}/").status_code == 404
    assert Filing.objects.get(return_type="FORM16").status == "filed"


def read_part(f16):
    f16.part_b.open("rb")
    try:
        return f16.part_b.read().decode()
    finally:
        f16.part_b.close()


def test_signer_hook(org, settings):
    settings.FORM16_SIGNER = "apps.compliance.tests.test_compliance.fake_signer"
    lock(org, 2026, 8)
    services.generate_form16(org.company, 2026)
    assert set(Form16.objects.values_list("signature_status", flat=True)) == {"signed"}
    settings.FORM16_SIGNER = "apps.compliance.tests.test_compliance.broken_signer"
    services.generate_form16(org.company, 2026)
    assert set(Form16.objects.values_list("signature_status", flat=True)) == {"failed"}


def fake_signer(content: bytes, content_type: str) -> tuple[bytes, str]:
    return content + b"<!-- signed -->", "signed"


def broken_signer(content: bytes, content_type: str) -> tuple[bytes, str]:
    raise RuntimeError("token not present")


# ---------------------------------------------------------------------------- access
def test_permissions_and_isolation(org, admin, finance, org_b):
    lock(org, 2026, 8)
    f = services.generate_pf(org.company, dt.date(2026, 8, 1))
    dev = client_for(org.employees["dev1"].user)
    for url in (
        "/api/v1/compliance/filings/",
        "/api/v1/compliance/calendar/",
        "/api/v1/compliance/settings/",
    ):
        assert dev.get(url).status_code == 403
    fin = client_for(finance)
    assert fin.get("/api/v1/compliance/filings/").status_code == 200
    assert fin.get(f"/api/v1/compliance/filings/{f.public_id}/download/").status_code == 200
    assert (
        fin.post(
            "/api/v1/compliance/filings/generate/",
            {"return_type": "ESI", "month": "2026-08"},
            format="json",
        ).status_code
        == 403
    )
    other = client_for(org_b.admin)
    assert other.get(f"/api/v1/compliance/filings/{f.public_id}/").status_code == 404
    assert other.get("/api/v1/compliance/filings/").json()["results"] == []
    res = client_for(admin).patch(
        "/api/v1/compliance/settings/",
        {"responsible_person_pan": "ABCPR1234Z", "bonus_percent": "10"},
        format="json",
    )
    assert res.status_code == 200 and res.json()["responsible_person_pan_masked"].endswith("234Z")
    assert "responsible_person_pan" not in res.json()
