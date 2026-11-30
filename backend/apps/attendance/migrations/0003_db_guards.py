"""Database guards for attendance (see DECISIONS D-014 and D-024).

- shift assignments must not overlap per employee;
- a locked attendance day cannot be changed or deleted while it stays locked
  (unlocking flips only the flag, which the trigger allows).
"""

from django.db import migrations

LOCK_SQL = """
CREATE OR REPLACE FUNCTION attendance_day_locked_guard() RETURNS trigger AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        IF OLD.is_locked THEN
            RAISE EXCEPTION 'attendance day % is locked', OLD.id USING ERRCODE = 'check_violation';
        END IF;
        RETURN OLD;
    END IF;
    IF OLD.is_locked AND NEW.is_locked THEN
        RAISE EXCEPTION 'attendance day % is locked', OLD.id USING ERRCODE = 'check_violation';
    END IF;
    IF OLD.is_locked AND NOT NEW.is_locked AND (
        NEW.status IS DISTINCT FROM OLD.status
        OR NEW.paid_days IS DISTINCT FROM OLD.paid_days
        OR NEW.lop_days IS DISTINCT FROM OLD.lop_days
    ) THEN
        RAISE EXCEPTION 'unlock attendance day % before changing it', OLD.id
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

CREATE TRIGGER attendance_day_locked
    BEFORE UPDATE OR DELETE ON attendance_day
    FOR EACH ROW EXECUTE FUNCTION attendance_day_locked_guard();
"""

LOCK_REVERSE = """
DROP TRIGGER IF EXISTS attendance_day_locked ON attendance_day;
DROP FUNCTION IF EXISTS attendance_day_locked_guard();
"""


class Migration(migrations.Migration):
    dependencies = [
        ("attendance", "0002_initial"),
        ("core", "0003_db_guards"),
    ]

    operations = [
        migrations.RunSQL(
            """
            CREATE TRIGGER attendance_shift_assignment_no_overlap
                BEFORE INSERT OR UPDATE OF effective_from, effective_to, employee_id
                ON attendance_shift_assignment
                FOR EACH ROW EXECUTE FUNCTION prevent_effective_overlap('employee_id');
            """,
            "DROP TRIGGER IF EXISTS attendance_shift_assignment_no_overlap"
            " ON attendance_shift_assignment;",
        ),
        migrations.RunSQL(LOCK_SQL, LOCK_REVERSE),
    ]
