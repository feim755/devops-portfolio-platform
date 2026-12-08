"""Sends an email reminder for appointments that start soon.

It is not a server. Kubernetes starts it on a schedule (a CronJob), it sends
what is due and exits. Running it twice in a row is safe: every appointment
carries a "reminder_sent_at" timestamp, so nobody gets the same reminder again.

It connects as the database role "reminder_worker": it may read appointments of
all companies and write only that one column (see migrations/002_reminders.sql).

Environment:
  DB_HOST, DB_PORT, DB_NAME, DB_USER (default reminder_worker), DB_PASSWORD
  SMTP_HOST, SMTP_PORT (default 1025), SMTP_USER, SMTP_PASSWORD, SMTP_STARTTLS (1 = on)
  MAIL_FROM            sender address
  REMINDER_HOURS       remind this many hours ahead (default 24)
  REMINDER_TZ          time zone used in the message (default Europe/Sofia)
  REMINDER_MAX         most emails per run (default 200)
"""

import logging
import os
import smtplib
import sys
from email.message import EmailMessage
from zoneinfo import ZoneInfo

import psycopg2

log = logging.getLogger("reminder")

# One appointment at a time. FOR UPDATE SKIP LOCKED means two overlapping runs
# never take the same row: the second one skips whatever the first one holds.
DUE_SQL = """
SELECT a.id, a.tenant_id, a.starts_at, c.name, c.email, s.name
FROM appointments a
JOIN customers c ON c.tenant_id = a.tenant_id AND c.id = a.customer_id
JOIN services  s ON s.tenant_id = a.tenant_id AND s.id = a.service_id
WHERE a.status = 'booked'
  AND a.reminder_sent_at IS NULL
  AND a.starts_at > now()
  AND a.starts_at <= now() + make_interval(hours => %s)
  AND c.email IS NOT NULL AND c.email <> ''
  AND a.id <> ALL(%s::uuid[])
ORDER BY a.starts_at
LIMIT 1
FOR UPDATE OF a SKIP LOCKED
"""

MARK_SQL = "UPDATE appointments SET reminder_sent_at = now() WHERE tenant_id = %s AND id = %s"


def one_line(text):
    """Header values must not contain line breaks (header injection)."""
    return " ".join(str(text).split())


def build_message(sender, to_email, customer, service, starts_at, tz):
    local = starts_at.astimezone(tz)
    when = local.strftime("%d.%m.%Y в %H:%M")
    msg = EmailMessage()
    msg["From"] = sender
    msg["To"] = one_line(to_email)
    msg["Subject"] = one_line(f"Напомняне: {service} на {when}")
    msg.set_content(
        f"Здравейте, {one_line(customer)},\n\n"
        f"напомняме ви за часа ви за „{one_line(service)}“ на {when}.\n\n"
        "Ако не можете да дойдете, моля свържете се с нас навреме.\n"
    )
    return msg


def send_due(conn, send, hours=24, limit=200, sender="reminders@zapishi.local", tz=None):
    """Send every reminder that is due. Returns (sent, failed).

    `send` is a function taking an EmailMessage. Each appointment gets its own
    transaction: the email goes out first, and only then is it marked as sent.
    If the email fails, nothing is marked and the next run tries again. If the
    process dies exactly between sending and marking, the customer may get the
    reminder twice: we choose "at least once" over "maybe never".
    """
    tz = tz or ZoneInfo("Europe/Sofia")
    sent = 0
    failed_ids = []
    while sent + len(failed_ids) < limit:
        with conn.cursor() as cur:
            cur.execute(DUE_SQL, (hours, failed_ids))
            row = cur.fetchone()
            if row is None:
                conn.rollback()
                break
            appointment_id, tenant_id, starts_at, customer, email, service = row
            try:
                send(build_message(sender, email, customer, service, starts_at, tz))
            except Exception:
                log.exception("could not send the reminder for appointment %s", appointment_id)
                failed_ids.append(appointment_id)
                conn.rollback()
                continue
            cur.execute(MARK_SQL, (tenant_id, appointment_id))
            conn.commit()
            sent += 1
            log.info("reminder sent for appointment %s", appointment_id)
    return sent, len(failed_ids)


def smtp_sender():
    host = os.getenv("SMTP_HOST", "localhost")
    port = int(os.getenv("SMTP_PORT", "1025"))
    user = os.getenv("SMTP_USER")
    password = os.getenv("SMTP_PASSWORD")
    starttls = os.getenv("SMTP_STARTTLS", "0") == "1"

    def send(msg):
        with smtplib.SMTP(host, port, timeout=15) as smtp:
            if starttls:
                smtp.starttls()
            if user:
                smtp.login(user, password or "")
            smtp.send_message(msg)

    return send


def main():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    conn = psycopg2.connect(
        host=os.getenv("DB_HOST", "localhost"),
        port=os.getenv("DB_PORT", "5432"),
        dbname=os.getenv("DB_NAME", "devops_db"),
        user=os.getenv("DB_USER", "reminder_worker"),
        password=os.getenv("DB_PASSWORD", ""),
        connect_timeout=5,
        # Names are Cyrillic: do not depend on the database's default encoding.
        options="-c client_encoding=UTF8",
    )
    try:
        sent, failed = send_due(
            conn,
            smtp_sender(),
            hours=int(os.getenv("REMINDER_HOURS", "24")),
            limit=int(os.getenv("REMINDER_MAX", "200")),
            sender=os.getenv("MAIL_FROM", "reminders@zapishi.local"),
            tz=ZoneInfo(os.getenv("REMINDER_TZ", "Europe/Sofia")),
        )
    finally:
        conn.close()
    log.info("done: %s sent, %s failed", sent, failed)
    # A non-zero exit marks the Kubernetes Job as failed, so it shows up in alerts.
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
