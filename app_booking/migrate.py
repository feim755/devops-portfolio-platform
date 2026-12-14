"""Applies the SQL files in migrations/ in order, each exactly once.

This is the idea behind Flyway and Alembic without the framework: a table
remembers which files were applied, so running it again does nothing. It runs
as an init container before the service starts, with the database owner
account. The service itself only ever connects as the restricted role
"booking_app".

Environment: DB_HOST, DB_PORT, DB_NAME, DB_USER, DB_PASSWORD (owner account)
             BOOKING_DB_PASSWORD  (password to give the role "booking_app")
             REMINDER_DB_PASSWORD (password to give the role "reminder_worker")
             BACKUP_DB_PASSWORD   (password to give the role "backup_worker")
"""

import os
import pathlib

import psycopg2
from psycopg2 import sql

MIGRATIONS = pathlib.Path(__file__).parent / "migrations"
LOCK_ID = 727002


def migrate(conn, app_password=None, reminder_password=None, backup_password=None):
    """Apply the pending migrations and return their names."""
    applied = []
    with conn.cursor() as cur:
        # Replicas starting together take turns instead of racing.
        cur.execute("SELECT pg_advisory_lock(%s)", (LOCK_ID,))
        try:
            cur.execute(
                "CREATE TABLE IF NOT EXISTS schema_migrations ("
                "version TEXT PRIMARY KEY, applied_at TIMESTAMPTZ NOT NULL DEFAULT now())"
            )
            conn.commit()
            cur.execute("SELECT version FROM schema_migrations")
            done = {row[0] for row in cur.fetchall()}
            for path in sorted(MIGRATIONS.glob("*.sql")):
                if path.name in done:
                    continue
                cur.execute(path.read_text())
                cur.execute("INSERT INTO schema_migrations (version) VALUES (%s)", (path.name,))
                conn.commit()  # one transaction per file: all of it or nothing
                applied.append(path.name)
            for role, password in (
                ("booking_app", app_password),
                ("reminder_worker", reminder_password),
                ("backup_worker", backup_password),
            ):
                if password:
                    cur.execute(
                        sql.SQL("ALTER ROLE {} WITH PASSWORD {}").format(sql.Identifier(role), sql.Literal(password))
                    )
                    conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            cur.execute("SELECT pg_advisory_unlock(%s)", (LOCK_ID,))
            conn.commit()
    return applied


def main():
    conn = psycopg2.connect(
        host=os.getenv("DB_HOST", "localhost"),
        port=os.getenv("DB_PORT", "5432"),
        dbname=os.getenv("DB_NAME", "devops_db"),
        user=os.getenv("DB_USER", "devops_user"),
        password=os.getenv("DB_PASSWORD", ""),
        connect_timeout=5,
    )
    try:
        applied = migrate(
            conn,
            os.getenv("BOOKING_DB_PASSWORD"),
            os.getenv("REMINDER_DB_PASSWORD"),
            os.getenv("BACKUP_DB_PASSWORD"),
        )
    finally:
        conn.close()
    print("applied:", ", ".join(applied) if applied else "nothing to do")


if __name__ == "__main__":
    main()
