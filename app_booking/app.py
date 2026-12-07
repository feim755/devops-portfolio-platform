"""Booking service: services, customers and appointments of one company (tenant).

Every endpoint needs a token from the auth service. The company is taken from
the token ("tid" claim), never from the request, and every query runs inside a
transaction that tells PostgreSQL which company it is working for. PostgreSQL's
Row-Level Security then hides all rows of other companies (see migrations/).

    GET/POST /api/v1/booking/services        (POST: owner or manager)
    GET/POST /api/v1/booking/customers
    GET/POST /api/v1/booking/appointments
    POST     /api/v1/booking/appointments/<id>/cancel
"""

import contextlib
import datetime
import os
import uuid
from functools import wraps

import jwt
import psycopg2
import psycopg2.errors as pg_errors
from flask import Flask, g, jsonify, request
from prometheus_flask_exporter import PrometheusMetrics

app = Flask(__name__)
metrics = PrometheusMetrics(app, excluded_paths=["/health", "/ready"])


# ---------------------------------------------------------------- database


def get_conn():
    # The service connects as the restricted role "booking_app" (see k8s chart).
    return psycopg2.connect(
        host=os.getenv("DB_HOST", "localhost"),
        port=os.getenv("DB_PORT", "5432"),
        dbname=os.getenv("DB_NAME", "devops_db"),
        user=os.getenv("DB_USER", "booking_app"),
        password=os.getenv("DB_PASSWORD", ""),
        connect_timeout=3,
    )


@contextlib.contextmanager
def tenant_cursor(tenant_id):
    """One transaction for one company: commit on success, roll back on error.

    set_config(..., true) lasts only until the end of the transaction, so a
    pooled or reused connection can never carry one company's identity over to
    the next request."""
    conn = get_conn()
    try:
        with conn, conn.cursor() as cur:
            cur.execute("SELECT set_config('app.tenant_id', %s, true)", (tenant_id,))
            yield cur
    finally:
        conn.close()


# ------------------------------------------------------------------ tokens


def jwt_secret():
    secret = os.getenv("JWT_SECRET", "")
    if len(secret) < 16:
        raise RuntimeError("JWT_SECRET is missing or too short")
    return secret


def read_token(header):
    """Return the token claims, or None if the header is missing or invalid."""
    if not header or not header.startswith("Bearer "):
        return None
    try:
        claims = jwt.decode(
            header[len("Bearer "):],
            jwt_secret(),
            algorithms=["HS256"],
            issuer="auth-service",
            options={"require": ["exp", "sub", "tid", "role"]},
        )
        uuid.UUID(claims["tid"])  # a malformed tenant id is as bad as a bad signature
        return claims
    except (jwt.InvalidTokenError, ValueError):
        return None


def authenticated(roles=None):
    """Require a valid token, and optionally one of the given roles."""

    def decorator(view):
        @wraps(view)
        def wrapper(*args, **kwargs):
            claims = read_token(request.headers.get("Authorization"))
            if claims is None:
                return jsonify({"error": "missing or invalid token"}), 401
            if roles and claims["role"] not in roles:
                return jsonify({"error": "forbidden"}), 403
            g.tenant_id = claims["tid"]
            return view(*args, **kwargs)

        return wrapper

    return decorator


# ----------------------------------------------------------------- helpers


def bad(message):
    return jsonify({"error": message}), 400


def text_field(payload, key, max_length=120):
    value = payload.get(key)
    return value.strip()[:max_length] if isinstance(value, str) else ""


def int_field(payload, key, low, high):
    value = payload.get(key)
    if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
        return None
    return value


def uuid_field(payload, key):
    try:
        return str(uuid.UUID(str(payload.get(key, ""))))
    except ValueError:
        return None


def db_unavailable():
    return jsonify({"error": "database unavailable"}), 503


# ------------------------------------------------------------------ routes


@app.route("/health")
def health():
    """Liveness: the process is up. Does not touch the database."""
    return jsonify({"status": "UP", "service": "booking-service"}), 200


@app.route("/ready")
def ready():
    """Readiness: the service can reach its database."""
    try:
        conn = get_conn()
        try:
            with conn, conn.cursor() as cur:
                cur.execute("SELECT 1")
        finally:
            conn.close()
        return jsonify({"status": "READY", "database": "up"}), 200
    except psycopg2.Error:
        return jsonify({"status": "NOT_READY", "database": "down"}), 503


@app.route("/api/v1/booking/services", methods=["GET"])
@authenticated()
def list_services():
    try:
        with tenant_cursor(g.tenant_id) as cur:
            cur.execute("SELECT id, name, duration_min, price_cents FROM services ORDER BY name")
            rows = cur.fetchall()
    except psycopg2.Error:
        return db_unavailable()
    return jsonify(
        [{"id": str(r[0]), "name": r[1], "duration_min": r[2], "price_cents": r[3]} for r in rows]
    ), 200


