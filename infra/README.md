# Infrastructure (Terraform)

| Directory | What it creates | State |
|---|---|---|
| `bootstrap/` | The S3 bucket that stores the Terraform state of everything else | local file (git-ignored) |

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
