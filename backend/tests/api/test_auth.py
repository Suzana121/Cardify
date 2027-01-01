from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select, text, update

from app.core.security import create_access_token
from app.db.session import SessionLocal
from app.models import AuthSession, LoginThrottle, User
from tests.api.conftest import PASSWORD, login, register_and_login


def test_health(client):
    assert client.get("/health").json() == {"status": "ok", "db": "ok"}


def test_register_login_and_me(client):
    headers = register_and_login(client, "Noa@Example.com")
    r = client.get("/auth/me", headers=headers)
    assert r.status_code == 200
    body = r.json()
    assert body["email"] == "noa@example.com"  # stored lower-cased
    assert "hashed_password" not in body


def test_duplicate_email_is_rejected(client):
    register_and_login(client, "noa@example.com")
    r = client.post(
        "/auth/register",
        json={"email": "NOA@example.com", "password": "another long password"},  # secret-scan:allow
    )
    assert r.status_code == 409


def test_short_password_is_rejected(client):
    r = client.post("/auth/register", json={"email": "a@example.com", "password": "short"})
    assert r.status_code == 422


def test_wrong_password(client):
    register_and_login(client, "noa@example.com")
    r = client.post(
        "/auth/login",
        data={"username": "noa@example.com", "password": "wrong-pass"},  # secret-scan:allow
    )
    assert r.status_code == 401


def test_me_requires_token(client):
    assert client.get("/auth/me").status_code == 401


def test_garbage_token(client):
    r = client.get("/auth/me", headers={"Authorization": "Bearer not-a-jwt"})
    assert r.status_code == 401


def test_expired_token(client):
    register_and_login(client, "noa@example.com")
    with SessionLocal() as db:
        session = db.scalar(select(AuthSession))
        token = create_access_token(session.user_id, session.id, datetime.now(UTC))
    assert client.get("/auth/me", headers=bearer(token)).status_code == 401


def test_token_for_unknown_session(client):
    register_and_login(client, "noa@example.com")
    token = create_access_token(1, "made-up", datetime.now(UTC) + timedelta(hours=1))
    assert client.get("/auth/me", headers=bearer(token)).status_code == 401


def test_session_of_one_user_cannot_be_used_as_another(client):
    register_and_login(client, "noa@example.com")
    register_and_login(client, "eve@example.com")
    with SessionLocal() as db:
        noa, eve = db.scalars(select(User).order_by(User.id))
        eve_session = db.scalar(select(AuthSession).where(AuthSession.user_id == eve.id))
        token = create_access_token(noa.id, eve_session.id, eve_session.expires_at)
    assert client.get("/auth/me", headers=bearer(token)).status_code == 401


def bearer(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


# --- every private route refuses anonymous callers ---

PUBLIC = {("GET", "/health"), ("POST", "/auth/register"), ("POST", "/auth/login")}


def test_every_other_route_requires_login(client):
    """Reads the real route list, so a new route without a login check fails here."""
    checked = 0
    for path, operations in client.get("/openapi.json").json()["paths"].items():
        for method in operations:
            if (method.upper(), path) in PUBLIC:
                continue
            r = client.request(method, path.replace("{transaction_id}", "1"))
            assert r.status_code == 401, f"{method} {path} answered {r.status_code}"
            checked += 1
    assert checked >= 9


# --- passwords ---


@pytest.mark.parametrize("password", ["fourteen chars", "x" * 129])
def test_password_length_limits(client, password):
    r = client.post("/auth/register", json={"email": "a@example.com", "password": password})
    assert r.status_code == 422
    assert password not in r.text  # validation errors must not echo the password


def test_long_hebrew_password_works_and_is_not_truncated(client):
    password = "סיסמה ארוכה מאוד " * 7
    headers = register_and_login(client, "noa@example.com", password)
    assert client.get("/auth/me", headers=headers).status_code == 200
    assert login(client, "noa@example.com", password[:-1]).status_code == 401


# --- guessing passwords ---


def test_unknown_email_and_wrong_password_look_the_same(client):
    register_and_login(client, "noa@example.com")
    for _ in range(6):
        wrong = login(client, "noa@example.com", "wrong")
        unknown = login(client, "nobody@example.com", "wrong")
        assert (wrong.status_code, wrong.json()) == (unknown.status_code, unknown.json())
    assert wrong.status_code == 429


def test_lockout_blocks_even_the_right_password_then_ends(client):
    register_and_login(client, "noa@example.com")
    assert [login(client, "noa@example.com", "wrong").status_code for _ in range(5)] == [401] * 5
    blocked = login(client, "NOA@example.com")
    assert blocked.status_code == 429
    assert 0 < int(blocked.headers["Retry-After"]) <= 60

    with SessionLocal.begin() as db:
        db.execute(update(LoginThrottle).values(blocked_until=datetime.now(UTC)))
    assert login(client, "noa@example.com", "wrong").status_code == 401
    assert int(login(client, "noa@example.com").headers["Retry-After"]) > 60  # the delay grows

    with SessionLocal.begin() as db:
        db.execute(update(LoginThrottle).values(blocked_until=datetime.now(UTC)))
    assert login(client, "noa@example.com").status_code == 200
    assert login(client, "noa@example.com", "wrong").status_code == 401  # counter was cleared


def test_lockout_affects_only_that_account(client):
    register_and_login(client, "noa@example.com")
    register_and_login(client, "eve@example.com")
    for _ in range(6):
        login(client, "noa@example.com", "wrong")
    assert login(client, "eve@example.com").status_code == 200


# --- sessions ---


def test_logout_ends_only_this_session(client):
    first = register_and_login(client, "noa@example.com")
    second = bearer(login(client, "noa@example.com").json()["access_token"])
    assert client.post("/auth/logout", headers=first).status_code == 204
    assert client.get("/auth/me", headers=first).status_code == 401
    assert client.get("/auth/me", headers=second).status_code == 200


def test_change_password_ends_other_sessions(client):
    here = register_and_login(client, "noa@example.com")
    elsewhere = bearer(login(client, "noa@example.com").json()["access_token"])
    new = "a completely new password"
    r = client.post(
        "/auth/change-password",
        json={"current_password": PASSWORD, "new_password": new},
        headers=here,
    )
    assert r.status_code == 204
    assert client.get("/auth/me", headers=here).status_code == 200
    assert client.get("/auth/me", headers=elsewhere).status_code == 401
    assert login(client, "noa@example.com").status_code == 401
    assert login(client, "noa@example.com", new).status_code == 200


def test_change_password_needs_the_current_one_and_limits_guesses(client):
    headers = register_and_login(client, "noa@example.com")
    body = {"current_password": "wrong", "new_password": "a completely new password"}
    codes = [
        client.post("/auth/change-password", json=body, headers=headers).status_code
        for _ in range(6)
    ]
    assert codes == [403] * 5 + [429]


def test_deleting_a_user_ends_their_sessions(client):
    headers = register_and_login(client, "noa@example.com")
    with SessionLocal.begin() as db:
        db.execute(text("DELETE FROM users"))
    assert client.get("/auth/me", headers=headers).status_code == 401
