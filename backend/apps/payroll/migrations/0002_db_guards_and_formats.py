"""Payroll database guards and system bank-file formats.

- Employee salaries must not overlap (prevent_effective_overlap, D-014).
- Once a run is locked, paid or reversed its employee rows and lines are frozen; only the
  hold-release flag may change (D-031). Corrections are reversal runs or arrears.
"""

from django.db import migrations

GUARD_SQL = """
CREATE OR REPLACE FUNCTION payroll_run_is_final(run_id bigint) RETURNS boolean AS $$
    SELECT status IN ('locked', 'paid', 'reversed') FROM payroll_run WHERE id = run_id;
$$ LANGUAGE sql STABLE;

CREATE OR REPLACE FUNCTION payroll_employee_guard() RETURNS trigger AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        IF payroll_run_is_final(OLD.run_id) THEN
            RAISE EXCEPTION 'payroll run % is locked', OLD.run_id USING ERRCODE = 'check_violation';
        END IF;
        RETURN OLD;
    END IF;
    IF payroll_run_is_final(OLD.run_id) AND (
        (to_jsonb(NEW) - 'hold_released' - 'updated_at' - 'updated_by_id')
        IS DISTINCT FROM (to_jsonb(OLD) - 'hold_released' - 'updated_at' - 'updated_by_id')
    ) THEN
        RAISE EXCEPTION 'payroll run % is locked', OLD.run_id USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

CREATE OR REPLACE FUNCTION payroll_line_guard() RETURNS trigger AS $$
DECLARE
    pe_id bigint := CASE WHEN TG_OP = 'INSERT' THEN NEW.payroll_employee_id ELSE OLD.payroll_employee_id END;
    run bigint;
BEGIN
    SELECT run_id INTO run FROM payroll_run_employee WHERE id = pe_id;
    IF run IS NOT NULL AND payroll_run_is_final(run) THEN
        RAISE EXCEPTION 'payroll run % is locked', run USING ERRCODE = 'check_violation';
    END IF;
    RETURN CASE WHEN TG_OP = 'DELETE' THEN OLD ELSE NEW END;
END;
$$ LANGUAGE plpgsql;

CREATE TRIGGER payroll_run_employee_locked BEFORE UPDATE OR DELETE ON payroll_run_employee
    FOR EACH ROW EXECUTE FUNCTION payroll_employee_guard();
CREATE TRIGGER payroll_line_locked BEFORE INSERT OR UPDATE OR DELETE ON payroll_line
    FOR EACH ROW EXECUTE FUNCTION payroll_line_guard();
CREATE TRIGGER payroll_employee_salary_no_overlap
    BEFORE INSERT OR UPDATE OF effective_from, effective_to, employee_id ON payroll_employee_salary
    FOR EACH ROW EXECUTE FUNCTION prevent_effective_overlap('employee_id');
"""

GUARD_REVERSE = """
DROP TRIGGER IF EXISTS payroll_run_employee_locked ON payroll_run_employee;
DROP TRIGGER IF EXISTS payroll_line_locked ON payroll_line;
DROP TRIGGER IF EXISTS payroll_employee_salary_no_overlap ON payroll_employee_salary;
DROP FUNCTION IF EXISTS payroll_employee_guard();
DROP FUNCTION IF EXISTS payroll_line_guard();
DROP FUNCTION IF EXISTS payroll_run_is_final(bigint);
"""

GENERIC = [
    {"header": "Employee Code", "field": "employee_code"},
    {"header": "Employee Name", "field": "name"},
    {"header": "Account Number", "field": "account_number"},
    {"header": "IFSC", "field": "ifsc"},
    {"header": "Bank", "field": "bank_name"},
    {"header": "Amount", "field": "amount"},
    {"header": "Narration", "field": "narration"},
]
# Illustrative bulk-upload layouts. Confirm the exact layout with the bank before use.
NEFT_STYLE = [
    {"header": "Transaction Type", "value": "NEFT"},
    {"header": "Debit Account", "field": "debit_account_number"},
    {"header": "Beneficiary Account", "field": "account_number"},
    {"header": "Beneficiary Name", "field": "name"},
    {"header": "Amount", "field": "amount"},
    {"header": "Value Date", "field": "payment_date"},
    {"header": "IFSC", "field": "ifsc"},
    {"header": "Remarks", "field": "narration"},
    {"header": "Email", "field": "email"},
]


def seed_formats(apps, schema_editor):
    BankFileFormat = apps.get_model("payroll", "BankFileFormat")
    BankFileFormat.objects.create(code="generic_csv", name="Generic CSV", columns=GENERIC)
    BankFileFormat.objects.create(
        code="neft_bulk", name="NEFT bulk upload (generic layout)", columns=NEFT_STYLE
    )
    BankFileFormat.objects.create(
        code="neft_bulk_pipe",
        name="NEFT bulk upload, pipe separated",
        columns=NEFT_STYLE,
        delimiter="|",
        include_header=False,
        date_format="%d/%m/%Y",
        file_extension="txt",
    )


class Migration(migrations.Migration):
    dependencies = [("payroll", "0001_initial"), ("core", "0003_db_guards")]

    operations = [
        migrations.RunSQL(GUARD_SQL, GUARD_REVERSE),
        migrations.RunPython(seed_formats, migrations.RunPython.noop),
    ]
