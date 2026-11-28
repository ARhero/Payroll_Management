import pytest
from django.db import connection, transaction
from django.db.utils import DatabaseError

from apps.core import audit
from apps.core.fields import blind_index, decrypt_str, encrypt_str, mask
from apps.core.models import AuditLog
from conftest import client_for

pytestmark = pytest.mark.django_db


def test_encrypted_field_stores_ciphertext(org_a):
    emp = org_a.employees["dev1"]
    emp.pan = "ABCDE1234F"
    emp.save()
    with connection.cursor() as cur:
        cur.execute("SELECT pan FROM employees_employee WHERE id = %s", [emp.pk])
        raw = cur.fetchone()[0]
    assert "ABCDE1234F" not in raw
    emp.refresh_from_db()
    assert emp.pan == "ABCDE1234F"


def test_encrypt_round_trip_and_tamper_detection():
    token = encrypt_str("123456789012")
    assert decrypt_str(token) == "123456789012"
    with pytest.raises(ValueError, match="decrypt"):
        decrypt_str(token[:-4] + "AAAA")


def test_blind_index_normalises_and_is_purpose_bound():
    assert blind_index("abcde 1234f", "pan") == blind_index("ABCDE1234F", "pan")
    assert blind_index("ABCDE1234F", "pan") != blind_index("ABCDE1234F", "bank")
    assert blind_index("", "pan") is None


@pytest.mark.parametrize(
    ("value", "expected"),
    [("ABCDE1234F", "XXXXXX234F"), ("12", "XX"), (None, None), ("", "")],
)
def test_mask(value, expected):
    assert mask(value) == expected


def test_audit_log_is_immutable_in_model_and_database(org_a):
    entry = AuditLog.objects.filter(action="create").first()
    assert entry is not None
    with pytest.raises(PermissionError):
        entry.save()
    with pytest.raises(PermissionError):
        entry.delete()
    with (
        pytest.raises(DatabaseError, match="append-only"),
        transaction.atomic(),
        connection.cursor() as cur,
    ):
        cur.execute("UPDATE core_audit_log SET action = 'x' WHERE id = %s", [entry.pk])
    with (
        pytest.raises(DatabaseError, match="append-only"),
        transaction.atomic(),
        connection.cursor() as cur,
    ):
        cur.execute("DELETE FROM core_audit_log WHERE id = %s", [entry.pk])


def test_audit_snapshot_redacts_encrypted_values(org_a):
    emp = org_a.employees["dev1"]
    emp.pan = "ABCDE1234F"
    snap = audit.snapshot(emp)
    assert snap["pan"] == audit.REDACTED
    assert "pan_hash" not in snap


def test_api_update_records_before_after_diff_with_actor_and_ip(org_a):
    client = client_for(org_a.admin)
    res = client.patch(
        f"/api/v1/branches/{org_a.branch.public_id}/",
        {"city": "Cuttack"},
        format="json",
        REMOTE_ADDR="10.1.2.3",
        HTTP_X_REQUEST_ID="req-123",
    )
    assert res.status_code == 200
    entry = AuditLog.objects.filter(object_type="org.branch", action="update").latest("at")
    assert entry.before == {"city": ""} and entry.after == {"city": "Cuttack"}
    assert entry.actor_id == org_a.admin.pk
    assert entry.ip == "10.1.2.3" and entry.request_id == "req-123"
    assert entry.tenant_id == org_a.tenant.pk and entry.company_id == org_a.company.pk


def test_audit_log_api_is_permissioned_and_scoped(org_a, org_b):
    res = client_for(org_a.admin).get("/api/v1/audit-logs/?object_type=employees.employee")
    assert res.status_code == 200
    ids = {r["object_id"] for r in res.json()["results"]}
    assert str(org_a.employees["dev1"].public_id) in ids
    assert str(org_b.employees["dev1"].public_id) not in ids
    assert client_for(org_a.employees["dev1"].user).get("/api/v1/audit-logs/").status_code == 403
