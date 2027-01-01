import json
import logging

import pytest

from app.api.deps import get_db
from app.core.logging import JsonFormatter
from app.main import app
from tests.api.conftest import PASSWORD, login, register_and_login


@pytest.fixture
def logs(caplog):
    caplog.set_level(logging.INFO)

    def read() -> list[dict]:
        return [
            json.loads(JsonFormatter().format(r)) for r in caplog.records if r.name == "app.request"
        ]

    return read


@pytest.fixture
def broken_db():
    def fail():
        raise RuntimeError("database exploded")

    app.dependency_overrides[get_db] = fail
    yield
    app.dependency_overrides.clear()


def test_each_request_is_logged_once_with_an_id(client, logs):
    r = client.get("/health")
    (entry,) = logs()
    assert entry["request_id"] == r.headers["X-Request-ID"]
    assert (entry["method"], entry["path"], entry["status"]) == ("GET", "/health", 200)
    assert entry["duration_ms"] >= 0
    assert entry["level"] == "INFO"


def test_path_is_logged_as_a_template_without_ids(client, logs, auth_headers):
    client.get("/transactions/12345?status=FLAGGED", headers=auth_headers)
    client.get("/no-such-page/secret")
    assert [e["path"] for e in logs()][-2:] == ["/transactions/{transaction_id}", "(no route)"]


def test_personal_data_is_never_logged(client, caplog):
    caplog.set_level(logging.DEBUG, logger="app")
    headers = register_and_login(client, "noa@example.com")
    login(client, "noa@example.com", "wrong")
    client.post("/transactions", json={"merchant": "Shufersal", "amount": "77"}, headers=headers)
    output = "\n".join(JsonFormatter().format(r) for r in caplog.records if r.name[:3] == "app")
    for private in ("noa@example.com", PASSWORD, "Shufersal", headers["Authorization"][7:]):
        assert private not in output


def test_unexpected_error_is_logged_but_not_shown(client, logs, broken_db):
    r = client.get("/stats/summary", headers={"Authorization": "Bearer x"})
    assert r.status_code == 500
    request_id = r.headers["X-Request-ID"]
    assert r.json() == {"detail": "Internal server error", "request_id": request_id}
    (entry,) = logs()
    assert (entry["level"], entry["status"]) == ("ERROR", 500)
    assert entry["request_id"] == request_id
    assert "database exploded" in entry["exception"]
