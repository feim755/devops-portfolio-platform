# Alarms for the server itself. They use the metrics EC2 reports for free (health checks and
# CPU) and e-mail through the same SNS topic as the backup alarm. Memory and disk need the
# CloudWatch agent on the server ("Server monitoring" in infra/README.md); their alarms are below.

resource "aws_cloudwatch_metric_alarm" "server_status" {
  alarm_name          = "zapishi-server-status-check"
  alarm_description   = "The server failed an EC2 health check for 3 minutes, or it is stopped. Check the instance in the EC2 console, then: aws ec2 start-instances."
  namespace           = "AWS/EC2"
  metric_name         = "StatusCheckFailed"
  dimensions          = { InstanceId = aws_instance.server.id }
  statistic           = "Maximum"
  period              = 60
  evaluation_periods  = 3
  datapoints_to_alarm = 3
  threshold           = 0
  comparison_operator = "GreaterThanThreshold"
  treat_missing_data  = "breaching"
  alarm_actions       = [aws_sns_topic.backup_alerts.arn]
  ok_actions          = [aws_sns_topic.backup_alerts.arn]
}

resource "aws_cloudwatch_metric_alarm" "server_cpu_high" {
  alarm_name          = "zapishi-server-cpu-high"
  alarm_description   = "CPU has been above 80% for 15 minutes. Check which pod uses it: kubectl top pods -A."
  namespace           = "AWS/EC2"
  metric_name         = "CPUUtilization"
  dimensions          = { InstanceId = aws_instance.server.id }
  statistic           = "Average"
  period              = 300
  evaluation_periods  = 3
  datapoints_to_alarm = 3
  threshold           = 80
  comparison_operator = "GreaterThanThreshold"
  treat_missing_data  = "notBreaching"
  alarm_actions       = [aws_sns_topic.backup_alerts.arn]
  ok_actions          = [aws_sns_topic.backup_alerts.arn]
}

# A t4g instance may run above its baseline CPU by using "surplus credits", and credits it
# cannot earn back are charged. This alarm turns a silent cost into an e-mail.
resource "aws_cloudwatch_metric_alarm" "server_cpu_credits_charged" {
  alarm_name          = "zapishi-server-cpu-credits-charged"
  alarm_description   = "The server used more CPU than its baseline for long enough to be charged for surplus credits."
  namespace           = "AWS/EC2"
  metric_name         = "CPUSurplusCreditsCharged"
  dimensions          = { InstanceId = aws_instance.server.id }
  statistic           = "Sum"
  period              = 3600
  evaluation_periods  = 1
  datapoints_to_alarm = 1
  threshold           = 0
  comparison_operator = "GreaterThanThreshold"
  treat_missing_data  = "notBreaching"
  alarm_actions       = [aws_sns_topic.backup_alerts.arn]
  ok_actions          = [aws_sns_topic.backup_alerts.arn]
}

# Memory and disk come from the CloudWatch agent on the server (cloudwatch-agent.json). The
# dimensions below are exactly those that `make monitor-status` showed in CloudWatch. If the
# agent stops, the data stops, and "breaching" turns that silence into an alarm as well.
resource "aws_cloudwatch_metric_alarm" "server_memory_low" {
  alarm_name          = "zapishi-server-memory-low"
  alarm_description   = "Less than 15% of the server's memory is available for 15 minutes (normally about 25%). The server has no swap, so the next step is killed processes. Check: kubectl top pods -A."
  namespace           = "Zapishi/Server"
  metric_name         = "mem_available_percent"
  dimensions          = { InstanceId = aws_instance.server.id }
  statistic           = "Average"
  period              = 300
  evaluation_periods  = 3
  datapoints_to_alarm = 3
  threshold           = 15
  comparison_operator = "LessThanThreshold"
  treat_missing_data  = "breaching"
  alarm_actions       = [aws_sns_topic.backup_alerts.arn]
  ok_actions          = [aws_sns_topic.backup_alerts.arn]
}

resource "aws_cloudwatch_metric_alarm" "server_disk_high" {
  alarm_name          = "zapishi-server-disk-high"
  alarm_description   = "The server's disk is more than 80% full. Check images and logs: sudo crictl images, sudo du -sh /var/lib/rancher /var/log."
  namespace           = "Zapishi/Server"
  metric_name         = "disk_used_percent"
  statistic           = "Average"
  period              = 300
  evaluation_periods  = 3
  datapoints_to_alarm = 3
  threshold           = 80
  comparison_operator = "GreaterThanThreshold"
  treat_missing_data  = "breaching"
  alarm_actions       = [aws_sns_topic.backup_alerts.arn]
  ok_actions          = [aws_sns_topic.backup_alerts.arn]

  dimensions = {
    InstanceId = aws_instance.server.id
    path       = "/"
    fstype     = "ext4"
  }
}

# The agent on the server may publish metrics to one namespace and nothing else. Pods can
# reach this role too (hop limit 2), so the worst a pod could do is add noise to that namespace.
data "aws_iam_policy_document" "server_metrics" {
  statement {
    sid       = "PublishServerMetricsOnly"
    actions   = ["cloudwatch:PutMetricData"]
    resources = ["*"]

    condition {
      test     = "StringEquals"
      variable = "cloudwatch:namespace"
      values   = ["Zapishi/Server"]
    }
  }
}

resource "aws_iam_role_policy" "server_metrics" {
  name   = "publish-server-metrics"
  role   = aws_iam_role.server.id
  policy = data.aws_iam_policy_document.server_metrics.json
}
