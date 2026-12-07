"""Local-disk storage with signed, expiring download links (FILE_STORAGE=local, D-058)."""

import pytest
from django.core.files.base import ContentFile
from django.core.files.storage import default_storage
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import override_settings
from rest_framework.test import APIClient

from apps.core.storage import SALT
from conftest import client_for

pytestmark = pytest.mark.django_db


@pytest.fixture
def local_storage(tmp_path):
    storages = {
        "default": {
            "BACKEND": "apps.core.storage.SignedFileSystemStorage",
            "OPTIONS": {"location": str(tmp_path)},
        },
        "staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"},
    }
    with override_settings(STORAGES=storages, AWS_QUERYSTRING_EXPIRE=300):
        yield tmp_path


def test_signed_link_serves_the_file_without_a_session(local_storage):
    name = default_storage.save("payslips/2026/08/slip.pdf", ContentFile(b"%PDF-1.7 slip"))
    url = default_storage.url(name)
    assert url.startswith("/api/v1/files/") and "slip" not in url  # the name is not readable

    res = APIClient().get(url)  # no login: the token is the permission, like an S3 link
    assert res.status_code == 200
    assert b"".join(res.streaming_content) == b"%PDF-1.7 slip"
    assert res["Content-Type"] == "application/pdf"
    assert res["Content-Disposition"].startswith("inline")
    assert res["X-Content-Type-Options"] == "nosniff"
    assert "no-store" in res["Cache-Control"]
    assert res["Content-Security-Policy"] == "frame-ancestors 'none'"


def test_tampered_or_forged_link_is_refused(local_storage):
    from django.core import signing

    name = default_storage.save("a.pdf", ContentFile(b"%PDF a"))
    default_storage.save("b.pdf", ContentFile(b"%PDF b"))
    url = default_storage.url(name)
    assert APIClient().get(url[:-3] + "xx/").status_code == 404
    # signed with another salt (or another server's key) is not accepted
    forged = signing.dumps("b.pdf", salt="something-else")
    assert APIClient().get(f"/api/v1/files/{forged}/").status_code == 404
    assert APIClient().get(f"/api/v1/files/{signing.dumps(123, salt=SALT)}/").status_code == 404


def test_link_expires(local_storage):
    name = default_storage.save("a.pdf", ContentFile(b"%PDF a"))
    url = default_storage.url(name)
    with override_settings(AWS_QUERYSTRING_EXPIRE=-1):
        assert APIClient().get(url).status_code == 404


def test_deleted_file_is_not_found(local_storage):
    name = default_storage.save("a.pdf", ContentFile(b"%PDF a"))
    url = default_storage.url(name)
    default_storage.delete(name)
    assert APIClient().get(url).status_code == 404


def test_html_is_sandboxed_and_other_types_download(local_storage):
    html = default_storage.url(default_storage.save("slip.html", ContentFile(b"<p>slip</p>")))
    res = APIClient().get(html)
    assert res.status_code == 200
    assert res["Content-Security-Policy"].startswith("sandbox")
    assert "script" not in res["Content-Security-Policy"]

    for name in ("x.svg", "x.js", "resume.docx"):
        res = APIClient().get(default_storage.url(default_storage.save(name, ContentFile(b"x"))))
        assert res["Content-Type"] == "application/octet-stream"
        assert res["Content-Disposition"].startswith("attachment")


def test_api_download_link_works_and_other_tenants_get_no_link(local_storage, org_a, org_b):
    emp = org_a.employees["dev1"]
    client = client_for(emp.user)
    url = f"/api/v1/employees/{emp.public_id}/documents/"
    pdf = SimpleUploadedFile("pan.pdf", b"%PDF-1.7 pan", content_type="application/pdf")
    doc_id = client.post(
        url, {"doc_type": "pan", "title": "PAN", "file": pdf}, format="multipart"
    ).json()["public_id"]

    link = client.get(f"{url}{doc_id}/download/").json()["url"]
    res = APIClient().get(link)
    assert res.status_code == 200
    assert b"".join(res.streaming_content) == b"%PDF-1.7 pan"

    # cross-tenant: org B's admin cannot obtain a link for org A's document
    admin_b = client_for(org_b.employees["hr"].user)
    assert admin_b.get(f"{url}{doc_id}/download/").status_code == 404
