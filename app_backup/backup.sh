#!/bin/sh
# Dumps the whole database and uploads the dump to S3.
#
# It is a job, not a server: it starts, makes one backup, and exits. Kubernetes
# starts it from a CronJob once a day. The dump is checked before it is uploaded,
# so a broken file never replaces a good backup.
#
# Environment:
#   DB_HOST, DB_PORT (5432), DB_NAME, DB_USER, DB_PASSWORD   the "backup_worker" role
#   BACKUP_BUCKET                                            S3 bucket name
#   BACKUP_PREFIX (postgres)                                 folder inside the bucket
#   BACKUP_DIR (/backup)                                     scratch space for the dump
# AWS credentials are not set here: on the server they come from the machine's IAM role.
set -eu

: "${DB_HOST:?DB_HOST is required}"
: "${DB_NAME:?DB_NAME is required}"
: "${DB_USER:?DB_USER is required}"
: "${DB_PASSWORD:?DB_PASSWORD is required}"
: "${BACKUP_BUCKET:?BACKUP_BUCKET is required}"

DB_PORT="${DB_PORT:-5432}"
BACKUP_PREFIX="${BACKUP_PREFIX:-postgres}"
BACKUP_DIR="${BACKUP_DIR:-/backup}"

mkdir -p "$BACKUP_DIR"
stamp="$(date -u +%Y-%m-%dT%H-%M-%SZ)"
file="${BACKUP_DIR}/${DB_NAME}-${stamp}.dump"
key="${BACKUP_PREFIX}/${DB_NAME}-${stamp}.dump"

export PGPASSWORD="$DB_PASSWORD"

# A brand-new pod is not let through the cluster's network policy for the first second or two
# ("connection refused"). Wait for the database instead of failing on the first refusal.
tries=0
until pg_isready --host "$DB_HOST" --port "$DB_PORT" --username "$DB_USER" --dbname "$DB_NAME" --quiet; do
  tries=$((tries + 1))
  if [ "$tries" -ge 30 ]; then
    echo "the database at ${DB_HOST}:${DB_PORT} is not reachable after 60 seconds" >&2
    exit 1
  fi
  echo "waiting for the database (${tries}/30) ..."
  sleep 2
done

echo "dumping ${DB_NAME} from ${DB_HOST}:${DB_PORT}"
# -Fc = custom format: compressed, and pg_restore can restore parts of it.
pg_dump --host "$DB_HOST" --port "$DB_PORT" --username "$DB_USER" \
  --format=custom --no-owner --file "$file" "$DB_NAME"

# Reading the table of contents proves the file is a complete, readable archive.
pg_restore --list "$file" > /dev/null
size="$(wc -c < "$file")"
if [ "$size" -lt 1024 ]; then
  echo "the dump is only ${size} bytes: refusing to upload it" >&2
  exit 1
fi

echo "uploading ${size} bytes to s3://${BACKUP_BUCKET}/${key}"
aws s3 cp "$file" "s3://${BACKUP_BUCKET}/${key}" --only-show-errors
rm -f "$file"
echo "backup ok: s3://${BACKUP_BUCKET}/${key}"
