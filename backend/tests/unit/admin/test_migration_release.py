"""Runtime work waits for the actual completed, known activation revision."""

from unittest.mock import MagicMock

import pytest
from alembic.config import Config

from backend.migrations import release


@pytest.mark.parametrize(
    ("current", "required", "ready"),
    [
        (["0751"], "0754b", False),
        (["0752"], "0754b", False),
        (["0752a"], "0754b", False),
        (["0753"], "0754b", False),
        (["0754"], "0754b", False),
        (["0754a"], "0754b", False),
        (["0754b"], "0754b", True),
        (["0754b"], "0751", True),
        (["unknown-release"], "0754b", False),
        (["head"], "0754b", False),
        (["075"], "0754b", False),
        (["0754b"], "unknown-release", False),
        (["0752", "0754b"], "0754b", False),
        ([], "0754b", False),
    ],
)
def test_runtime_requires_a_completed_known_revision(current, required, ready):
    session = MagicMock()
    session.execute.return_value.scalars.return_value = iter(current)
    assert release.revision_is_applied(session, required) is ready
    assert session.execute.call_count == 1


def test_compatible_preparation_stops_before_custody_activation(monkeypatch):
    engine = MagicMock()
    migration = MagicMock()
    migration.get_current_revision.return_value = "0752"
    monkeypatch.setattr(release, "create_engine", lambda *args, **kwargs: engine)
    monkeypatch.setattr(release.MigrationContext, "configure", lambda *args: migration)
    assert release.preparation_target(Config("backend/alembic.ini")) == "0754a"
