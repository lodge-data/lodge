"""Prepared join scratch holds raw identity values, so only the system worker reads it."""

import uuid
from types import SimpleNamespace

from sqlalchemy import func, select, text
from sqlmodel import Session

from backend.models.projects.projects import Project
from backend.models.tables.tabular_materialization_scratch import (
    TabularMaterializationPreparedJoinMatch,
)
from backend.modules.ontology.tabular_mapping.materialization.join_match_resume import (
    prepare_or_replay_join_matches,
)
from backend.tests.integration.tabular.test_tabular_join_match_resume import (
    _builder,
    _fixture,
    _prepare,
    _source_rows,
)
from backend.tests.integration.tabular.test_tabular_join_match_resume import (
    db_session as db_session,
)


def test_prepared_identity_values_are_not_readable_by_the_runtime_role(
    db_session: Session, project: Project
) -> None:
    fixture = _fixture(db_session, project)
    store = _prepare(db_session, fixture, _source_rows(fixture), _builder(fixture, []))
    store.close()
    assert db_session.scalar(
        select(func.count()).select_from(TabularMaterializationPreparedJoinMatch)
    )
    db_session.execute(text("SET LOCAL ROLE lodge_app"))
    try:
        assert (
            db_session.scalar(
                text("SELECT count(*) FROM tabular_materialization_prepared_join_matches")
            )
            == 0
        )
        assert (
            db_session.scalar(
                text("SELECT count(*) FROM tabular_materialization_join_preparation_cursors")
            )
            == 0
        )
    finally:
        db_session.execute(text("RESET ROLE"))


def test_governed_execution_rebuilds_without_reading_private_scratch(engine):
    rebuilt = object()
    with Session(engine) as session:
        result = prepare_or_replay_join_matches(
            session,
            run=object(),
            source_mapping=object(),
            source_datatable=object(),
            target_mappings=[],
            relationships={},
            rows=SimpleNamespace(snapshot_token=f"transaction:{uuid.uuid4()}"),
            scratch=object(),
            phase_checkpoint=lambda: None,
            build_store=lambda: rebuilt,
            progress_callback=None,
            stage_timings_sec=None,
        )
    assert result is rebuilt
