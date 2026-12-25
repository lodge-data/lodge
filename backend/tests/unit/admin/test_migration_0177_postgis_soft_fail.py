"""Unit test for the 0177 migration's soft-fail behavior.

The migration raises ``CREATE EXTENSION IF NOT EXISTS postgis``,
which fails on Postgres images that don't ship the postgis package.
Halting the entire migration chain there would block every PR after
0177 from deploying. The migration must catch ``NotSupportedError``,
log a warning, and continue.
"""

from __future__ import annotations

import importlib.util
import logging
from pathlib import Path
from unittest.mock import Mock, patch

import pytest
from sqlalchemy.exc import NotSupportedError

pytestmark = pytest.mark.unit


def _load_module():
    path = (
        Path(__file__).resolve().parents[3]
        / "migrations"
        / "versions"
        / "0177_postgis_extension.py"
    )
    spec = importlib.util.spec_from_file_location("migration_0177", path)
    assert spec and spec.loader, "could not locate the 0177 migration file"
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_upgrade_swallows_feature_not_supported(caplog: pytest.LogCaptureFixture) -> None:
    """When the Postgres host doesn't have postgis available,
    upgrade() must log and return cleanly so subsequent migrations
    can run."""
    module = _load_module()
    error = NotSupportedError(
        statement="CREATE EXTENSION IF NOT EXISTS postgis",
        params=None,
        orig=Exception('extension "postgis" is not available'),
    )
    savepoint = Mock()
    connection = Mock()
    connection.begin_nested.return_value = savepoint
    connection.execute.side_effect = error

    with patch.object(module.op, "get_bind", return_value=connection):
        with caplog.at_level(logging.WARNING, logger="alembic.runtime.migration"):
            module.upgrade()

    savepoint.rollback.assert_called_once_with()
    savepoint.commit.assert_not_called()
    assert any("postgis extension is not available" in record.message for record in caplog.records)


def test_upgrade_propagates_unrelated_errors() -> None:
    """Only NotSupportedError is soft-failed. A generic OperationalError
    (e.g. lost connection) must still propagate -- silently swallowing
    arbitrary database errors at migration time would mask real
    failures."""
    module = _load_module()
    from sqlalchemy.exc import OperationalError

    error = OperationalError("connection lost", params=None, orig=Exception("conn"))
    connection = Mock()
    connection.begin_nested.return_value = Mock()
    connection.execute.side_effect = error
    with patch.object(module.op, "get_bind", return_value=connection):
        with pytest.raises(OperationalError):
            module.upgrade()


def test_upgrade_passes_through_when_extension_creates_cleanly() -> None:
    """The happy path -- postgis is installed and CREATE EXTENSION
    succeeds -- should call op.execute exactly once and return."""
    module = _load_module()
    savepoint = Mock()
    connection = Mock()
    connection.begin_nested.return_value = savepoint
    connection.execute.return_value = None
    with patch.object(module.op, "get_bind", return_value=connection):
        module.upgrade()

    assert connection.execute.call_count == 1
    assert "postgis" in str(connection.execute.call_args.args[0]).lower()
    savepoint.commit.assert_called_once_with()
    savepoint.rollback.assert_not_called()
