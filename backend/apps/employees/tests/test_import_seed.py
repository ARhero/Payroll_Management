import io

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from openpyxl import Workbook, load_workbook

from apps.core.models import ImportJob, Tenant
from apps.employees.models import BankAccount, Employee
from conftest import client_for

pytestmark = pytest.mark.django_db

XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def workbook(rows):
    wb = Workbook()
    ws = wb.active
    ws.title = "data"
    for row in rows:
        ws.append(row)
    buf = io.BytesIO()
    wb.save(buf)
    return SimpleUploadedFile("employees.xlsx", buf.getvalue(), content_type=XLSX)


HEADERS = [
    "employee_code",
    "first_name*",
    "last_name",
    "gender*",
    "date_of_joining*",
    "branch_code*",
    "department_code*",
    "designation*",
    "manager_employee_code",
    "pan",
    "bank_account_number",
    "bank_ifsc",
    "create_login",
    "work_email",
]


def test_template_has_required_columns(org_a):
    res = client_for(org_a.admin).get("/api/v1/imports/templates/employees/")
    assert res.status_code == 200
    ws = load_workbook(io.BytesIO(res.content))["data"]
    headers = [c.value for c in ws[1]]
    assert "first_name*" in headers and "date_of_joining*" in headers
    kinds = client_for(org_a.admin).get("/api/v1/imports/kinds/").json()
    assert {"kind": "employees", "title": "Employees"} in kinds


def test_import_good_and_bad_rows_produces_error_report(org_a, django_capture_on_commit_callbacks):
    rows = [
        HEADERS,
        [
            "",
            "Rohan",
            "Das",
            "male",
            "01-05-2026",
            "BBS",
            "ENG",
            "Engineer",
            "ALP0002",
            "AAAPD1234K",
            "123456789012",
            "SBIN0001234",
            "yes",
            "rohan@alpha.test",
        ],
        [
            "IMP-2",
            "Kavya",
            "Iyer",
            "Female",
            "2026-05-02",
            "pun",
            "FIN",
            "engineer",
            "",
            "",
            "",
            "",
            "",
            "",
        ],
        [
            "IMP-3",
            "Bad",
            "Row",
            "male",
            "31-02-2026",
            "BBS",
            "ENG",
            "Engineer",
            "",
            "",
            "",
            "",
            "",
            "",
        ],
        [
            "IMP-4",
            "No",
            "Branch",
            "male",
            "01-05-2026",
            "XXX",
            "ENG",
            "Engineer",
            "",
            "",
            "",
            "",
            "",
            "",
        ],
        [
            "IMP-5",
            "Bad",
            "Pan",
            "male",
            "01-05-2026",
            "BBS",
            "ENG",
            "Engineer",
            "",
            "12",
            "",
            "",
            "",
            "",
        ],
        [None] * len(HEADERS),  # blank rows are skipped
    ]
    with django_capture_on_commit_callbacks(execute=True):
        res = client_for(org_a.employees["hr"].user).post(
            "/api/v1/imports/", {"kind": "employees", "file": workbook(rows)}, format="multipart"
        )
    assert res.status_code == 202, res.json()
    job = ImportJob.objects.get()
    assert (job.status, job.total_rows, job.success_rows, job.error_rows) == (
        "completed_with_errors",
        5,
        2,
        3,
    )
    assert {e["line"] for e in job.errors} == {4, 5, 6}
    rohan = Employee.objects.get(first_name="Rohan")
    assert rohan.reporting_manager.employee_code == "ALP0002"
    assert rohan.user.email == "rohan@alpha.test"
    assert BankAccount.objects.filter(employee=rohan, is_primary=True).exists()
    assert Employee.objects.get(employee_code="IMP-2").branch == org_a.branch2
    err = load_workbook(io.BytesIO(job.error_file.read()))["errors"]
    assert err.max_row == 4 and err.cell(1, err.max_column).value == "error"


def test_missing_required_columns_fails_the_job(org_a, django_capture_on_commit_callbacks):
    with django_capture_on_commit_callbacks(execute=True):
        client_for(org_a.admin).post(
            "/api/v1/imports/",
            {"kind": "employees", "file": workbook([["first_name"], ["X"]])},
            format="multipart",
        )
    job = ImportJob.objects.get()
    assert job.status == "failed" and "missing required columns" in job.message


def test_import_rejects_unknown_kind_and_bad_file(org_a):
    client = client_for(org_a.admin)
    assert (
        client.post(
            "/api/v1/imports/", {"kind": "nope", "file": workbook([["a"]])}, format="multipart"
        ).status_code
        == 400
    )
    txt = SimpleUploadedFile("x.txt", b"hello")
    assert (
        client.post(
            "/api/v1/imports/", {"kind": "employees", "file": txt}, format="multipart"
        ).status_code
        == 400
    )
    assert (
        client_for(org_a.employees["dev1"].user)
        .post(
            "/api/v1/imports/", {"kind": "employees", "file": workbook([["a"]])}, format="multipart"
        )
        .status_code
        == 403
    )


def test_seed_demo_creates_data_and_is_idempotent():
    call_command("seed_demo", stdout=io.StringIO())
    assert Tenant.objects.filter(slug="kalinga-group-demo").exists()
    total = Employee.objects.count()
    assert 140 <= total <= 160
    assert Employee.objects.values("branch__state_id").distinct().count() == 3
    assert Employee.objects.filter(branch__state_id="OD").exists()
    out = io.StringIO()
    call_command("seed_demo", stdout=out)
    assert "already exists" in out.getvalue()
    assert Employee.objects.count() == total
