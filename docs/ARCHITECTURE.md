# Architecture and decisions

This page explains how the platform fits together and why each choice was made.

## 1. Runtime

```mermaid
flowchart LR
  client([client]) --> ing[ingress-nginx :8080]
  ing -->|/api/v1/auth| auth[platform-auth x2]
  ing -->|/api/v1/data| data[platform-data x2]
  data --> pg[(PostgreSQL StatefulSet)]
  prom[Prometheus] -. scrape /metrics .-> auth
  prom -. scrape /metrics .-> data
  prom --> graf[Grafana dashboard]
  prom --> am[Alertmanager]
```

- Two stateless Flask services behind an ingress. Only the data service may reach PostgreSQL (NetworkPolicy).
- Liveness (`/health`) never touches the database; readiness (`/ready`) does. A database outage therefore removes the data pods from traffic instead of restarting them in a loop.
- Containers run as a non-root user with dropped capabilities. The database password is generated per cluster and never stored in Git.

## 2. Delivery pipeline (GitOps)

```mermaid
flowchart LR
  dev[PR] --> ci[CI: lint, tests, compose smoke, helm lint + kubeconform + promtool, kind e2e]
  ci --> merge[merge to main]
  merge --> rel[Release: build amd64+arm64, Trivy scan]
  rel --> ghcr[(GHCR sha-tag)]
  rel --> bump[bot commit: values-ghcr.yaml]
  bump --> argo[ArgoCD sync, prune, selfHeal]
  argo --> k8s[kind cluster]
```

- Nobody runs `kubectl apply` by hand. Git is the source of truth; ArgoCD reverts manual drift (self-heal was verified).
- Images are tagged with the commit SHA, so every deploy maps to a commit and rollback is `git revert`.
- Trivy reports HIGH/CRITICAL findings and fails the build on fixable CRITICAL ones.

## 3. Observability as code

ServiceMonitor, PrometheusRule and the Grafana dashboard live in the Helm chart and are rendered only if the Prometheus Operator CRDs exist. Alert rules are checked with `promtool` in CI.

| Alert | Fires when |
|---|---|
| PlatformReplicasUnavailable | available replicas < desired for 1 min |
| PlatformHighErrorRate | more than 5% of requests are 5xx for 2 min |
| PlatformHighLatency | p95 above 1 s for 5 min |
| PlatformPodCrashLooping | more than 3 restarts in 15 min |

## 4. Incident story (for interviews)

1. **Drill:** `make chaos-db` scaled PostgreSQL to 0 (ArgoCD self-heal paused so it would not undo it).
2. **Detection:** the data pods failed `/ready`, the replicas panel showed the gap and `PlatformReplicasUnavailable` fired for `platform-data` after about a minute. `platform-auth` stayed healthy.
3. **Surprise:** `PlatformHighErrorRate` also fired. Cause: readiness probes returning 503 were counted as failed requests, so with little real traffic almost every request looked like an error.
4. **Fix:** probe endpoints are excluded from the metrics (`excluded_paths`), and the error-rate panel shows 0 instead of "No data" when there are no 5xx.
5. **Recovery:** `make chaos-stop`, all pods `1/1`, ArgoCD `Synced`/`Healthy`.

Lesson: alert on what users experience, and make sure health checks do not pollute the metrics that measure it.

## 5. Decisions and trade-offs

| Decision | Why | Trade-off |
|---|---|---|
| kind + ArgoCD locally | Free, same Kubernetes API as the cloud | No real load balancer or cloud storage |
| Helm chart | One templated source for all environments | More indirection than plain YAML |
| SHA image tags | Immutable, traceable, easy rollback | Needs a bot commit to bump the tag |
| Trivy gates only fixable CRITICAL | Avoids blocking on unfixable base-image issues | HIGH findings are reported, not blocked |
| Cloud (Terraform) postponed | No cloud account yet, costs need a plan | Stage 4 is still open |

## 6. Likely interview questions

- Why separate liveness from readiness? What happens if both check the database?
- How does ArgoCD know to deploy a new image? What if the bot commit is wrong?
- Why SHA tags instead of `latest`?
- How would you roll back a bad release? (`git revert`, ArgoCD syncs.)
- What would change on a managed cluster (EKS/GKE)? (Terraform for infra, OIDC from CI, managed ingress and storage, secrets from a vault.)
- What is missing for production? (Backups for PostgreSQL, HA database, log aggregation, real secret management, TLS.)
