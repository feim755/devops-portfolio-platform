# The same PostgreSQL version as the database (pg_dump must not be older than the server).
FROM postgres:15-alpine
# gosu comes with the official image (it switches users at start-up), a job that already
# runs as a fixed user does not need it, and its old Go runtime has a known critical CVE.
RUN apk add --no-cache aws-cli && rm -f /usr/local/bin/gosu
# Scratch space for the dump (Kubernetes mounts a size-limited volume here).
RUN mkdir /backup && chown 10001 /backup
COPY backup.sh /usr/local/bin/backup.sh
# Numeric user, so Kubernetes can verify runAsNonRoot. HOME must be writable for the AWS CLI.
ENV HOME=/tmp
USER 10001
# A job, not a server: it makes one backup and exits.
ENTRYPOINT ["/usr/local/bin/backup.sh"]
