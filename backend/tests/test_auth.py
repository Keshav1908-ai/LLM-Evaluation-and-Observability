from __future__ import annotations

from sqlalchemy import select

from app.core.database import get_sessionmaker
from app.models import User
from tests.conftest import STRONG_PASSWORD, ApiClient, make_http, signup


async def test_register_login_me_logout() -> None:
    client = ApiClient(make_http())
    r = await client.post("/api/v1/auth/register", json={"email": "Alice@Example.com", "password": STRONG_PASSWORD, "full_name": "Alice"})
    assert r.status_code == 201
    body = r.json()
    assert body["user"]["email"] == "alice@example.com"
    assert "password_hash" not in str(body)
    # Session cookie is HttpOnly; CSRF cookie readable
    set_cookie = r.headers.get_list("set-cookie")
    assert any("llminsight_session=" in c and "HttpOnly" in c for c in set_cookie)
    assert any("llminsight_csrf=" in c and "HttpOnly" not in c for c in set_cookie)

    me = await client.get("/api/v1/auth/me")
    assert me.status_code == 200 and me.json()["user"]["full_name"] == "Alice"

    assert (await client.post("/api/v1/auth/logout")).status_code == 204
    assert (await client.get("/api/v1/auth/me")).status_code == 401

    login = await client.post("/api/v1/auth/login", json={"email": "alice@example.com", "password": STRONG_PASSWORD})
    assert login.status_code == 200
    assert (await client.get("/api/v1/auth/me")).status_code == 200


async def test_password_is_argon2id_hashed() -> None:
    await signup(email="hash@example.com")
    async with get_sessionmaker()() as db:
        user = await db.scalar(select(User).where(User.email == "hash@example.com"))
    assert user is not None and user.password_hash.startswith("$argon2id$")


async def test_wrong_password_and_unknown_user_same_error() -> None:
    await signup(email="bob@example.com")
    c = make_http()
    r1 = await c.post("/api/v1/auth/login", json={"email": "bob@example.com", "password": "wrong-Password-1"})
    r2 = await c.post("/api/v1/auth/login", json={"email": "nobody@example.com", "password": "wrong-Password-1"})
    assert r1.status_code == r2.status_code == 401
    assert r1.json()["error"]["message"] == r2.json()["error"]["message"]


async def test_weak_password_rejected() -> None:
    c = make_http()
    r = await c.post("/api/v1/auth/register", json={"email": "weak@example.com", "password": "password"})
    assert r.status_code == 422
    assert r.json()["error"]["code"] == "validation_error"


async def test_duplicate_email_conflict() -> None:
    await signup(email="dup@example.com")
    c = make_http()
    r = await c.post("/api/v1/auth/register", json={"email": "dup@example.com", "password": STRONG_PASSWORD})
    assert r.status_code == 409


async def test_csrf_required_for_mutations(api: ApiClient) -> None:
    # Same cookies, but no X-CSRF-Token header
    r = await api.c.post("/api/v1/organizations", json={"name": "NoCsrf"})
    assert r.status_code == 403
    assert r.json()["error"]["code"] == "csrf_failed"
    r = await api.c.post("/api/v1/organizations", json={"name": "NoCsrf"}, headers={"X-CSRF-Token": "forged"})
    assert r.status_code == 403


async def test_password_reset_flow_revokes_sessions() -> None:
    client = await signup(email="reset@example.com")
    r = await client.post("/api/v1/auth/forgot-password", json={"email": "reset@example.com"})
    token = r.json()["dev_reset_token"]
    assert token
    # Unknown email returns identical message and no token
    r2 = await client.post("/api/v1/auth/forgot-password", json={"email": "ghost@example.com"})
    assert r2.json()["message"] == r.json()["message"] and r2.json()["dev_reset_token"] is None

    new_pw = "Brand-New-Passw0rd!"
    assert (await client.post("/api/v1/auth/reset-password", json={"token": token, "password": new_pw})).status_code == 204
    # old session revoked
    assert (await client.get("/api/v1/auth/me")).status_code == 401
    # token single-use
    assert (await client.post("/api/v1/auth/reset-password", json={"token": token, "password": new_pw})).status_code == 422
    c = make_http()
    assert (await c.post("/api/v1/auth/login", json={"email": "reset@example.com", "password": new_pw})).status_code == 200


async def test_theme_preference_persists(api: ApiClient) -> None:
    r = await api.patch("/api/v1/auth/me", json={"preferences": {"theme": "light"}})
    assert r.status_code == 200
    assert (await api.get("/api/v1/auth/me")).json()["user"]["preferences"]["theme"] == "light"


async def test_wrong_current_password_keeps_session(api: ApiClient) -> None:
    r = await api.post("/api/v1/auth/change-password", json={"current_password": "nope-Wrong-123", "new_password": "Another-Passw0rd!"})
    assert r.status_code == 422
    assert r.json()["error"]["details"][0]["loc"][-1] == "current_password"
    assert (await api.get("/api/v1/auth/me")).status_code == 200  # still signed in
