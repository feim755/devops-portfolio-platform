-- Backups.
--
-- A backup has to read the data of ALL companies, but the usual tenant
-- isolation (row-level security) would hide everything from it. Instead of
-- giving the backup job the owner account, it gets its own role:
--   * it can READ every table (pg_read_all_data)
--   * it bypasses row-level security, so the dump is complete
--   * it cannot insert, update, delete or change anything, and it is not a superuser
-- Compare with "reminder_worker" (migration 002), which sees other companies' rows
-- only through explicit policies. A dump needs everything, so bypassing is the honest choice.

DO $$
BEGIN
    IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'backup_worker') THEN
        -- The password is set by migrate.py.
        CREATE ROLE backup_worker LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE BYPASSRLS;
    END IF;
END
$$;

GRANT pg_read_all_data TO backup_worker;
