"""Tests of the booking service against a real PostgreSQL (Row-Level Security is a
database feature, so a fake would prove nothing).

Skipped unless TEST_DB_HOST is set. Locally:
    TEST_DB_HOST=localhost TEST_DB_USER=postgres TEST_DB_PASSWORD=... pytest tests/test_booking_db.py
"""

import datetime
import importlib.util
import os
import uuid

import jwt
import psycopg2
import psycopg2.errors as pg_errors
import pytest
from helpers import ROOT, load_app

pytestmark = pytest.mark.skipif(not os.getenv("TEST_DB_HOST"), reason="needs PostgreSQL (set TEST_DB_HOST)")

SECRET = "test-secret-with-more-than-16-chars"
APP_PASSWORD = "test-app-password-123"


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
        assert migrate(conn, APP_PASSWORD) == ["001_init.sql"]
        assert migrate(conn, APP_PASSWORD) == []  # running it again does nothing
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

    def customer(self, name="Ana"):
        resp = self.post("/api/v1/booking/customers", {"name": name, "email": "ana@example.com"})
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
