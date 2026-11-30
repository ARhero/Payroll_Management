from django.db import migrations


class Migration(migrations.Migration):
    dependencies = [
        ("leave", "0001_initial"),
        ("core", "0003_db_guards"),
    ]

    operations = [
        migrations.RunSQL(
            """
            CREATE TRIGGER leave_policy_no_overlap
                BEFORE INSERT OR UPDATE OF effective_from, effective_to, leave_type_id
                ON leave_policy
                FOR EACH ROW EXECUTE FUNCTION prevent_effective_overlap('leave_type_id');
            """,
            "DROP TRIGGER IF EXISTS leave_policy_no_overlap ON leave_policy;",
        )
    ]
