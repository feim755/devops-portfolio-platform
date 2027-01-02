# Microservices DevOps Platform

A multi-tenant booking platform for small businesses, built as a hands-on DevOps project. Three Flask services (auth, data, booking) and an email reminder job run on PostgreSQL with Row-Level Security. Everything is packaged with Docker and Helm, tested and scanned by GitHub Actions, delivered with ArgoCD, and runs on AWS, created with Terraform.

> **Where things are:** the local stack (Docker Compose, kind) is described first, the AWS server in [Running on AWS](#running-on-aws), and the stages in the [Roadmap](#roadmap).

## Architecture

```
client ──► nginx-gateway :80 ──► /api/v1/auth/*  ──► app_auth  (Flask + gunicorn)
                             └─► /api/v1/data/*  ──► app_data  (Flask + gunicorn) ──► PostgreSQL
                                                         │
                          Prometheus :9090 ◄── scrapes /metrics from both services
                          Grafana    :3000 ◄── Prometheus datasource (provisioned)
```

- Only the gateway is published on all interfaces. Prometheus and Grafana are bound to `127.0.0.1`; the services are reachable only inside the Docker network.
- `app_data` exposes `/health` (liveness, no DB) and `/ready` (readiness, checks the DB), the same split Kubernetes probes use.
- Secrets come from `.env` (git-ignored); `.env.example` documents the variables.

## Quick start

```bash
cp .env.example .env        # then edit the passwords
docker compose up -d --build

curl http://localhost/health
curl -X POST http://localhost/api/v1/auth/login
curl http://localhost/api/v1/data/metrics
curl -X POST -H 'Content-Type: application/json' -d '{"name":"first"}' http://localhost/api/v1/data/items
curl http://localhost/api/v1/data/items
```

Prometheus: http://localhost:9090 · Grafana: http://localhost:3000 (login from `.env`)

Stop and remove everything: `docker compose down -v`

## Tests and CI

```bash
pip install -r requirements-dev.txt -r app_auth/requirements.txt
ruff check .
pytest -q tests
```

The GitHub Actions workflow (`.github/workflows/ci.yml`) runs lint and unit tests, then builds the stack with Docker Compose and smoke-tests it through the gateway.

## Kubernetes (local, with kind)

The same application also runs on Kubernetes, packaged as a Helm chart in `k8s/helm/platform`.

Requirements: Docker, [kind](https://kind.sigs.k8s.io/), kubectl, Helm, make, openssl.

```bash
make up       # kind cluster + ingress-nginx + images + DB secret + helm install
make smoke    # calls the API through the ingress on http://localhost:8080
make down     # delete the cluster
```

What the chart does:

- `auth` and `data` Deployments (2 replicas each) with resource requests/limits, non-root containers, dropped capabilities
- Separate probes: `/health` for liveness, `/ready` (checks the database) for readiness
- PostgreSQL as a StatefulSet with a persistent volume
- The database password and the token-signing key are **not** in Git: `make secret` generates them as Kubernetes Secrets (`platform-db`, `platform-jwt`) and the chart only references them. Run `make secret` before deploying a version that needs a new Secret.
- Ingress routes `/api/v1/auth` and `/api/v1/data`
- NetworkPolicies: only the data service may reach PostgreSQL (enforced only if the cluster CNI supports it)

Optional extras:

```bash
make monitoring   # Prometheus, Alertmanager and Grafana, see "Observability" below
make argocd       # ArgoCD that deploys k8s/helm/platform from this repo (GitOps)
```

CI validates the chart (`helm lint`, `kubeconform`) and runs the whole thing in a kind cluster on every push.

## Release pipeline (GitOps)

```
push to main ─► build image ─► Trivy scan ─► push ghcr.io/<owner>/platform-{auth,data}:sha-<commit>
                                                   │
                      CI commits the new tag to k8s/helm/platform/values-ghcr.yaml
                                                   │
                      ArgoCD sees the commit and rolls the cluster forward
```

- `.github/workflows/release.yml` builds both images, prints a Trivy report for HIGH and CRITICAL findings and **fails the build on fixable CRITICAL vulnerabilities**. On pull requests it only builds and scans; it publishes from `main` only.
- Images are built for `linux/amd64` and `linux/arm64` (so they also run on Apple Silicon) and tagged with the immutable commit SHA (plus `latest`), so every deploy can be traced to a commit and rolled back with `git revert`.
- Nobody runs `kubectl apply` or `helm upgrade` by hand: ArgoCD reconciles the cluster to what is in Git (`argocd/application.yaml`, `selfHeal` and `prune` on).
- Dependabot keeps GitHub Actions, base images and Python dependencies up to date.

To deploy the published images with ArgoCD (after the first release finished): set the two packages to **public** in GitHub (profile → Packages → package settings → Change visibility), then run `make argocd`.

## Observability

`make monitoring` installs kube-prometheus-stack (Prometheus, Alertmanager, Grafana). The chart then switches on, by itself, the pieces that describe how to watch the platform:

- **ServiceMonitor**: Prometheus scrapes `/metrics` of both services every 15 s
- **Grafana dashboard "Platform overview"**: requests per second, 5xx error rate, p95 latency, available vs desired replicas, container restarts
- **Alerts** (`PrometheusRule`): replicas unavailable, error rate above 5%, p95 latency above 1 s, pod crash looping. They are validated with `promtool` in CI.

All of it is code in `k8s/helm/platform/templates` and goes through the same GitOps flow as the application. The monitoring objects are rendered only if the Prometheus Operator CRDs exist, so the chart still installs on a cluster without a monitoring stack.

```bash
make monitoring                       # install the stack (takes a few minutes)
kubectl -n monitoring port-forward svc/monitoring-grafana 3000:80    # http://localhost:3000, user admin
make traffic                          # ~2 minutes of requests so the graphs have data
```

**Incident drill:** `make chaos-db` stops PostgreSQL (and pauses ArgoCD self-heal so it does not undo the experiment). The data service fails its readiness probe, the replicas panel shows the gap, and after about a minute `PlatformReplicasUnavailable` fires in Alertmanager (`kubectl -n monitoring port-forward svc/monitoring-kube-prometheus-alertmanager 9093:9093`). `make chaos-stop` restores everything.

## Authentication API

The `auth` service has real accounts (companies and users, stored in PostgreSQL):

```bash
curl -X POST -H 'Content-Type: application/json' http://localhost:8080/api/v1/auth/register \
  -d '{"company":"Salon Rosa","email":"owner@example.com","password":"at-least-10-characters"}'
curl -X POST -H 'Content-Type: application/json' http://localhost:8080/api/v1/auth/login \
  -d '{"email":"owner@example.com","password":"at-least-10-characters"}'      # returns a token (1 hour)
curl -H "Authorization: Bearer <token>" http://localhost:8080/api/v1/auth/me
```

Passwords are stored only as salted hashes, wrong password and unknown e-mail give the same answer, and tokens are signed (HS256) and checked for signature, issuer and expiry.

## Booking API (multi-tenant)

The `booking` service stores services, customers and appointments per company. The company comes from the token, never from the request.

```bash
TOKEN=<token from /auth/login>
curl -X POST -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' http://localhost:8080/api/v1/booking/services \
  -d '{"name":"Haircut","duration_min":30,"price_cents":2500}'
curl -X POST -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' http://localhost:8080/api/v1/booking/customers -d '{"name":"Ana"}'
curl -X POST -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' http://localhost:8080/api/v1/booking/appointments \
  -d '{"service_id":"<id>","customer_id":"<id>","starts_at":"2026-12-10T10:00:00+02:00"}'
```

How companies are kept apart:

- **PostgreSQL Row-Level Security** (`app_booking/migrations/001_init.sql`): every query runs in a transaction that sets `app.tenant_id`, and the database only returns that company's rows. If the setting is missing, nothing is returned.
- The service connects as a restricted role (`booking_app`: not a superuser, cannot bypass RLS, no DELETE, cannot change the schema). The owner account is used only by the migration init container.
- Composite foreign keys stop an appointment from pointing at another company's service or customer, and an exclusion constraint prevents double booking.
- Tests run against a real PostgreSQL in CI, and the smoke test registers two companies and checks that the second sees none of the first one's data.

## Email reminders

A customer with an email address gets a reminder about 24 hours before the appointment.

- **A job, not a service.** `app_reminder/reminder.py` starts, sends what is due and exits. In Kubernetes a **CronJob** starts it every 15 minutes (`k8s/helm/platform/templates/reminder.yaml`); in Compose it runs on demand with `docker compose run --rm reminder`.
- **No duplicates.** Each appointment has a `reminder_sent_at` column; the job marks an appointment only after the email was accepted by the mail server, one appointment per transaction, with `FOR UPDATE SKIP LOCKED` so two overlapping runs never take the same row. If the process dies exactly between sending and marking, a customer can get the reminder twice (we prefer that to maybe never).
- **A role of its own.** The job must see all companies, which the normal tenant isolation forbids. It connects as `reminder_worker` (migration `002_reminders.sql`): it can read the three booking tables across companies and write exactly one column (`reminder_sent_at`). It cannot insert, delete or change anything else.
- **Local testing without real emails.** [Mailpit](https://mailpit.axllent.org) is a fake mail server with a web page. `make mail` (Kubernetes) or http://localhost:8025 (Compose) shows the emails; `make remind` runs the job right now.
- **Real mail later.** Set `reminder.smtp.host/port/starttls` and `reminder.smtp.credentialsSecret` in the chart values and `mailpit.enabled: false`.

## Running on AWS

The same Helm chart runs on one small AWS server that Terraform creates (`infra/`, details in [infra/README.md](infra/README.md)):

- **Server:** EC2 `t4g.small` (arm64, Ubuntu) in Stockholm (`eu-north-1`) running k3s with the Traefik ingress, a fixed Elastic IP, an encrypted disk and IMDSv2.
- **Access:** SSH is open only from one IP address. The Kubernetes API is not exposed to the internet: `kubectl` reaches it through an SSH tunnel.
- **State:** Terraform keeps its state in a versioned S3 bucket with state locking. CI only runs `terraform fmt` and `validate`; it has no AWS credentials.
- **Deploy:** `make aws-deploy` installs the images that CI published to GHCR (`values-ghcr.yaml` plus `values-aws.yaml`); `make aws-check` first makes sure `kubectl` points at the AWS cluster and not at a local one.
- **Backups:** see the next section.
- **Monitoring:** CloudWatch alarms for the server's health, CPU, memory and disk, and for the backups, all e-mailing through one SNS topic (a small CloudWatch agent reports memory and disk).
- **Web page:** `web/` is a React (Vite) app in Bulgarian and English: sign up and log in, services, customers, appointments (book and cancel). CI builds it into a small nginx image (`platform-web`); it is shown at `/`, while the API stays under `/api/v1/`. To run it on your computer: `docker compose up -d`, then `cd web && npm install && npm run dev` (http://localhost:5173, API calls go to the gateway on port 80).
- **HTTPS:** the API answers at `https://zapishi.devvino.com` with a Let's Encrypt certificate that Traefik renews by itself (details in `infra/README.md`).
- **Not done yet:** a redirect from HTTP to HTTPS, central logs for the AWS server, and deploying from CI with OIDC instead of from a laptop.

One server is a deliberate trade-off: a managed Kubernetes control plane would cost extra every month and the project is a learning budget. The price is that the server is a single point of failure.

## Database backups (AWS)

A CronJob (`k8s/helm/platform/templates/backup.yaml`) dumps PostgreSQL every day at 02:17 UTC and uploads the dump to a private S3 bucket. It is on only in `values-aws.yaml`.

- **A job with a role of its own.** `app_backup/backup.sh` connects as `backup_worker` (migration `003_backup.sql`): it can read every table of every company (a dump must be complete, so it bypasses row-level security) and can change nothing.
- **Checked before upload.** The dump is read back with `pg_restore --list`; a broken or tiny file is never uploaded.
- **The server can only add files.** Its IAM role may `s3:PutObject` into `postgres/` of one bucket, nothing else, so someone who breaks into the server cannot read or delete the backups. The bucket is private, versioned, encrypted, HTTPS-only, and S3 deletes backups older than 30 days (Terraform, `infra/platform`).
- **A backup nobody restored is only a hope.** `make backup-verify` downloads the newest backup with your admin credentials and restores it into a throw-away PostgreSQL in Docker, then prints the row count of every table. `make backup-now` runs a backup immediately.
- **Watching the backups:** a Lambda (Python) records every new dump in DynamoDB and sends a CloudWatch metric; the alarm `zapishi-no-backup-for-26h` e-mails you through SNS when none arrives for 26 hours. `make backup-status` shows the alarm and the last backups. Setup is in `infra/README.md`.
- **Not covered yet:** a dump is a daily snapshot, so up to 24 hours of data can be lost (RPO of 24 hours). Point-in-time recovery would need WAL archiving or a managed database (RDS).

## Documentation

- [Architecture and decisions](docs/ARCHITECTURE.md): diagrams, the incident drill story, trade-offs and likely interview questions.

## Roadmap
- [x] Stage 0: cleanup, secrets out of the repo, real DB connection, CI, Grafana
- [x] Stage 1: Helm chart, local Kubernetes (kind), ArgoCD, Kubernetes e2e test in CI
- [x] Stage 2: images published to GHCR from CI, Trivy scanning, ArgoCD driven by image tags
- [x] Stage 3: observability (Prometheus, Grafana dashboard, alerts as code, incident drill)
- [x] Stage 4: Terraform and a public AWS deployment (one k3s server, remote state, locked-down access)
- [x] Stage 5: the booking platform: accounts, multi-tenant booking API with Row-Level Security, email reminders
- [x] Stage 6: daily database backups to S3, restore check, and a Lambda watchdog with an alarm
- [x] Stage 7: monitoring of the AWS server with CloudWatch alarms (health, CPU, memory, disk)
- [x] Stage 8: HTTPS with a domain (Let's Encrypt through Traefik, TLS-ALPN-01)
- [x] Stage 9: a first web page for companies (React), in two languages
- [ ] Next: a public booking page for customers, HTTP-to-HTTPS redirect, central logs on AWS, OIDC from CI
