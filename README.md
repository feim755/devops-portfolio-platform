# Microservices DevOps Platform

A small microservices platform used as a hands-on DevOps project: two Flask services behind an Nginx gateway, PostgreSQL, Prometheus and Grafana, all run with Docker Compose and checked by GitHub Actions on every push.

> **Roadmap:** this repo is being grown in stages into a production-style setup on AWS (Terraform, Kubernetes, GitOps, monitoring, security). See [Roadmap](#roadmap).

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

## Roadmap

- [x] Stage 0: cleanup, secrets out of the repo, real DB connection, CI, Grafana
- [ ] Stage 1: Terraform on AWS (VPC, remote state, dev/prod)
- [ ] Stage 2: images in ECR, Kubernetes, CI/CD to the cloud (OIDC)
- [ ] Stage 3: GitOps (ArgoCD), dashboards and alerts, security scanning, docs
