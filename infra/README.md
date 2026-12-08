# Infrastructure (Terraform)

| Directory | What it creates | State |
|---|---|---|
| `bootstrap/` | The S3 bucket that stores the Terraform state of everything else | local file (git-ignored) |

## Prerequisites

- An AWS account and an IAM user with credentials in `~/.aws/credentials` (`aws configure`). Never commit keys.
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
