# Bootstrap: the S3 bucket that will hold the Terraform state of everything else.
#
# Terraform keeps a "state file": its memory of which real AWS objects it created.
# Losing it means Terraform no longer knows what exists. So the state of the real
# infrastructure lives in a bucket that is versioned (old copies are kept),
# encrypted and never public.
#
# The bucket cannot store its own state before it exists, so THIS directory is the
# one exception: it uses a local state file (terraform.tfstate, git-ignored).
# It is created once and almost never changed.

terraform {
  required_version = ">= 1.10"

  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~> 6.0"
    }
  }
}

variable "region" {
  description = "AWS region for the state bucket. Must be the home region of the AWS project (see infra/README.md)."
  type        = string
  default     = "eu-north-1"
}

provider "aws" {
  region = var.region

  # Every object created by Terraform gets these tags: easy to find in the bill.
  default_tags {
    tags = {
      project    = "zapishi"
      managed-by = "terraform"
    }
  }
}

data "aws_caller_identity" "current" {}

locals {
  # Bucket names are global across all of AWS, so the account id makes it unique.
  bucket = "tfstate-${data.aws_caller_identity.current.account_id}-${var.region}"
}

resource "aws_s3_bucket" "state" {
  bucket = local.bucket

  # terraform destroy refuses to delete the bucket that holds our memory.
  lifecycle {
    prevent_destroy = true
  }
}

# Keep every previous version of the state file: a way back after a mistake.
resource "aws_s3_bucket_versioning" "state" {
  bucket = aws_s3_bucket.state.id

  versioning_configuration {
    status = "Enabled"
  }
}

resource "aws_s3_bucket_server_side_encryption_configuration" "state" {
  bucket = aws_s3_bucket.state.id

  rule {
    apply_server_side_encryption_by_default {
      sse_algorithm = "AES256"
    }
  }
}

# The state can contain sensitive values: block every form of public access.
resource "aws_s3_bucket_public_access_block" "state" {
  bucket                  = aws_s3_bucket.state.id
  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

# Old versions are deleted after 90 days so the bucket does not grow forever.
resource "aws_s3_bucket_lifecycle_configuration" "state" {
  bucket = aws_s3_bucket.state.id

  rule {
    id     = "expire-old-state-versions"
    status = "Enabled"

    filter {}

    noncurrent_version_expiration {
      noncurrent_days = 90
    }
  }
}

# Refuse any request that does not use HTTPS.
data "aws_iam_policy_document" "tls_only" {
  statement {
    sid     = "DenyInsecureTransport"
    effect  = "Deny"
    actions = ["s3:*"]
    resources = [
      aws_s3_bucket.state.arn,
      "${aws_s3_bucket.state.arn}/*",
    ]

    principals {
      type        = "*"
      identifiers = ["*"]
    }

    condition {
      test     = "Bool"
      variable = "aws:SecureTransport"
      values   = ["false"]
    }
  }
}

resource "aws_s3_bucket_policy" "state" {
  bucket     = aws_s3_bucket.state.id
  policy     = data.aws_iam_policy_document.tls_only.json
  depends_on = [aws_s3_bucket_public_access_block.state]
}

output "state_bucket" {
  description = "Name of the bucket to use in the backend block of the other Terraform directories."
  value       = aws_s3_bucket.state.id
}
