# Infrastructure (Terraform)

| Directory | What it creates | State |
|---|---|---|
| `bootstrap/` | The S3 bucket that stores the Terraform state of everything else | local file (git-ignored) |
| `platform/` | The server: EC2 (k3s), security group, fixed IP, SSH key | S3 bucket from `bootstrap/` |

## Prerequisites

- An AWS account and an IAM user with credentials in `~/.aws/credentials` (`aws configure`, region `eu-north-1`). Never commit keys.
- `aws sts get-caller-identity` must show your IAM user, not `root`.

## Bootstrap

```bash
cd infra/bootstrap
terraform init
terraform plan      # read it: it lists exactly what will be created
terraform apply     # type "yes" only after reading the plan
```

Commit `.terraform.lock.hcl` (it pins the provider version). Never commit `terraform.tfstate` or the `.terraform/` directory.

CI runs `terraform fmt -check` and `terraform validate` on every pull request. It has no AWS credentials and never creates anything.

## Region (important)

The AWS account was created with the "new AWS experience": it is a *project* in an organization managed by AWS. AWS attaches a service control policy that pins the project to its **home region** (Settings -> Projects -> Additional info -> Region). Here it is **`eu-north-1` (Stockholm)**.

A request to any other region fails with `explicit deny in a service control policy`, even with `AdministratorAccess`. That is why every Terraform directory here uses `eu-north-1`, and why `aws configure set region eu-north-1` is needed for the CLI.

If advanced features are ever activated (they remove the spend limit), other regions become possible.

## Platform server

```bash
# 1. An SSH key pair (the private key never leaves your Mac)
ssh-keygen -t ed25519 -f ~/.ssh/zapishi-aws -C zapishi-aws

# 2. Your settings, in a git-ignored file
cd infra/platform
cat > terraform.tfvars <<EOF2
ssh_public_key   = "$(cat ~/.ssh/zapishi-aws.pub)"
ssh_allowed_cidr = "$(curl -s https://checkip.amazonaws.com)/32"
EOF2

# 3. Read the plan, then apply
terraform init
terraform plan
terraform apply
```

SSH is open only to your current IP. If your IP changes, update `ssh_allowed_cidr` and apply again.
The Kubernetes API is not exposed; use the `kubectl_tunnel_command` output.
Cost: roughly 18 USD per month with the default `t4g.small` running 24/7 (compute, public IPv4, disk); about 30 USD with `t4g.medium`. These are approximate: check the current prices on the AWS pricing pages.
Memory: k3s and the platform use about 1.2 GiB of the 2 GiB of a `t4g.small`, so monitoring has to stay small. A `t4g.medium` gives more room, but a free-plan AWS account cannot resize the server (`FreeTierRestrictionError`); the account has to be upgraded first.

**Resizing a running server.** Change `instance_type` and run `terraform apply`. Terraform stops the server, changes its size and starts it again (about 2 minutes of downtime; the Elastic IP, disk and data stay). Afterwards reopen the SSH tunnel.
`terraform destroy` removes everything in this directory (not the state bucket).

## Server monitoring

Two layers, both e-mailing through the same SNS topic as the backup alarm (`zapishi-backup-alerts`):

**1. The alarms (Terraform).** `terraform apply` in `infra/platform` creates five alarms. The first three use free built-in EC2 metrics; the last two use the metrics of the agent from step 2:

| Alarm | Fires when |
|---|---|
| `zapishi-server-status-check` | the EC2 health check fails for 3 minutes, or the server is stopped |
| `zapishi-server-cpu-high` | CPU above 80% for 15 minutes |
| `zapishi-server-cpu-credits-charged` | the server used surplus CPU credits that are charged (a `t4g` instance may run above its baseline and pay for it) |
| `zapishi-server-memory-low` | less than 15% of the memory is available for 15 minutes (normally about 25%; the server has no swap) |
| `zapishi-server-disk-high` | the disk is more than 80% full |

Stopping the server on purpose (for example to resize it) makes the first alarm fire; that is expected.

**2. The agent for memory and disk (installed on the server).** EC2 does not see inside the machine, so a small agent reports `mem_available_percent` and `disk_used_percent` for `/` every 5 minutes to the namespace `Zapishi/Server`. The server's role may publish to that namespace only. With the SSH key set up:

```bash
make cw-agent-install     # downloads the agent, checks Amazon's signature, installs it, starts it
make monitor-status       # alarm states and the metrics the agent has sent (wait ~10 minutes)
```

The memory and disk alarms also fire if the agent stops sending data. Everything the agent sends is a custom metric: two of them stay inside the 10 free custom metrics of CloudWatch (check the current free allowances on the AWS pricing page). The install script prints the server's memory before and after, so the cost of the agent is measured, not guessed.

## Database backups

`terraform apply` in `infra/platform` also creates the backup bucket (`zapishi-backups-<account>-<region>`, private, versioned, encrypted, backups deleted after 30 days) and an IAM role for the server that may only **add** files to it. The role is reachable from pods because the metadata hop limit is 2, so the role is deliberately tiny.

