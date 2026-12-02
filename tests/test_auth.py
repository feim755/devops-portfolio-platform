import datetime

import jwt
import psycopg2
import pytest
from helpers import load_app

SECRET = "test-secret-with-more-than-16-chars"
GOOD = {"company": "Salon Rosa", "email": "Owner@Example.com", "password": "correct-horse-battery"}


@pytest.fixture
def auth(monkeypatch):
    """The auth module with an in-memory store instead of PostgreSQL."""
    monkeypatch.setenv("JWT_SECRET", SECRET)
    module = load_app("auth")
    users = {}

    def create(company, email, password_hash):
        if email in users:
            raise module.DuplicateEmail(email)
        user = {
            "id": f"user-{len(users) + 1}",
            "tenant_id": f"tenant-{len(users) + 1}",
            "email": email,
            "password_hash": password_hash,
            "role": "owner",
        }
        users[email] = user
        return user["tenant_id"], user["id"]

    monkeypatch.setattr(module, "create_tenant_with_owner", create)
    monkeypatch.setattr(module, "find_user_by_email", users.get)
    monkeypatch.setattr(
        module, "find_user_by_id", lambda uid: next((u for u in users.values() if u["id"] == uid), None)
    )
    module.users = users
    return module


@pytest.fixture
def client(auth):
    return auth.app.test_client()


def register(client, **override):
    return client.post("/api/v1/auth/register", json={**GOOD, **override})


def token_for(client):
    register(client)
    resp = client.post("/api/v1/auth/login", json={"email": GOOD["email"], "password": GOOD["password"]})
    return resp.get_json()["token"]


def test_register_creates_owner_and_never_stores_the_password(client, auth):
    resp = register(client)
    assert resp.status_code == 201
    assert resp.get_json()["role"] == "owner"
    stored = auth.users["owner@example.com"]  # e-mail is lower-cased
    assert stored["password_hash"] != GOOD["password"]
    assert GOOD["password"] not in stored["password_hash"]


@pytest.mark.parametrize(
    "bad",
    [
        {"company": ""},
        {"email": "not-an-email"},
        {"password": "short"},
    ],
)
def test_register_rejects_invalid_input(client, bad):
    assert register(client, **bad).status_code == 400


def test_register_rejects_duplicate_email(client):
    assert register(client).status_code == 201
    assert register(client, email="OWNER@example.com").status_code == 409


def test_login_returns_a_token_with_tenant_and_role(client):
    register(client)
    resp = client.post("/api/v1/auth/login", json={"email": GOOD["email"], "password": GOOD["password"]})
    assert resp.status_code == 200
    claims = jwt.decode(resp.get_json()["token"], SECRET, algorithms=["HS256"], issuer="auth-service")
    assert claims["tid"] == "tenant-1"
    assert claims["role"] == "owner"


def test_wrong_password_and_unknown_user_give_the_same_answer(client):
    register(client)
    wrong = client.post("/api/v1/auth/login", json={"email": GOOD["email"], "password": "wrong-password-1"})
    unknown = client.post("/api/v1/auth/login", json={"email": "nobody@example.com", "password": "wrong-password-1"})
    assert wrong.status_code == unknown.status_code == 401
    assert wrong.get_json() == unknown.get_json()


def test_me_with_valid_token(client):
    resp = client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {token_for(client)}"})
    assert resp.status_code == 200
    assert resp.get_json()["email"] == "owner@example.com"


@pytest.mark.parametrize("header", [None, "", "Bearer", "Bearer garbage", "Basic abc"])
def test_me_rejects_missing_or_malformed_token(client, header):
    headers = {"Authorization": header} if header is not None else {}
    assert client.get("/api/v1/auth/me", headers=headers).status_code == 401


def test_me_rejects_expired_token(client, auth):
    register(client)
    past = datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(hours=2)
    claims = {"iss": "auth-service", "sub": "user-1", "tid": "tenant-1", "role": "owner", "exp": past}
    token = jwt.encode(claims, SECRET, algorithm="HS256")
    assert client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {token}"}).status_code == 401


def test_me_rejects_token_signed_with_another_secret(client):
    register(client)
    future = datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(hours=1)
    claims = {"iss": "auth-service", "sub": "user-1", "tid": "tenant-1", "role": "owner", "exp": future}
    forged = jwt.encode(claims, "an-attacker-secret-of-some-length", algorithm="HS256")
    assert client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {forged}"}).status_code == 401


def test_me_rejects_unsigned_token(client):
    """The classic 'alg: none' attack: a token with no signature must not be accepted."""
    register(client)
    future = datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(hours=1)
    claims = {"iss": "auth-service", "sub": "user-1", "tid": "tenant-1", "role": "owner", "exp": future}
    unsigned = jwt.encode(claims, None, algorithm="none")
    assert client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {unsigned}"}).status_code == 401


def test_ready_is_503_when_database_down(auth, monkeypatch):
    def broken():
        raise psycopg2.OperationalError("db down")

    monkeypatch.setattr(auth, "get_conn", broken)
    resp = auth.app.test_client().get("/ready")
    assert resp.status_code == 503


def test_health_does_not_need_database(auth, monkeypatch):
    def broken():
        raise psycopg2.OperationalError("db down")

    monkeypatch.setattr(auth, "get_conn", broken)
    assert auth.app.test_client().get("/health").status_code == 200
