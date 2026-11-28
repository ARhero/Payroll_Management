"""Database-level guards.

1. Audit log is append-only: UPDATE and DELETE are rejected by trigger.
2. `prevent_effective_overlap(key_column)`: reusable trigger function that rejects overlapping
   [effective_from, effective_to] ranges (inclusive, NULL = open) for the same key. Used instead
   of a btree_gist exclusion constraint so no contrib extension is required (DECISIONS D-014).
   An advisory lock per (table, key) serialises concurrent writers.
"""

from django.db import migrations

AUDIT_SQL = """
CREATE OR REPLACE FUNCTION core_audit_log_immutable() RETURNS trigger AS $$
BEGIN
    RAISE EXCEPTION 'core_audit_log is append-only (% refused)', TG_OP
        USING ERRCODE = 'insufficient_privilege';
END;
$$ LANGUAGE plpgsql;

CREATE TRIGGER core_audit_log_no_update_delete
    BEFORE UPDATE OR DELETE ON core_audit_log
    FOR EACH ROW EXECUTE FUNCTION core_audit_log_immutable();
"""

AUDIT_REVERSE = """
DROP TRIGGER IF EXISTS core_audit_log_no_update_delete ON core_audit_log;
DROP FUNCTION IF EXISTS core_audit_log_immutable();
"""

OVERLAP_SQL = """
CREATE OR REPLACE FUNCTION prevent_effective_overlap() RETURNS trigger AS $$
DECLARE
    key_col text := TG_ARGV[0];
    key_val text := to_jsonb(NEW) ->> key_col;
    clash bigint;
BEGIN
    PERFORM pg_advisory_xact_lock(hashtext(TG_TABLE_NAME || ':' || coalesce(key_val, '')));
    EXECUTE format(
        'SELECT id FROM %I WHERE %I::text = $1 AND id <> $2
           AND daterange(effective_from, effective_to, ''[]'')
            && daterange($3, $4, ''[]'') LIMIT 1',
        TG_TABLE_NAME, key_col)
    INTO clash
    USING key_val, NEW.id, NEW.effective_from, NEW.effective_to;
    IF clash IS NOT NULL THEN
        RAISE EXCEPTION 'effective date range overlaps row % in % for %=%',
            clash, TG_TABLE_NAME, key_col, key_val
            USING ERRCODE = 'exclusion_violation';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
"""

OVERLAP_REVERSE = "DROP FUNCTION IF EXISTS prevent_effective_overlap();"


class Migration(migrations.Migration):
    dependencies = [("core", "0002_initial")]

    operations = [
        migrations.RunSQL(AUDIT_SQL, AUDIT_REVERSE),
        migrations.RunSQL(OVERLAP_SQL, OVERLAP_REVERSE),
    ]
