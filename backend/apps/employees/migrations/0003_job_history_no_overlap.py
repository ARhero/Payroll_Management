from django.db import migrations


class Migration(migrations.Migration):
    dependencies = [
        ("employees", "0002_initial"),
        ("core", "0003_db_guards"),
    ]

    operations = [
        migrations.RunSQL(
            """
            CREATE TRIGGER employees_job_history_no_overlap
                BEFORE INSERT OR UPDATE OF effective_from, effective_to, employee_id
                ON employees_job_history
                FOR EACH ROW EXECUTE FUNCTION prevent_effective_overlap('employee_id');
            """,
            "DROP TRIGGER IF EXISTS employees_job_history_no_overlap ON employees_job_history;",
        )
    ]
