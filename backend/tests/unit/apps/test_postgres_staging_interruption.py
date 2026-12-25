"""Driver interrupts must survive rollback of invalidated staging connections."""

from contextlib import nullcontext
from unittest.mock import MagicMock

import pytest
from dramatiq.middleware import Shutdown
from sqlalchemy import create_engine, text

from backend.core.io.postgres_staging import ensure_reusable_copy_stage
from backend.modules.ontology.tabular_mapping.materialization.existing_entity_updates import (
    _ensure_scratch_hooks,
)


@pytest.mark.parametrize("savepoint", [False, True])
@pytest.mark.parametrize("stage_kind", ["existing_entities", "copy_values"])
def test_driver_shutdown_survives_staging_rollback(
    stage_kind: str, savepoint: bool, monkeypatch: pytest.MonkeyPatch
) -> None:
    engine = create_engine("sqlite://")
    shutdown = Shutdown("worker stopped during contribution write")
    try:
        with pytest.raises(Shutdown) as caught, engine.connect() as connection:
            if stage_kind == "existing_entities":
                _ensure_scratch_hooks(connection)
            else:
                session = MagicMock()
                session.connection.return_value = connection
                ensure_reusable_copy_stage(
                    session, stage_table="tmp_contributions", like_table="contributions"
                )
            connection.execute(text("SELECT 1"))

            def interrupted_execute(*_args, **_kwargs):
                raise shutdown

            # Real SQLAlchemy driver-error handling invalidates the physical
            # connection for a BaseException before context-manager rollback.
            with connection.begin_nested() if savepoint else nullcontext():
                monkeypatch.setattr(engine.dialect, "do_execute", interrupted_execute)
                connection.execute(text("SELECT 2"))
        assert caught.value is shutdown
        assert connection.invalidated or connection.closed
    finally:
        engine.dispose()


@pytest.mark.parametrize("connection_state", ["absent", "invalidated", "closed"])
def test_error_callbacks_never_reconnect_unavailable_connection(connection_state: str) -> None:
    from types import SimpleNamespace

    from backend.core.io.postgres_staging import _forget_failed_stage_transaction
    from backend.modules.ontology.tabular_mapping.materialization.existing_entity_updates import (
        _forget_failed_scratch_transaction,
    )

    class UnavailableConnection:
        invalidated = connection_state == "invalidated"
        closed = connection_state == "closed"

        @property
        def info(self):
            raise AssertionError("error cleanup attempted to reconnect")

    context = SimpleNamespace(
        connection=None if connection_state == "absent" else UnavailableConnection()
    )
    assert _forget_failed_stage_transaction(context) is None
    assert _forget_failed_scratch_transaction(context) is None
