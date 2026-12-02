import psycopg2
import pytest
from helpers import load_app


@pytest.fixture(scope="module")
def auth_client():
    return load_app("auth").app.test_client()


@pytest.fixture(scope="module")
def data_module():
    return load_app("data")


def test_auth_health(auth_client):
    resp = auth_client.get("/health")
    assert resp.status_code == 200
    assert resp.get_json()["service"] == "auth-service"


def test_data_health_does_not_need_database(data_module):
    resp = data_module.app.test_client().get("/health")
    assert resp.status_code == 200


def test_data_ready_is_503_when_database_down(data_module, monkeypatch):
    def broken():
        raise psycopg2.OperationalError("db down")

    monkeypatch.setattr(data_module, "get_conn", broken)
    resp = data_module.app.test_client().get("/ready")
    assert resp.status_code == 503
    assert resp.get_json()["database"] == "down"


def test_data_metrics_reports_unreachable_database(data_module, monkeypatch):
    def broken():
        raise psycopg2.OperationalError("db down")

    monkeypatch.setattr(data_module, "get_conn", broken)
    resp = data_module.app.test_client().get("/api/v1/data/metrics")
    assert resp.status_code == 503
    assert resp.get_json()["database"] == "unreachable"
