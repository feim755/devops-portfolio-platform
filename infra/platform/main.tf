# The platform server: one small EC2 machine running k3s (a light Kubernetes).
#
# What this creates:
#   - an SSH key pair (only the PUBLIC key is uploaded)
#   - a security group: SSH only from your own IP, HTTP/HTTPS from everywhere
#   - an Elastic IP: a fixed public address that survives restarts
#   - the server itself, which installs k3s on its first boot
#
#   - a private S3 bucket for database backups, and an IAM role that lets the server
#     ADD files to it (and nothing else)
#
# The Kubernetes API (port 6443) is NOT opened to the internet. You reach it
# through an SSH tunnel (see the outputs).

terraform {
  required_version = ">= 1.10"

  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~> 6.0"
    }
    archive = {
      source  = "hashicorp/archive"
      version = "~> 2.7"
    }
  }

  # The state lives in the bucket created by infra/bootstrap.
  # (A backend block cannot use variables, so the names are written out.)
  backend "s3" {
    bucket       = "tfstate-730342145466-eu-north-1"
    key          = "platform/terraform.tfstate"
    region       = "eu-north-1"
    encrypt      = true
    use_lockfile = true
  }
}

variable "region" {
  description = "Home region of the AWS project (a service control policy blocks every other region)."
  type        = string
  default     = "eu-north-1"
}

variable "instance_type" {
  description = "Server size. t4g.small = 2 vCPU, 2 GiB; t4g.medium = 2 vCPU, 4 GiB (both arm64). Changing it needs an account that is allowed to resize (a free-plan AWS account is refused with FreeTierRestrictionError)."
  type        = string
  default     = "t4g.small"
}

variable "disk_gb" {
  description = "Size of the server disk in GB."
  type        = number
  default     = 20
}

variable "ssh_public_key" {
  description = "Contents of your PUBLIC key file (~/.ssh/zapishi-aws.pub). Never the private key."
  type        = string
}

variable "ssh_allowed_cidr" {
  description = "The only address allowed to open SSH, e.g. 203.0.113.7/32 (your own IP)."
  type        = string

  validation {
    condition     = can(cidrhost(var.ssh_allowed_cidr, 0)) && var.ssh_allowed_cidr != "0.0.0.0/0"
    error_message = "Use a valid CIDR such as 203.0.113.7/32. SSH open to the whole internet (0.0.0.0/0) is not allowed."
  }
}

variable "backup_retention_days" {
  description = "How long database backups are kept before S3 deletes them."
  type        = number
  default     = 30
}

provider "aws" {
  region = var.region

  default_tags {
    tags = {
      project    = "zapishi"
      managed-by = "terraform"
    }
  }
}

# The account's default network is enough for now.
data "aws_vpc" "default" {
  default = true
}

data "aws_subnets" "default" {
  filter {
    name   = "vpc-id"
    values = [data.aws_vpc.default.id]
  }
}

# The newest Ubuntu 24.04 (arm64) image, published by Canonical.
data "aws_ssm_parameter" "ubuntu" {
  name = "/aws/service/canonical/ubuntu/server/24.04/stable/current/arm64/hvm/ebs-gp3/ami-id"
}

resource "aws_key_pair" "admin" {
  key_name   = "zapishi-admin"
  public_key = var.ssh_public_key
}

resource "aws_security_group" "server" {
  name        = "zapishi-server"
  description = "SSH from the admin IP, HTTP and HTTPS from everywhere"
  vpc_id      = data.aws_vpc.default.id
}

resource "aws_vpc_security_group_ingress_rule" "ssh" {
  security_group_id = aws_security_group.server.id
  description       = "SSH from the admin IP only"
  cidr_ipv4         = var.ssh_allowed_cidr
  ip_protocol       = "tcp"
  from_port         = 22
  to_port           = 22
}

resource "aws_vpc_security_group_ingress_rule" "http" {
  security_group_id = aws_security_group.server.id
  description       = "HTTP"
  cidr_ipv4         = "0.0.0.0/0"
  ip_protocol       = "tcp"
  from_port         = 80
  to_port           = 80
}

resource "aws_vpc_security_group_ingress_rule" "https" {
  security_group_id = aws_security_group.server.id
  description       = "HTTPS"
  cidr_ipv4         = "0.0.0.0/0"
  ip_protocol       = "tcp"
  from_port         = 443
  to_port           = 443
}

resource "aws_vpc_security_group_egress_rule" "all" {
  security_group_id = aws_security_group.server.id
  description       = "The server may reach the internet (image pulls, updates)"
  cidr_ipv4         = "0.0.0.0/0"
  ip_protocol       = "-1"
}

# A fixed public address. Created first so its value can go into the k3s certificate.
resource "aws_eip" "server" {
  domain = "vpc"
}

data "aws_caller_identity" "current" {}

locals {
  # Bucket names are global, so the account number makes it unique.
  backup_bucket = "zapishi-backups-${data.aws_caller_identity.current.account_id}-${var.region}"
}

# ---- Database backups -------------------------------------------------------

resource "aws_s3_bucket" "backups" {
  bucket = local.backup_bucket
}

