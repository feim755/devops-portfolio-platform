"""Authentication service: companies (tenants), users and JWT tokens.

Endpoints
    POST /api/v1/auth/register  create a company and its owner account
    POST /api/v1/auth/login     check the password, return a signed token
    GET  /api/v1/auth/me        who am I? (needs "Authorization: Bearer <token>")
"""

import contextlib
import datetime
import os
import re

import jwt
import psycopg2
import psycopg2.errors
from flask import Flask, jsonify, request
from prometheus_flask_exporter import PrometheusMetrics
from werkzeug.security import check_password_hash, generate_password_hash

app = Flask(__name__)
metrics = PrometheusMetrics(app, excluded_paths=["/health", "/ready"])

TOKEN_LIFETIME = datetime.timedelta(hours=1)
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
MIN_PASSWORD_LENGTH = 10
# Compared against when the e-mail is unknown, so that "no such user" and
# "wrong password" take the same time and give the same answer.
DUMMY_HASH = generate_password_hash("not-a-real-password")


class DuplicateEmail(Exception):
    pass


# ---------------------------------------------------------------- database


def get_conn():
    return psycopg2.connect(
        host=os.getenv("DB_HOST", "localhost"),
        port=os.getenv("DB_PORT", "5432"),
        dbname=os.getenv("DB_NAME", "devops_db"),
        user=os.getenv("DB_USER", "devops_user"),
        password=os.getenv("DB_PASSWORD", ""),
        connect_timeout=3,
    )


SCHEMA = """
CREATE TABLE IF NOT EXISTS tenants (
    id         UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    name       TEXT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS users (
    id            UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id     UUID NOT NULL REFERENCES tenants(id),
    email         TEXT NOT NULL UNIQUE,
    password_hash TEXT NOT NULL,
    role          TEXT NOT NULL CHECK (role IN ('owner', 'manager', 'staff')),
    created_at    TIMESTAMPTZ NOT NULL DEFAULT now()
);
"""
_schema_ready = False


@contextlib.contextmanager
def cursor():
    """One transaction: commit on success, roll back on error, always close.

    The first call in a process also creates the tables. The advisory lock makes
    two replicas starting at the same time take turns instead of failing."""
    global _schema_ready
    conn = get_conn()
    try:
        with conn, conn.cursor() as cur:
            if not _schema_ready:
                cur.execute("SELECT pg_advisory_xact_lock(727001)")
                cur.execute(SCHEMA)
            yield cur
        _schema_ready = True
    finally:
        conn.close()


def create_tenant_with_owner(company, email, password_hash):
    """Insert the company and its owner in one transaction."""
    try:
        with cursor() as cur:
            cur.execute("INSERT INTO tenants (name) VALUES (%s) RETURNING id", (company,))
            tenant_id = cur.fetchone()[0]
            cur.execute(
                "INSERT INTO users (tenant_id, email, password_hash, role) "
                "VALUES (%s, %s, %s, 'owner') RETURNING id",
                (tenant_id, email, password_hash),
            )
            return str(tenant_id), str(cur.fetchone()[0])
    except psycopg2.errors.UniqueViolation as exc:
        raise DuplicateEmail(email) from exc


def find_user_by_email(email):
    with cursor() as cur:
        cur.execute(
            "SELECT id, tenant_id, email, password_hash, role FROM users WHERE email = %s",
            (email,),
        )
        row = cur.fetchone()
    return _user(row)


def find_user_by_id(user_id):
    with cursor() as cur:
        cur.execute(
            "SELECT id, tenant_id, email, password_hash, role FROM users WHERE id = %s",
            (user_id,),
        )
        row = cur.fetchone()
    return _user(row)


def _user(row):
    if row is None:
        return None
    return {
        "id": str(row[0]),
        "tenant_id": str(row[1]),
        "email": row[2],
        "password_hash": row[3],
        "role": row[4],
    }


# ------------------------------------------------------------------ tokens