After the first apply the server needs no key for S3. Then, from the platform repo with the tunnel open:

```bash
make aws-deploy       # the CronJob appears (only after the images were built by the release workflow)
make backup-now       # run one backup right now
make backup-verify    # download it with your own credentials and test-restore it in Docker
```

The bucket is not removed by `terraform destroy` while it holds backups (on purpose).

### Backup watchdog (Lambda, DynamoDB, CloudWatch)

A small Python Lambda (`backup_watchdog/handler.py`) runs every time a new `.dump` file lands in the bucket. It writes one row per backup to a DynamoDB table (the history) and sends a CloudWatch metric. The alarm `zapishi-no-backup-for-26h` fires, and sends an e-mail through SNS, when no backup arrives for 26 hours. At this size everything stays inside the AWS always-free allowances.

To get the e-mail, put your address in `terraform.tfvars` and apply:

```bash
echo 'alert_email = "you@example.com"' >> terraform.tfvars
terraform init      # downloads the new "archive" provider and updates .terraform.lock.hcl: commit that file
terraform apply
```

AWS sends a confirmation e-mail first: click the link, or nothing is delivered. A brand-new alarm has no data yet, so it goes to `ALARM` at once and flips to `OK` after the first backup; run `make backup-now` right after the apply to see the whole chain work (two e-mails: ALARM, then OK). Check it any time with `make backup-status` (alarm state and the last backups).

## Deploying the platform to the server

```bash
# Window 1: the SSH tunnel to the (closed) Kubernetes API. Leave it open.
ssh -o ExitOnForwardFailure=yes -i ~/.ssh/zapishi-aws -N -L 6443:127.0.0.1:6443 ubuntu@<public_ip>

# Window 2: one-time copy of the cluster configuration (it contains admin credentials: never commit it)
scp -i ~/.ssh/zapishi-aws ubuntu@<public_ip>:/etc/rancher/k3s/k3s.yaml ~/.kube/zapishi-k3s.yaml
chmod 600 ~/.kube/zapishi-k3s.yaml
sed -i '' -E 's/^( *(- )?(name|cluster|user): )default$/\1zapishi/; s/^current-context: default$/current-context: zapishi/' ~/.kube/zapishi-k3s.yaml

export KUBECONFIG=~/.kube/zapishi-k3s.yaml   # only for this window
make aws-deploy                              # refuses to run unless kubectl points at the AWS server
make smoke URL=http://<public_ip>
```

**A new image needs two steps.** After you merge a change in `web/` or in a service, GitHub builds the image and a bot commits the new tag to `k8s/helm/platform/values-ghcr.yaml` a few minutes later. Run `git pull` and only then `make aws-deploy`; before the bot's commit the server would look for an image that does not exist yet.

`values-aws.yaml` switches the ingress class to Traefik (bundled with k3s) and runs one copy of each service.

### HTTPS with a domain

The site has its own name, `zapishi.devvino.com`: in the DNS of the domain (Namecheap) an `A` record `zapishi` points to the server's Elastic IP. The certificate comes from Let's Encrypt, and Traefik (already in k3s) asks for and renews it by itself, so no extra pod uses the server's scarce memory. Let's Encrypt proves the name is ours by connecting to port 443 with a special TLS request (TLS-ALPN-01), which Traefik answers itself, so port 443 must be open in the security group. The first attempt used the port-80 check (HTTP-01); the test server accepted it but the real one failed with timeouts and a 404 from some of its check points.

```bash
dig +short zapishi.devvino.com       # must print the server's IP before you continue
make aws-https                       # Traefik gets the Let's Encrypt TEST server (ACME=staging)
make aws-deploy                      # creates the second Ingress "platform-tls" for the domain
curl -kI https://zapishi.devvino.com/api/v1/data/metrics   # -k: the test certificate is not trusted
make aws-https ACME=production       # when the test worked: the real certificate
kubectl -n kube-system scale deploy/traefik --replicas=0   # then 1 again, one after the other:
kubectl -n kube-system scale deploy/traefik --replicas=1   # never two Traefik pods at once during the check
```

Why the test server first: Let's Encrypt allows only a few failed attempts per hour for a name; a typo in staging costs nothing. After the switch the certificate file is stored on a small volume (`/data/acme.json`), so a restart of Traefik does not ask again. The plain Ingress (by IP, over HTTP) stays for now, so `make smoke URL=http://<public_ip>` keeps working; a redirect from HTTP to HTTPS is a next step.

What went wrong on the way (worth remembering): the port-80 check (HTTP-01) passed with the test server but failed with the real one, with timeouts and a 404 from some of its check points; switching to TLS-ALPN-01 on port 443 fixed it. Also, the old `acme.json` must be deleted when you switch from the test to the real server (Traefik keeps trusting the test certificate otherwise), and Traefik should never run as two pods during a check: scale it to 0 and back to 1 instead of `rollout restart`.