resource "aws_s3_bucket_public_access_block" "backups" {
  bucket                  = aws_s3_bucket.backups.id
  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

# Versioning: an overwritten or deleted backup can still be recovered for a while.
resource "aws_s3_bucket_versioning" "backups" {
  bucket = aws_s3_bucket.backups.id

  versioning_configuration {
    status = "Enabled"
  }
}

resource "aws_s3_bucket_server_side_encryption_configuration" "backups" {
  bucket = aws_s3_bucket.backups.id

  rule {
    apply_server_side_encryption_by_default {
      sse_algorithm = "AES256"
    }
  }
}

# Old backups are removed automatically, so the bucket does not grow (and cost) forever.
resource "aws_s3_bucket_lifecycle_configuration" "backups" {
  bucket = aws_s3_bucket.backups.id

  # Versioning must be on before the rules that refer to old versions.
  depends_on = [aws_s3_bucket_versioning.backups]

  rule {
    id     = "expire-old-backups"
    status = "Enabled"

    filter {
      prefix = "postgres/"
    }

    expiration {
      days = var.backup_retention_days
    }

    noncurrent_version_expiration {
      noncurrent_days = 7
    }

    abort_incomplete_multipart_upload {
      days_after_initiation = 1
    }
  }
}

# Refuse any request that does not use HTTPS.
data "aws_iam_policy_document" "backups_bucket" {
  statement {
    sid     = "DenyInsecureTransport"
    effect  = "Deny"
    actions = ["s3:*"]

    resources = [
      aws_s3_bucket.backups.arn,
      "${aws_s3_bucket.backups.arn}/*",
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

resource "aws_s3_bucket_policy" "backups" {
  bucket = aws_s3_bucket.backups.id
  policy = data.aws_iam_policy_document.backups_bucket.json

  # The public access block and the policy must not be changed at the same moment.
  depends_on = [aws_s3_bucket_public_access_block.backups]
}

# ---- The server's own identity ----------------------------------------------

data "aws_iam_policy_document" "server_assume" {
  statement {
    actions = ["sts:AssumeRole"]

    principals {
      type        = "Service"
      identifiers = ["ec2.amazonaws.com"]
    }
  }
}

resource "aws_iam_role" "server" {
  name               = "zapishi-server"
  assume_role_policy = data.aws_iam_policy_document.server_assume.json
}

# The only thing the server may do in AWS: add backup files. It cannot read, list or
# delete them, so someone who breaks into the server cannot destroy the backups.
data "aws_iam_policy_document" "server_backup_upload" {
  statement {
    sid       = "UploadBackups"
    actions   = ["s3:PutObject"]
    resources = ["${aws_s3_bucket.backups.arn}/postgres/*"]
  }
}

resource "aws_iam_role_policy" "server_backup_upload" {
  name   = "upload-database-backups"
  role   = aws_iam_role.server.id
  policy = data.aws_iam_policy_document.server_backup_upload.json
}

resource "aws_iam_instance_profile" "server" {
  name = "zapishi-server"
  role = aws_iam_role.server.name
}

resource "aws_instance" "server" {
  ami                    = data.aws_ssm_parameter.ubuntu.value
  instance_type          = var.instance_type
  subnet_id              = sort(data.aws_subnets.default.ids)[0]
  vpc_security_group_ids = [aws_security_group.server.id]
  key_name               = aws_key_pair.admin.key_name
  iam_instance_profile   = aws_iam_instance_profile.server.name

  # Runs once, on first boot: installs k3s and puts its certificate on our fixed IP.
  user_data = templatefile("${path.module}/user_data.sh.tftpl", {
    public_ip = aws_eip.server.public_ip
  })

  metadata_options {
    # IMDSv2 only: protects the instance's credentials from simple request-forgery bugs.
    http_tokens = "required"

    # 2 instead of the default 1: pods are one network hop behind the server, and the backup
    # job needs the server's role. Any pod can now use that role, which is why the role may
    # only add files to one folder of one bucket.
    http_put_response_hop_limit = 2
  }

  root_block_device {
    volume_size = var.disk_gb
    volume_type = "gp3"
    encrypted   = true
  }

  tags = {
    Name = "zapishi-server"
  }

  lifecycle {
    # A newer Ubuntu image or a changed boot script must not silently destroy the server.
    ignore_changes = [ami, user_data]
  }
}

resource "aws_eip_association" "server" {
  instance_id   = aws_instance.server.id
  allocation_id = aws_eip.server.id
}

output "public_ip" {
  description = "Fixed public address of the server."
  value       = aws_eip.server.public_ip
}

output "ssh_command" {
  description = "Log in to the server."
  value       = "ssh -i ~/.ssh/zapishi-aws ubuntu@${aws_eip.server.public_ip}"
}

output "kubectl_tunnel_command" {
  description = "Opens a tunnel so kubectl on your Mac can reach the (closed) Kubernetes API."
  value       = "ssh -i ~/.ssh/zapishi-aws -N -L 6443:127.0.0.1:6443 ubuntu@${aws_eip.server.public_ip}"
}

output "backup_bucket" {
  description = "S3 bucket that holds the database backups."
  value       = aws_s3_bucket.backups.bucket
}