def jwt_secret():
    secret = os.getenv("JWT_SECRET", "")
    if len(secret) < 16:
        raise RuntimeError("JWT_SECRET is missing or too short")
    return secret


def make_token(user):
    now = datetime.datetime.now(datetime.timezone.utc)
    claims = {
        "iss": "auth-service",
        "sub": user["id"],
        "tid": user["tenant_id"],
        "role": user["role"],
        "iat": now,
        "exp": now + TOKEN_LIFETIME,
    }
    return jwt.encode(claims, jwt_secret(), algorithm="HS256")


def read_token(header):
    """Return the token claims, or None if the header is missing or invalid."""
    if not header or not header.startswith("Bearer "):
        return None
    try:
        return jwt.decode(
            header[len("Bearer "):],
            jwt_secret(),
            algorithms=["HS256"],  # never accept the algorithm named in the token
            issuer="auth-service",
            options={"require": ["exp", "sub", "tid", "role"]},
        )
    except jwt.InvalidTokenError:
        return None


# ------------------------------------------------------------------ routes


@app.route("/health")
def health():
    """Liveness: the process is up. Does not touch the database."""
    return jsonify({"status": "UP", "service": "auth-service"}), 200


@app.route("/ready")
def ready():
    """Readiness: the service can reach its database."""
    try:
        with cursor() as cur:
            cur.execute("SELECT 1")
        return jsonify({"status": "READY", "database": "up"}), 200
    except psycopg2.Error:
        return jsonify({"status": "NOT_READY", "database": "down"}), 503


@app.route("/api/v1/auth/register", methods=["POST"])
def register():
    payload = request.get_json(silent=True) or {}
    company = str(payload.get("company", "")).strip()
    email = str(payload.get("email", "")).strip().lower()
    password = str(payload.get("password", ""))

    if not company or len(company) > 120:
        return jsonify({"error": "company is required (max 120 characters)"}), 400
    if not EMAIL_RE.match(email) or len(email) > 254:
        return jsonify({"error": "a valid email is required"}), 400
    if len(password) < MIN_PASSWORD_LENGTH:
        return jsonify({"error": f"password must be at least {MIN_PASSWORD_LENGTH} characters"}), 400

    try:
        tenant_id, user_id = create_tenant_with_owner(
            company, email, generate_password_hash(password)
        )
    except DuplicateEmail:
        return jsonify({"error": "this email is already registered"}), 409
    except psycopg2.Error:
        return jsonify({"error": "database unavailable"}), 503
    return jsonify({"tenant_id": tenant_id, "user_id": user_id, "role": "owner"}), 201


@app.route("/api/v1/auth/login", methods=["POST"])
def login():
    payload = request.get_json(silent=True) or {}
    email = str(payload.get("email", "")).strip().lower()
    password = str(payload.get("password", ""))

    try:
        user = find_user_by_email(email)
    except psycopg2.Error:
        return jsonify({"error": "database unavailable"}), 503

    stored_hash = user["password_hash"] if user else DUMMY_HASH
    valid = check_password_hash(stored_hash, password)
    if not user or not valid:
        return jsonify({"error": "invalid email or password"}), 401

    return jsonify(
        {"token": make_token(user), "token_type": "Bearer", "expires_in": int(TOKEN_LIFETIME.total_seconds())}
    ), 200


@app.route("/api/v1/auth/me")
def me():
    claims = read_token(request.headers.get("Authorization"))
    if claims is None:
        return jsonify({"error": "missing or invalid token"}), 401
    try:
        user = find_user_by_id(claims["sub"])
    except psycopg2.Error:
        return jsonify({"error": "database unavailable"}), 503
    if user is None:
        return jsonify({"error": "missing or invalid token"}), 401
    return jsonify(
        {"user_id": user["id"], "tenant_id": user["tenant_id"], "email": user["email"], "role": user["role"]}
    ), 200


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=5000)
