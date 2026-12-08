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
Cost: roughly 18 USD per month with the server running 24/7 (compute, public IPv4, disk).
`terraform destroy` removes everything in this directory (not the state bucket).
