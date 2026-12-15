"""AWS Lambda: records every database backup that lands in S3.

S3 calls this function each time a new .dump file is added under postgres/.
For each file it
  - writes a row to a DynamoDB table (key, size, time): the backup history, and
  - sends two CloudWatch metrics: BackupCount (1) and BackupBytes (the size).

A CloudWatch alarm (see infra/platform/backup_watchdog.tf) fires when no
BackupCount arrives for 26 hours, so a silently broken backup job is noticed.
"""

import os
import time
import urllib.parse

NAMESPACE = "Zapishi/Backups"
KEEP_DAYS = 90


def _default_table():
    import boto3

    return boto3.resource("dynamodb").Table(os.environ["TABLE_NAME"])


def _default_cloudwatch():
    import boto3

    return boto3.client("cloudwatch")


def backups_in(event):
    """Yield (key, size_in_bytes, event_time) for each S3 record in the event."""
    for record in event.get("Records", []):
        s3 = record["s3"]
        # S3 sends keys URL-encoded ("a+b" for a space).
        key = urllib.parse.unquote_plus(s3["object"]["key"])
        yield key, int(s3["object"].get("size", 0)), record.get("eventTime", "")


def lambda_handler(event, context=None, table=None, cloudwatch=None):
    table = table or _default_table()
    cloudwatch = cloudwatch or _default_cloudwatch()

    count = 0
    for key, size, when in backups_in(event):
        table.put_item(
            Item={
                "object_key": key,
                "size_bytes": size,
                "created_at": when,
                # DynamoDB deletes the row itself after this time (TTL).
                "expires_at": int(time.time()) + KEEP_DAYS * 86400,
            }
        )
        cloudwatch.put_metric_data(
            Namespace=NAMESPACE,
            MetricData=[
                {"MetricName": "BackupCount", "Value": 1, "Unit": "Count"},
                {"MetricName": "BackupBytes", "Value": size, "Unit": "Bytes"},
            ],
        )
        count += 1
    return {"recorded": count}
