import pytest
from pydantic import ValidationError

from app.core.config import Settings, normalize_db_url


@pytest.mark.parametrize(
    "url",
    [
        "postgres://u:p@host:5432/db",  # secret-scan:allow
        "postgresql://u:p@host:5432/db",  # secret-scan:allow
        "postgresql+psycopg://u:p@host:5432/db",
    ],
)
def test_normalize_db_url(url):
    assert normalize_db_url(url) == "postgresql+psycopg://u:p@host:5432/db"


@pytest.mark.parametrize("secret", [None, "", "too-short"])
def test_server_refuses_to_start_without_a_strong_jwt_secret(monkeypatch, secret):
    monkeypatch.delenv("JWT_SECRET")
    if secret is not None:
        monkeypatch.setenv("JWT_SECRET", secret)
    with pytest.raises(ValidationError, match="jwt_secret"):
        Settings(_env_file=None)