@app.route("/api/v1/booking/services", methods=["POST"])
@authenticated(roles=("owner", "manager"))
def create_service():
    payload = request.get_json(silent=True) or {}
    name = text_field(payload, "name")
    duration = int_field(payload, "duration_min", 5, 480)
    price = int_field(payload, "price_cents", 0, 10_000_000)
    if not name:
        return bad("name is required (max 120 characters)")
    if duration is None:
        return bad("duration_min must be a whole number between 5 and 480")
    if price is None:
        return bad("price_cents must be a whole number, 0 or more")
    try:
        with tenant_cursor(g.tenant_id) as cur:
            cur.execute(
                "INSERT INTO services (tenant_id, name, duration_min, price_cents) "
                "VALUES (%s, %s, %s, %s) RETURNING id",
                (g.tenant_id, name, duration, price),
            )
            service_id = str(cur.fetchone()[0])
    except pg_errors.UniqueViolation:
        return jsonify({"error": "a service with this name already exists"}), 409
    except psycopg2.Error:
        return db_unavailable()
    return jsonify({"id": service_id, "name": name, "duration_min": duration, "price_cents": price}), 201


@app.route("/api/v1/booking/customers", methods=["GET"])
@authenticated()
def list_customers():
    try:
        with tenant_cursor(g.tenant_id) as cur:
            cur.execute("SELECT id, name, email, phone FROM customers ORDER BY name LIMIT 200")
            rows = cur.fetchall()
    except psycopg2.Error:
        return db_unavailable()
    return jsonify([{"id": str(r[0]), "name": r[1], "email": r[2], "phone": r[3]} for r in rows]), 200


@app.route("/api/v1/booking/customers", methods=["POST"])
@authenticated()
def create_customer():
    payload = request.get_json(silent=True) or {}
    name = text_field(payload, "name")
    email = text_field(payload, "email", max_length=254) or None
    phone = text_field(payload, "phone", max_length=40) or None
    if not name:
        return bad("name is required (max 120 characters)")
    try:
        with tenant_cursor(g.tenant_id) as cur:
            cur.execute(
                "INSERT INTO customers (tenant_id, name, email, phone) VALUES (%s, %s, %s, %s) RETURNING id",
                (g.tenant_id, name, email, phone),
            )
            customer_id = str(cur.fetchone()[0])
    except psycopg2.Error:
        return db_unavailable()
    return jsonify({"id": customer_id, "name": name, "email": email, "phone": phone}), 201


@app.route("/api/v1/booking/appointments", methods=["GET"])
@authenticated()
def list_appointments():
    try:
        with tenant_cursor(g.tenant_id) as cur:
            cur.execute(
                "SELECT id, service_id, customer_id, starts_at, ends_at, status "
                "FROM appointments ORDER BY starts_at DESC LIMIT 100"
            )
            rows = cur.fetchall()
    except psycopg2.Error:
        return db_unavailable()
    return jsonify(
        [
            {
                "id": str(r[0]),
                "service_id": str(r[1]),
                "customer_id": str(r[2]),
                "starts_at": r[3].isoformat(),
                "ends_at": r[4].isoformat(),
                "status": r[5],
            }
            for r in rows
        ]
    ), 200


@app.route("/api/v1/booking/appointments", methods=["POST"])
@authenticated()
def create_appointment():
    payload = request.get_json(silent=True) or {}
    service_id = uuid_field(payload, "service_id")
    customer_id = uuid_field(payload, "customer_id")
    if service_id is None or customer_id is None:
        return bad("service_id and customer_id must be valid ids")
    try:
        starts_at = datetime.datetime.fromisoformat(str(payload.get("starts_at", "")))
    except ValueError:
        return bad("starts_at must be an ISO 8601 date and time")
    if starts_at.tzinfo is None:
        return bad("starts_at must include a timezone, e.g. 2026-12-10T10:00:00+02:00")

    try:
        with tenant_cursor(g.tenant_id) as cur:
            # Row-Level Security hides other companies' services: they look missing.
            cur.execute("SELECT duration_min FROM services WHERE id = %s", (service_id,))
            row = cur.fetchone()
            if row is None:
                return jsonify({"error": "service not found"}), 404
            ends_at = starts_at + datetime.timedelta(minutes=row[0])
            cur.execute(
                "INSERT INTO appointments (tenant_id, service_id, customer_id, starts_at, ends_at) "
                "VALUES (%s, %s, %s, %s, %s) RETURNING id",
                (g.tenant_id, service_id, customer_id, starts_at, ends_at),
            )
            appointment_id = str(cur.fetchone()[0])
    except pg_errors.ExclusionViolation:
        return jsonify({"error": "this time slot is already booked"}), 409
    except pg_errors.ForeignKeyViolation:
        return jsonify({"error": "customer not found"}), 404
    except psycopg2.Error:
        return db_unavailable()
    return jsonify(
        {
            "id": appointment_id,
            "service_id": service_id,
            "customer_id": customer_id,
            "starts_at": starts_at.isoformat(),
            "ends_at": ends_at.isoformat(),
            "status": "booked",
        }
    ), 201


@app.route("/api/v1/booking/appointments/<uuid:appointment_id>/cancel", methods=["POST"])
@authenticated()
def cancel_appointment(appointment_id):
    try:
        with tenant_cursor(g.tenant_id) as cur:
            cur.execute(
                "UPDATE appointments SET status = 'cancelled' WHERE id = %s AND status = 'booked' RETURNING id",
                (str(appointment_id),),
            )
            row = cur.fetchone()
    except psycopg2.Error:
        return db_unavailable()
    if row is None:
        return jsonify({"error": "appointment not found"}), 404
    return jsonify({"id": str(appointment_id), "status": "cancelled"}), 200


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=5002)
