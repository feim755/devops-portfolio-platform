# Backup watchdog: notices when the nightly database backup stops working.
#
#   S3 (new .dump file) -> Lambda (Python) -> DynamoDB row  (the backup history)
#                                          -> CloudWatch metric BackupCount
#   CloudWatch alarm: no BackupCount for 26 hours -> SNS -> e-mail
#
# Everything here fits in the AWS always-free allowances at this size.

variable "alert_email" {
  description = "E-mail address that receives the backup alarm. AWS sends a confirmation link first: click it. Empty = no e-mail."
  type        = string
  default     = ""
}

locals {
  watchdog_name = "zapishi-backup-watchdog"
}

data "archive_file" "watchdog" {
  type        = "zip"
  source_file = "${path.module}/../../backup_watchdog/handler.py"
  output_path = "${path.module}/backup_watchdog.zip"
}

resource "aws_dynamodb_table" "backup_history" {
  name         = "zapishi-backup-history"
  billing_mode = "PAY_PER_REQUEST"
  hash_key     = "object_key"

  attribute {
    name = "object_key"
    type = "S"
  }

  # Rows delete themselves after 90 days.
  ttl {
    attribute_name = "expires_at"
    enabled        = true
  }
}

resource "aws_cloudwatch_log_group" "watchdog" {
  name              = "/aws/lambda/${local.watchdog_name}"
  retention_in_days = 14
}

data "aws_iam_policy_document" "watchdog_assume" {
  statement {
    actions = ["sts:AssumeRole"]

    principals {
      type        = "Service"
      identifiers = ["lambda.amazonaws.com"]
    }
  }
}

data "aws_iam_policy_document" "watchdog" {
  statement {
    sid       = "WriteOwnLogs"
    actions   = ["logs:CreateLogStream", "logs:PutLogEvents"]
    resources = ["${aws_cloudwatch_log_group.watchdog.arn}:*"]
  }

  statement {
    sid       = "WriteBackupHistory"
    actions   = ["dynamodb:PutItem"]
    resources = [aws_dynamodb_table.backup_history.arn]
  }

  statement {
    sid       = "SendBackupMetricsOnly"
    actions   = ["cloudwatch:PutMetricData"]
    resources = ["*"]

    condition {
      test     = "StringEquals"
      variable = "cloudwatch:namespace"
      values   = ["Zapishi/Backups"]
    }
  }
}

resource "aws_iam_role" "watchdog" {
  name               = local.watchdog_name
  assume_role_policy = data.aws_iam_policy_document.watchdog_assume.json
}

resource "aws_iam_role_policy" "watchdog" {
  name   = "record-backups"
  role   = aws_iam_role.watchdog.id
  policy = data.aws_iam_policy_document.watchdog.json
}

# 256 MB and 30 s: the first call after a pause (a cold start) took 6.4 s at 128 MB, close to the old 10 s limit.
resource "aws_lambda_function" "watchdog" {
  function_name    = local.watchdog_name
  role             = aws_iam_role.watchdog.arn
  runtime          = "python3.13"
  architectures    = ["arm64"]
  handler          = "handler.lambda_handler"
  filename         = data.archive_file.watchdog.output_path
  source_code_hash = data.archive_file.watchdog.output_base64sha256
  timeout          = 30
  memory_size      = 256

  environment {
    variables = {
      TABLE_NAME = aws_dynamodb_table.backup_history.name
    }
  }

  depends_on = [aws_cloudwatch_log_group.watchdog]
}

resource "aws_lambda_permission" "from_backup_bucket" {
  statement_id   = "AllowBackupBucket"
  action         = "lambda:InvokeFunction"
  function_name  = aws_lambda_function.watchdog.function_name
  principal      = "s3.amazonaws.com"
  source_arn     = aws_s3_bucket.backups.arn
  source_account = data.aws_caller_identity.current.account_id
}

resource "aws_s3_bucket_notification" "backups" {
  bucket = aws_s3_bucket.backups.id

  lambda_function {
    lambda_function_arn = aws_lambda_function.watchdog.arn
    events              = ["s3:ObjectCreated:*"]
    filter_prefix       = "postgres/"
    filter_suffix       = ".dump"
  }

  depends_on = [aws_lambda_permission.from_backup_bucket]
}

resource "aws_sns_topic" "backup_alerts" {
  name = "zapishi-backup-alerts"
}

resource "aws_sns_topic_subscription" "backup_alerts_email" {
  count     = var.alert_email == "" ? 0 : 1
  topic_arn = aws_sns_topic.backup_alerts.arn
  protocol  = "email"
  endpoint  = var.alert_email
}

# One data point per backup. The alarm looks at 13 two-hour windows in a row (26 hours):
# if every one of them has no backup (a missing data point counts as "bad"), it fires.
resource "aws_cloudwatch_metric_alarm" "no_backup" {
  alarm_name          = "zapishi-no-backup-for-26h"
  alarm_description   = "No database backup has reached S3 for 26 hours. Check: kubectl -n platform get jobs, and make backup-now."
  namespace           = "Zapishi/Backups"
  metric_name         = "BackupCount"
  statistic           = "Sum"
  period              = 7200
  evaluation_periods  = 13
  datapoints_to_alarm = 13
  threshold           = 1
  comparison_operator = "LessThanThreshold"
  treat_missing_data  = "breaching"
  alarm_actions       = [aws_sns_topic.backup_alerts.arn]
  ok_actions          = [aws_sns_topic.backup_alerts.arn]
}

output "backup_history_table" {
  description = "DynamoDB table with one row per backup."
  value       = aws_dynamodb_table.backup_history.name
}

output "backup_alarm" {
  description = "CloudWatch alarm that fires when backups stop."
  value       = aws_cloudwatch_metric_alarm.no_backup.alarm_name
}
