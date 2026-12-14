"""Tests of the booking service against a real PostgreSQL (Row-Level Security is a
database feature, so a fake would prove nothing).

Skipped unless TEST_DB_HOST is set. Locally:
    TEST_DB_HOST=localhost TEST_DB_USER=postgres TEST_DB_PASSWORD=... pytest tests/test_booking_db.py
"""

import datetime
import importlib.util
import os
import shutil
import subprocess
import uuid

import jwt
import psycopg2
import psycopg2.errors as pg_errors
import pytest
from helpers import ROOT, load_app

pytestmark = pytest.mark.skipif(not os.getenv("TEST_DB_HOST"), reason="needs PostgreSQL (set TEST_DB_HOST)")

SECRET = "test-secret-with-more-than-16-chars"
APP_PASSWORD = "test-app-password-123"
REMINDER_PASSWORD = "test-reminder-password-123"
BACKUP_PASSWORD = "test-backup-password-123"


def admin_args(dbname="postgres"):
    return {
        "host": os.getenv("TEST_DB_HOST"),
        "port": os.getenv("TEST_DB_PORT", "5432"),
        "user": os.getenv("TEST_DB_USER", "postgres"),
        "password": os.getenv("TEST_DB_PASSWORD", ""),
        "dbname": dbname,
    }


def app_args(dbname):
    return {
        **admin_args(dbname),
        "host": os.getenv("TEST_APP_HOST", os.getenv("TEST_DB_HOST")),
        "user": "booking_app",
        "password": APP_PASSWORD,
    }


