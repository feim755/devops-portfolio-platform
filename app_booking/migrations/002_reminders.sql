-- Email reminders.
--
-- The reminder job has to look at appointments of ALL companies (it runs once
-- for the whole platform, not on behalf of one company), so the usual tenant
-- isolation would hide everything from it. Instead of giving it the owner
-- account, it gets its own role with exactly the rights it needs:
--   * read services, customers and appointments (of every company)
--   * change ONE column: appointments.reminder_sent_at
-- It cannot insert, delete, or change anything else, and it cannot bypass RLS:
-- it sees other companies' rows only because a policy explicitly says so.

ALTER TABLE appointments ADD COLUMN reminder_sent_at TIMESTAMPTZ;

-- Only appointments that still wait for a reminder are looked up by the job.
CREATE INDEX appointments_reminder_due ON appointments (starts_at)
    WHERE status = 'booked' AND reminder_sent_at IS NULL;

DO $$
BEGIN
    IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'reminder_worker') THEN
        -- The password is set by migrate.py.
        CREATE ROLE reminder_worker LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS;
    END IF;
END
$$;

GRANT USAGE ON SCHEMA public TO reminder_worker;
GRANT SELECT ON services, customers, appointments TO reminder_worker;
-- Column-level privilege: the only thing this role may ever write.
GRANT UPDATE (reminder_sent_at) ON appointments TO reminder_worker;

-- Policies are OR-ed together. The existing "tenant_isolation" policy still
-- applies to everyone, these add cross-company reading for this one role.
CREATE POLICY reminder_read ON services     FOR SELECT TO reminder_worker USING (true);
CREATE POLICY reminder_read ON customers    FOR SELECT TO reminder_worker USING (true);
CREATE POLICY reminder_read ON appointments FOR SELECT TO reminder_worker USING (true);
-- It may only mark active appointments that were not reminded yet.
CREATE POLICY reminder_mark ON appointments FOR UPDATE TO reminder_worker
    USING      (status = 'booked' AND reminder_sent_at IS NULL)
    WITH CHECK (status = 'booked');
