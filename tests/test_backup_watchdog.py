import importlib.util
import pathlib

HANDLER = pathlib.Path(__file__).resolve().parent.parent / "backup_watchdog" / "handler.py"
spec = importlib.util.spec_from_file_location("backup_watchdog_handler", HANDLER)
handler = importlib.util.module_from_spec(spec)
spec.loader.exec_module(handler)


class FakeTable:
    def __init__(self):
        self.items = []

    def put_item(self, Item):
        self.items.append(Item)


class FakeCloudWatch:
    def __init__(self):
        self.calls = []

    def put_metric_data(self, **kwargs):
        self.calls.append(kwargs)


def s3_event(*objects):
    return {
        "Records": [
            {
                "eventTime": "2026-12-15T02:17:40.000Z",
                "s3": {"object": {"key": key, "size": size}},
            }
            for key, size in objects
        ]
    }


def run(event):
    table, cloudwatch = FakeTable(), FakeCloudWatch()
    result = handler.lambda_handler(event, None, table=table, cloudwatch=cloudwatch)
    return result, table, cloudwatch


def test_one_backup_is_saved_and_counted():
    result, table, cloudwatch = run(s3_event(("postgres/devops_db-2026-12-15T02-17-33Z.dump", 19436)))

    assert result == {"recorded": 1}
    assert table.items[0]["object_key"] == "postgres/devops_db-2026-12-15T02-17-33Z.dump"
    assert table.items[0]["size_bytes"] == 19436
    assert table.items[0]["created_at"] == "2026-12-15T02:17:40.000Z"
    assert table.items[0]["expires_at"] > 0

    call = cloudwatch.calls[0]
    assert call["Namespace"] == "Zapishi/Backups"
    metrics = {m["MetricName"]: m["Value"] for m in call["MetricData"]}
    assert metrics == {"BackupCount": 1, "BackupBytes": 19436}


def test_key_is_url_decoded():
    _, table, _ = run(s3_event(("postgres/my+db%2B1.dump", 5000)))
    assert table.items[0]["object_key"] == "postgres/my db+1.dump"


def test_several_records_are_all_recorded():
    result, table, cloudwatch = run(s3_event(("postgres/a.dump", 2000), ("postgres/b.dump", 3000)))
    assert result == {"recorded": 2}
    assert len(table.items) == 2
    assert len(cloudwatch.calls) == 2


def test_event_without_records_does_nothing():
    result, table, cloudwatch = run({})
    assert result == {"recorded": 0}
    assert table.items == []
    assert cloudwatch.calls == []