def load_migrate():
    spec = importlib.util.spec_from_file_location("booking_migrate", ROOT / "app_booking" / "migrate.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def dbname():
    """A fresh database with the migrations applied."""
    name = f"booking_test_{uuid.uuid4().hex[:8]}"
    root = psycopg2.connect(**admin_args())
    root.autocommit = True
    root.cursor().execute(f"CREATE DATABASE {name}")
    conn = psycopg2.connect(**admin_args(name))
    try:
        migrate = load_migrate().migrate
        assert migrate(conn, APP_PASSWORD, REMINDER_PASSWORD, BACKUP_PASSWORD) == [
            "001_init.sql",
            "002_reminders.sql",
            "003_backup.sql",
        ]
        # running it again does nothing
        assert migrate(conn, APP_PASSWORD, REMINDER_PASSWORD, BACKUP_PASSWORD) == []
    finally:
        conn.close()
    yield name
    root.cursor().execute(f"DROP DATABASE {name} WITH (FORCE)")
    root.close()


@pytest.fixture(scope="module")
def booking(dbname):
    """The booking app configured like in production: connecting as booking_app."""
    mp = pytest.MonkeyPatch()
    args = app_args(dbname)
    mp.setenv("DB_HOST", args["host"])
    mp.setenv("DB_PORT", str(args["port"]))
    mp.setenv("DB_NAME", dbname)
    mp.setenv("DB_USER", "booking_app")
    mp.setenv("DB_PASSWORD", APP_PASSWORD)
    mp.setenv("JWT_SECRET", SECRET)
    yield load_app("booking")
    mp.undo()


def token(tenant_id, role="owner"):
    exp = datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(hours=1)
    claims = {"iss": "auth-service", "sub": str(uuid.uuid4()), "tid": tenant_id, "role": role, "exp": exp}
    return jwt.encode(claims, SECRET, algorithm="HS256")


class Company:
    """A test company: a tenant id plus a client that sends its token."""

    def __init__(self, module, role="owner"):
        self.id = str(uuid.uuid4())
        self.client = module.app.test_client()
        self.headers = {"Authorization": f"Bearer {token(self.id, role)}"}

    def get(self, path):
        return self.client.get(path, headers=self.headers)

    def post(self, path, body=None):
        return self.client.post(path, json=body or {}, headers=self.headers)

    def service(self, name="Haircut", minutes=30):
        resp = self.post("/api/v1/booking/services", {"name": name, "duration_min": minutes, "price_cents": 2500})
        assert resp.status_code == 201, resp.get_json()
        return resp.get_json()["id"]

    def customer(self, name="Ana", email="ana@example.com"):
        body = {"name": name} if email is None else {"name": name, "email": email}
        resp = self.post("/api/v1/booking/customers", body)
        assert resp.status_code == 201, resp.get_json()
        return resp.get_json()["id"]

    def book(self, service_id, customer_id, starts_at):
        return self.post(
            "/api/v1/booking/appointments",
            {"service_id": service_id, "customer_id": customer_id, "starts_at": starts_at},
        )


@pytest.fixture
def salon(booking):
    return Company(booking)


@pytest.fixture
def garage(booking):
    return Company(booking)


# ------------------------------------------- the database itself enforces isolation


def test_app_role_is_neither_superuser_nor_able_to_bypass_rls(dbname):
    conn = psycopg2.connect(**admin_args(dbname))
    cur = conn.cursor()
    cur.execute("SELECT rolsuper, rolbypassrls FROM pg_roles WHERE rolname = 'booking_app'")
    assert cur.fetchone() == (False, False)
    conn.close()


def test_rls_at_sql_level(dbname):
    """Straight SQL as booking_app, with no application code in between."""
    a, b = str(uuid.uuid4()), str(uuid.uuid4())
    conn = psycopg2.connect(**app_args(dbname))
    cur = conn.cursor()

    cur.execute("SELECT set_config('app.tenant_id', %s, true)", (a,))
    cur.execute("INSERT INTO services (tenant_id, name, duration_min, price_cents) VALUES (%s, 'x', 30, 0)", (a,))
    conn.commit()

    cur.execute("SELECT set_config('app.tenant_id', %s, true)", (a,))
    cur.execute("SELECT count(*) FROM services")
    assert cur.fetchone()[0] == 1
    conn.commit()

    cur.execute("SELECT set_config('app.tenant_id', %s, true)", (b,))
    cur.execute("SELECT count(*) FROM services")
    assert cur.fetchone()[0] == 0  # another company sees nothing
    conn.commit()

    # Same connection, new transaction, setting forgotten: no rows and no error.
    cur.execute("SELECT count(*) FROM services")
    assert cur.fetchone()[0] == 0
    conn.commit()

    # Writing a row for another company is refused by the database.
    cur.execute("SELECT set_config('app.tenant_id', %s, true)", (b,))
    with pytest.raises(pg_errors.InsufficientPrivilege):
        cur.execute("INSERT INTO services (tenant_id, name, duration_min, price_cents) VALUES (%s, 'y', 30, 0)", (a,))
    conn.rollback()

    # And the role cannot switch the protection off or delete anything.
    with pytest.raises(pg_errors.InsufficientPrivilege):
        cur.execute("ALTER TABLE services DISABLE ROW LEVEL SECURITY")
    conn.rollback()
    with pytest.raises(pg_errors.InsufficientPrivilege):
        cur.execute("DELETE FROM services")
    conn.close()


# ------------------------------------------------------------------- the API


def test_a_company_sees_only_its_own_data(salon, garage):
    salon.service("Haircut")
    salon.customer("Ana")
    garage.service("Oil change")

    assert [s["name"] for s in salon.get("/api/v1/booking/services").get_json()] == ["Haircut"]
    assert [s["name"] for s in garage.get("/api/v1/booking/services").get_json()] == ["Oil change"]
    assert garage.get("/api/v1/booking/customers").get_json() == []


def test_cannot_book_another_companys_service_or_customer(salon, garage):
    salon_service, salon_customer = salon.service(), salon.customer()
    garage_service, garage_customer = garage.service("Oil change"), garage.customer("Ivan")
    when = "2026-12-10T10:00:00+02:00"

    assert garage.book(salon_service, garage_customer, when).status_code == 404  # service looks missing
    assert garage.book(garage_service, salon_customer, when).status_code == 404  # customer looks missing
    assert garage.book(garage_service, garage_customer, when).status_code == 201


def test_double_booking_is_refused_and_cancelling_frees_the_slot(salon):
    service, customer = salon.service(minutes=60), salon.customer()
    first = salon.book(service, customer, "2026-12-10T10:00:00+02:00")
    assert first.status_code == 201
    assert first.get_json()["ends_at"] == "2026-12-10T11:00:00+02:00"

    assert salon.book(service, customer, "2026-12-10T10:30:00+02:00").status_code == 409  # overlaps
    assert salon.book(service, customer, "2026-12-10T11:00:00+02:00").status_code == 201  # starts at the end: fine

    cancel = salon.post(f"/api/v1/booking/appointments/{first.get_json()['id']}/cancel")
    assert cancel.status_code == 200
    # The cancelled 10:00-11:00 slot is free again (the 11:00 booking is still there).
    assert salon.book(service, customer, "2026-12-10T10:00:00+02:00").status_code == 201
    assert salon.book(service, customer, "2026-12-10T10:30:00+02:00").status_code == 409


def test_two_companies_can_book_the_same_time(salon, garage):
    when = "2026-12-10T10:00:00+02:00"
    assert salon.book(salon.service(), salon.customer(), when).status_code == 201
    assert garage.book(garage.service("Oil change"), garage.customer("Ivan"), when).status_code == 201


def test_cannot_cancel_another_companys_appointment(salon, garage):
    booked = salon.book(salon.service(), salon.customer(), "2026-12-10T10:00:00+02:00").get_json()
    assert garage.post(f"/api/v1/booking/appointments/{booked['id']}/cancel").status_code == 404
    assert salon.post(f"/api/v1/booking/appointments/{booked['id']}/cancel").status_code == 200


def test_duplicate_service_name_and_validation(salon):
    salon.service("Haircut")
    dup = salon.post("/api/v1/booking/services", {"name": "Haircut", "duration_min": 30, "price_cents": 1})
    assert dup.status_code == 409
    assert salon.post("/api/v1/booking/services", {"name": "x", "duration_min": 1, "price_cents": 1}).status_code == 400
    assert salon.post("/api/v1/booking/services", {"name": "", "duration_min": 30, "price_cents": 1}).status_code == 400
    assert salon.book("not-a-uuid", "nope", "2026-12-10T10:00:00+02:00").status_code == 400
    service, customer = salon.service("Color"), salon.customer()
    assert salon.book(service, customer, "2026-12-10T10:00:00").status_code == 400  # no timezone
    assert salon.book(service, customer, "tomorrow").status_code == 400


def test_roles_and_tokens(booking):
    staff = Company(booking, role="staff")
    assert staff.post("/api/v1/booking/services", {"name": "x", "duration_min": 30, "price_cents": 1}).status_code == 403
    assert staff.get("/api/v1/booking/services").status_code == 200  # staff can look
    assert staff.customer("Walk-in")  # and add customers

    client = booking.app.test_client()
    assert client.get("/api/v1/booking/services").status_code == 401
    assert client.get("/api/v1/booking/services", headers={"Authorization": "Bearer garbage"}).status_code == 401
    forged = jwt.encode(
        {"iss": "auth-service", "sub": "u", "tid": str(uuid.uuid4()), "role": "owner",
         "exp": datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(hours=1)},
        "an-attacker-secret-of-some-length", algorithm="HS256")
    assert client.get("/api/v1/booking/services", headers={"Authorization": f"Bearer {forged}"}).status_code == 401
    not_a_uuid = jwt.encode(
        {"iss": "auth-service", "sub": "u", "tid": "' OR 1=1 --", "role": "owner",
         "exp": datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(hours=1)},
        SECRET, algorithm="HS256")
    assert client.get("/api/v1/booking/services", headers={"Authorization": f"Bearer {not_a_uuid}"}).status_code == 401


def test_health_and_ready(booking):
    client = booking.app.test_client()
    assert client.get("/health").status_code == 200
    assert client.get("/ready").status_code == 200


# ------------------------------------------------------------ email reminders


def load_reminder():
    spec = importlib.util.spec_from_file_location("reminder_job", ROOT / "app_reminder" / "reminder.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def reminder():
    return load_reminder()


@pytest.fixture
def worker(dbname):
    """A connection as the reminder_worker role, like the CronJob has."""
    conn = psycopg2.connect(**{**app_args(dbname), "user": "reminder_worker", "password": REMINDER_PASSWORD})
    yield conn
    conn.close()


def hours_from_now(hours):
    return (datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(hours=hours)).isoformat()


def run_job(reminder, worker, fail_for=(), **kwargs):
    """Run the job with a fake mailbox. Returns (sent, failed, recipients)."""
    outbox = []

    def send(msg):
        if msg["To"] in fail_for:
            raise ConnectionError("smtp server is down")
        outbox.append(msg)

    sent, failed = reminder.send_due(worker, send, **kwargs)
    return sent, failed, [m["To"] for m in outbox], outbox


def test_reminders_go_to_every_company_and_only_once(reminder, worker, salon, garage):
    a, b = f"{uuid.uuid4().hex[:8]}@salon.test", f"{uuid.uuid4().hex[:8]}@garage.test"
    assert salon.book(salon.service(), salon.customer(email=a), hours_from_now(5)).status_code == 201
    assert garage.book(garage.service("Oil change"), garage.customer("Ivan", email=b), hours_from_now(6)).status_code == 201

    _, failed, to, outbox = run_job(reminder, worker)
    assert failed == 0
    assert a in to and b in to  # the job sees all companies, which no company can do

    mail = next(m for m in outbox if m["To"] == a)
    assert "Haircut" in mail["Subject"]
    assert "Haircut" in mail.get_content()

    # Second run: everything was marked, nobody gets the same reminder again.
    _, _, to_again, _ = run_job(reminder, worker)
    assert a not in to_again and b not in to_again


def test_only_the_right_appointments_are_reminded(reminder, worker, dbname, salon):
    ok, too_far, cancelled, no_email, past = (f"{n}-{uuid.uuid4().hex[:6]}@salon.test" for n in
                                              ("ok", "far", "cancelled", "none", "past"))
    service = salon.service(minutes=15)
    salon.book(service, salon.customer("Ok", ok), hours_from_now(3))
    salon.book(service, salon.customer("Far", too_far), hours_from_now(30))
    gone = salon.book(service, salon.customer("Gone", cancelled), hours_from_now(4)).get_json()
    assert salon.post(f"/api/v1/booking/appointments/{gone['id']}/cancel").status_code == 200
    salon.book(service, salon.customer("Nobody", None), hours_from_now(7))
    salon.book(service, salon.customer("Past", past), hours_from_now(-5))

    _, _, to, _ = run_job(reminder, worker)
    assert ok in to
    assert too_far not in to  # more than 24 hours away
    assert cancelled not in to
    assert no_email not in to
    assert past not in to  # already happened


def test_a_failing_email_is_not_marked_and_does_not_block_the_others(reminder, worker, salon):
    broken, fine = f"broken-{uuid.uuid4().hex[:6]}@salon.test", f"fine-{uuid.uuid4().hex[:6]}@salon.test"
    service = salon.service(minutes=15)
    salon.book(service, salon.customer("Broken", broken), hours_from_now(8))
    salon.book(service, salon.customer("Fine", fine), hours_from_now(9))

    _, failed, to, _ = run_job(reminder, worker, fail_for={broken})
    assert failed >= 1
    assert fine in to and broken not in to

    # The mail server is back: the next run retries the one that failed.
    _, failed, to, _ = run_job(reminder, worker)
    assert broken in to and failed == 0


def test_two_workers_never_take_the_same_appointment(reminder, dbname, salon):
    """FOR UPDATE SKIP LOCKED: a row held by one run is skipped by another."""
    email = f"lock-{uuid.uuid4().hex[:6]}@salon.test"
    salon.book(salon.service(minutes=15), salon.customer("Lock", email), hours_from_now(10))
    args = {**app_args(dbname), "user": "reminder_worker", "password": REMINDER_PASSWORD}
    first = psycopg2.connect(**args)
    # If SKIP LOCKED were missing, the second run would wait for the lock: fail fast instead of hanging.
    second = psycopg2.connect(**args, options="-c lock_timeout=3000")
    try:
        seen = []
        # The first run is "in the middle of sending" (row locked, not committed yet).
        while True:
            cur = first.cursor()
            cur.execute(reminder.DUE_SQL, (24, []))
            row = cur.fetchone()
            if row is None or row[4] == email:
                break
            cur.execute(reminder.MARK_SQL, (row[1], row[0]))
            first.commit()
        assert row is not None and row[4] == email  # the first run holds our row
        _, _, to, _ = run_job(reminder, second)
        seen.extend(to)
        assert email not in seen  # the second run skipped it instead of waiting or duplicating
        first.rollback()
    finally:
        first.close()
        second.close()


def test_reminder_role_has_only_the_rights_it_needs(dbname, worker, salon):
    cur = worker.cursor()
    cur.execute("SELECT rolsuper, rolbypassrls FROM pg_roles WHERE rolname = 'reminder_worker'")
    assert cur.fetchone() == (False, False)
    booked = salon.book(salon.service(), salon.customer(), hours_from_now(2)).get_json()

    for statement in (
        "UPDATE appointments SET status = 'cancelled'",  # only reminder_sent_at is writable
        "UPDATE appointments SET starts_at = now()",
        "UPDATE customers SET email = 'x@y.z'",
        "DELETE FROM appointments",
        "INSERT INTO services (tenant_id, name, duration_min, price_cents) VALUES (gen_random_uuid(), 'x', 30, 0)",
        "ALTER TABLE appointments DISABLE ROW LEVEL SECURITY",
    ):
        with pytest.raises(pg_errors.InsufficientPrivilege):
            cur.execute(statement)
        worker.rollback()

    # It reads across companies, which is the whole point of this role...
    cur.execute("SELECT count(*) FROM appointments WHERE id = %s", (booked["id"],))
    assert cur.fetchone()[0] == 1
    # ...but the normal application role still sees nothing without a company.
    conn = psycopg2.connect(**app_args(dbname))
    c2 = conn.cursor()
    c2.execute("SELECT count(*) FROM appointments")
    assert c2.fetchone()[0] == 0
    conn.close()


def test_message_cannot_be_hijacked_through_header_injection(reminder):
    import zoneinfo

    msg = reminder.build_message(
        "from@zapishi.test", "ana@example.com", "Ana", "Cut\nBcc: attacker@evil.test",
        datetime.datetime(2026, 12, 10, 8, 0, tzinfo=datetime.timezone.utc), zoneinfo.ZoneInfo("Europe/Sofia"))
    assert msg["Bcc"] is None
    assert "\n" not in msg["Subject"]
    assert "10.12.2026 в 10:00" in msg["Subject"]  # shown in the business time zone (UTC+2 in winter)


# ------------------------------------------------------------------ backups


def test_backup_role_can_read_everything_but_change_nothing(dbname, salon, garage):
    salon.service("Haircut")
    garage.service("Oil change")
    args = {**app_args(dbname), "user": "backup_worker", "password": BACKUP_PASSWORD}
    conn = psycopg2.connect(**args)
    cur = conn.cursor()

    cur.execute("SELECT rolsuper, rolbypassrls FROM pg_roles WHERE rolname = 'backup_worker'")
    assert cur.fetchone() == (False, True)  # not a superuser, but it sees every company

    cur.execute("SELECT count(DISTINCT tenant_id) FROM services")
    assert cur.fetchone()[0] >= 2  # no company has to be selected: the dump must be complete

    for statement in (
        "INSERT INTO services (tenant_id, name, duration_min, price_cents) VALUES (gen_random_uuid(), 'x', 30, 0)",
        "UPDATE services SET name = 'x'",
        "DELETE FROM services",
        "CREATE TABLE evil (id int)",
        "ALTER TABLE services DISABLE ROW LEVEL SECURITY",
    ):
        with pytest.raises(pg_errors.InsufficientPrivilege):
            cur.execute(statement)
        conn.rollback()
    conn.close()


@pytest.mark.skipif(not shutil.which("pg_dump"), reason="needs the pg_dump program")
def test_backup_script_dump_contains_every_company_and_is_restorable(dbname, salon, garage):
    """The dump the backup job makes holds the rows of ALL companies, and can be read back."""
    salon.service("Haircut")
    garage.service("Oil change")
    env = {
        **os.environ,
        "PGPASSWORD": BACKUP_PASSWORD,
    }
    args = app_args(dbname)
    dump = subprocess.run(
        ["pg_dump", "--host", args["host"], "--port", str(args["port"]), "--username", "backup_worker",
         "--format=custom", "--no-owner", dbname],
        env=env, check=True, capture_output=True,
    ).stdout
    assert len(dump) > 1024

    as_sql = subprocess.run(["pg_restore", "-f", "-"], input=dump, check=True, capture_output=True).stdout.decode()
    assert "Haircut" in as_sql and "Oil change" in as_sql  # rows of both companies
    assert "003_backup.sql" in as_sql  # the migration history travels with the data
