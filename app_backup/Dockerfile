# The same PostgreSQL version as the database (pg_dump must not be older than the server).
FROM postgres:15-alpine
RUN apk add --no-cache aws-cli
COPY backup.sh /usr/local/bin/backup.sh
# Numeric user, so Kubernetes can verify runAsNonRoot. HOME must be writable for the AWS CLI.
ENV HOME=/tmp
USER 10001
# A job, not a server: it makes one backup and exits.
ENTRYPOINT ["/usr/local/bin/backup.sh"]
