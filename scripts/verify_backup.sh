#!/usr/bin/env bash
# Downloads the newest database backup from S3 and restores it into a throw-away
# PostgreSQL running in Docker on this computer. A backup that nobody has restored
# is only a hope.
#
# Needs: the AWS CLI with admin credentials (the server's own role can only upload,
# it cannot read the backups) and Docker. Usage:
#   make backup-verify
#   BACKUP_BUCKET=my-bucket ./scripts/verify_backup.sh      # to name the bucket yourself
set -euo pipefail

REGION="${AWS_REGION:-eu-north-1}"
PREFIX="${BACKUP_PREFIX:-postgres}"
if [ -z "${BACKUP_BUCKET:-}" ]; then
  account="$(aws sts get-caller-identity --query Account --output text)"
  BACKUP_BUCKET="zapishi-backups-${account}-${REGION}"
fi

workdir="$(mktemp -d)"
container="zapishi-restore-test-$$"
cleanup() {
  docker rm -f "$container" > /dev/null 2>&1 || true
  rm -rf "$workdir"
}
trap cleanup EXIT

echo "bucket: s3://${BACKUP_BUCKET}/${PREFIX}/"
# The file names start with a UTC timestamp, so the last one alphabetically is the newest.
# (An empty bucket prints "None": handled below.)
key="$(aws s3api list-objects-v2 --bucket "$BACKUP_BUCKET" --prefix "${PREFIX}/" --region "$REGION" \
  --query 'Contents[].Key' --output text | tr '\t' '\n' | sort | tail -n 1)"
if [ -z "$key" ] || [ "$key" = "None" ]; then
  echo "No backup found yet. Run: make backup-now" >&2
  exit 1
fi
echo "newest backup: ${key}"
aws s3 cp "s3://${BACKUP_BUCKET}/${key}" "${workdir}/backup.dump" --region "$REGION" --only-show-errors

echo "starting a throw-away PostgreSQL 15 ..."
docker run -d --name "$container" -e POSTGRES_PASSWORD=restore-test postgres:15-alpine > /dev/null
for _ in $(seq 1 30); do
  docker exec "$container" pg_isready -U postgres > /dev/null 2>&1 && break
  sleep 1
done
docker exec "$container" pg_isready -U postgres > /dev/null

# The dump refers to the application roles (policies and grants are made for them).
# One -c per statement: several statements in one -c run in a single transaction,
# and CREATE DATABASE cannot run inside a transaction.
docker exec "$container" psql -U postgres -v ON_ERROR_STOP=1 -q \
  -c "CREATE ROLE booking_app" \
  -c "CREATE ROLE reminder_worker" \
  -c "CREATE ROLE backup_worker" \
  -c "CREATE DATABASE restore_test"
docker cp "${workdir}/backup.dump" "${container}:/tmp/backup.dump"

echo "restoring ..."
docker exec "$container" pg_restore -U postgres -d restore_test --no-owner --exit-on-error /tmp/backup.dump

echo
echo "restored tables and their row counts:"
tables="$(docker exec "$container" psql -U postgres -d restore_test -Atc \
  "SELECT tablename FROM pg_tables WHERE schemaname = 'public' ORDER BY 1")"
if [ -z "$tables" ]; then
  echo "The restored database has no tables: the backup is not usable." >&2
  exit 1
fi
for t in $tables; do
  n="$(docker exec "$container" psql -U postgres -d restore_test -Atc "SELECT count(*) FROM \"$t\"")"
  printf '  %-22s %s\n' "$t" "$n"
done
echo
echo "backup restore ok: ${key}"
