import os

import psycopg2
from flask import Flask, jsonify, request
from prometheus_flask_exporter import PrometheusMetrics

app = Flask(__name__)
metrics = PrometheusMetrics(app, excluded_paths=["/health", "/ready"])


def get_conn():
    return psycopg2.connect(
        host=os.getenv("DB_HOST", "localhost"),
        port=os.getenv("DB_PORT", "5432"),
        dbname=os.getenv("DB_NAME", "devops_db"),
        user=os.getenv("DB_USER", "devops_user"),
        password=os.getenv("DB_PASSWORD", ""),
        connect_timeout=3,
    )


def init_db():
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute(
            "CREATE TABLE IF NOT EXISTS items ("
            "id SERIAL PRIMARY KEY, "
            "name TEXT NOT NULL, "
            "created_at TIMESTAMPTZ NOT NULL DEFAULT now())"
        )


@app.route("/health")
def health():
    """Liveness: the process is up. Does not touch the database."""
    return jsonify({"status": "UP", "service": "data-service"}), 200


@app.route("/ready")
def ready():
    """Readiness: the service can reach its database."""
    try:
        with get_conn() as conn, conn.cursor() as cur:
            cur.execute("SELECT 1")
        return jsonify({"status": "READY", "database": "up"}), 200
    except psycopg2.Error:
        return jsonify({"status": "NOT_READY", "database": "down"}), 503


@app.route("/api/v1/data/metrics")
def get_metrics():
    try:
        with get_conn() as conn, conn.cursor() as cur:
            cur.execute("SELECT count(*) FROM information_schema.tables")
            cur.fetchone()
        db_status = "connected"
    except psycopg2.Error:
        db_status = "unreachable"
    code = 200 if db_status == "connected" else 503
    return jsonify({"service": "data-service", "database": db_status}), code


@app.route("/api/v1/data/items", methods=["GET", "POST"])
def items():
    try:
        init_db()
        with get_conn() as conn, conn.cursor() as cur:
            if request.method == "POST":
                payload = request.get_json(silent=True) or {}
                name = str(payload.get("name", "")).strip()
                if not name:
                    return jsonify({"error": "name is required"}), 400
                cur.execute(
                    "INSERT INTO items (name) VALUES (%s) RETURNING id", (name,)
                )
                return jsonify({"id": cur.fetchone()[0], "name": name}), 201
            cur.execute("SELECT id, name FROM items ORDER BY id DESC LIMIT 50")
            rows = [{"id": r[0], "name": r[1]} for r in cur.fetchall()]
            return jsonify(rows), 200
    except psycopg2.Error:
        return jsonify({"error": "database unavailable"}), 503


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=5001)
