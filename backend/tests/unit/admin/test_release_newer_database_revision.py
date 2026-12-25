"""A replica of the serving release restarts against schema a newer release prepared."""

from types import SimpleNamespace

import pytest
from alembic.config import Config
from alembic.script.revision import ResolutionError

from backend import app_database
from backend.migrations import release

NEWER = "9999_from_a_newer_release"


def _config() -> Config:
    config = Config("backend/alembic.ini")
    config.set_main_option("script_location", "backend/migrations")
    config.set_main_option("sqlalchemy.url", "postgresql://unused/unused_test")
    return config


def test_unknown_revision_has_nothing_to_prepare(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(release, "_current_revision", lambda _config: NEWER)
    assert release.startup_target(_config()) is None


def test_head_revision_prepares_to_head(monkeypatch: pytest.MonkeyPatch) -> None:
    head = release._release_script().get_current_head()
    monkeypatch.setattr(release, "_current_revision", lambda _config: head)
    assert release.startup_target(_config()) == "head"


def test_release_tool_still_fails_closed_on_an_unknown_revision(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(release, "_current_revision", lambda _config: NEWER)
    with pytest.raises(ResolutionError, match=NEWER):
        release.preparation_target(_config())


def test_startup_serves_newer_schema_without_migrating(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(app_database, "settings", SimpleNamespace(debug=False))
    monkeypatch.setattr(
        app_database, "owner_database_url", lambda: "postgresql://unused/unused_test"
    )
    monkeypatch.setattr(app_database, "startup_target", lambda _config: None)

    def refuse(*_args: object, **_kwargs: object) -> None:
        raise AssertionError("an older release must not run migrations")

    monkeypatch.setattr(app_database.alembic_command, "upgrade", refuse)
    app_database.run_migrations()
