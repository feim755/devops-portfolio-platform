-- Booking schema with tenant isolation.
--
-- Isolation is enforced by PostgreSQL itself (Row-Level Security), not only by
-- the application: every query runs as the unprivileged role "booking_app" and
-- only sees rows whose tenant_id equals the transaction setting app.tenant_id.
-- If the application forgets to set it, the role sees no rows at all.

CREATE EXTENSION IF NOT EXISTS btree_gist;

DO $$
BEGIN
    IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'booking_app') THEN
        -- Never a superuser and never able to bypass RLS. The password is set by migrate.py.
        CREATE ROLE booking_app LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS;
    END IF;
END
$$;

CREATE TABLE services (
    id           UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id    UUID NOT NULL,
    name         TEXT NOT NULL CHECK (length(name) BETWEEN 1 AND 120),
    duration_min INTEGER NOT NULL CHECK (duration_min BETWEEN 5 AND 480),
    price_cents  INTEGER NOT NULL CHECK (price_cents >= 0),
    created_at   TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (tenant_id, name),
    UNIQUE (tenant_id, id)
);

CREATE TABLE customers (
    id         UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id  UUID NOT NULL,
    name       TEXT NOT NULL CHECK (length(name) BETWEEN 1 AND 120),
    email      TEXT,
    phone      TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (tenant_id, id)
);

CREATE TABLE appointments (
    id          UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id   UUID NOT NULL,
    service_id  UUID NOT NULL,
    customer_id UUID NOT NULL,
    starts_at   TIMESTAMPTZ NOT NULL,
    ends_at     TIMESTAMPTZ NOT NULL CHECK (ends_at > starts_at),
    status      TEXT NOT NULL DEFAULT 'booked' CHECK (status IN ('booked', 'cancelled')),
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    -- Composite foreign keys: an appointment can only point at a service and a
    -- customer of the SAME tenant (foreign key checks ignore RLS, so without
    -- the tenant_id here one company could probe another company's ids).
    FOREIGN KEY (tenant_id, service_id)  REFERENCES services  (tenant_id, id),
    FOREIGN KEY (tenant_id, customer_id) REFERENCES customers (tenant_id, id),
    -- No double booking: two active appointments of one company cannot overlap.
    EXCLUDE USING gist (tenant_id WITH =, tstzrange(starts_at, ends_at) WITH &&)
        WHERE (status = 'booked')
);

CREATE INDEX appointments_tenant_starts ON appointments (tenant_id, starts_at);

ALTER TABLE services     ENABLE ROW LEVEL SECURITY;
ALTER TABLE customers    ENABLE ROW LEVEL SECURITY;
ALTER TABLE appointments ENABLE ROW LEVEL SECURITY;
-- FORCE also applies the policies to the table owner (superusers still bypass).
ALTER TABLE services     FORCE ROW LEVEL SECURITY;
ALTER TABLE customers    FORCE ROW LEVEL SECURITY;
ALTER TABLE appointments FORCE ROW LEVEL SECURITY;

-- current_setting(..., true) is NULL when the setting was never set and ''
-- (empty) after a transaction that set it has ended on the same connection.
-- NULLIF turns both into NULL, and "tenant_id = NULL" is never true: no setting
-- means no rows (and no "invalid uuid" error on a reused connection).
CREATE POLICY tenant_isolation ON services
    USING      (tenant_id = NULLIF(current_setting('app.tenant_id', true), '')::uuid)
    WITH CHECK (tenant_id = NULLIF(current_setting('app.tenant_id', true), '')::uuid);
CREATE POLICY tenant_isolation ON customers
    USING      (tenant_id = NULLIF(current_setting('app.tenant_id', true), '')::uuid)
    WITH CHECK (tenant_id = NULLIF(current_setting('app.tenant_id', true), '')::uuid);
CREATE POLICY tenant_isolation ON appointments
    USING      (tenant_id = NULLIF(current_setting('app.tenant_id', true), '')::uuid)
    WITH CHECK (tenant_id = NULLIF(current_setting('app.tenant_id', true), '')::uuid);

-- Least privilege: no DELETE, no schema changes.
GRANT USAGE ON SCHEMA public TO booking_app;
GRANT SELECT, INSERT, UPDATE ON services, customers, appointments TO booking_app;
