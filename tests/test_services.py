import importlib.util
import pathlib
import sys

import psycopg2
import pytest

ROOT = pathlib.Path(__file__).resolve().parent.parent


def load_app(name):
    """Load app_<name>/app.py as its own module (both files are called app.py)."""
    path = ROOT / f"app_{name}" / "app.py"
    spec = importlib.util.spec_from_file_location(f"{name}_app", path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[f"{name}_app"] = module
    spec.loader.exec_module(module)
    return module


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


def test_auth_login(auth_client):
    resp = auth_client.post("/api/v1/auth/login")
    assert resp.status_code == 200
    assert "token" in resp.get_json()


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
