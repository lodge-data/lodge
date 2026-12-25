from __future__ import annotations

from backend.config import Settings

_SECRET_KEY = "test-secret-key-for-database-echo-config"


def test_database_echo_defaults_false() -> None:
    settings = Settings(secret_key=_SECRET_KEY, _env_file=None)

    assert settings.database_echo is False


def test_database_echo_reads_lodge_database_echo(monkeypatch) -> None:
    monkeypatch.setenv("LODGE_DATABASE_ECHO", "true")

    settings = Settings(secret_key=_SECRET_KEY, _env_file=None)

    assert settings.database_echo is True
