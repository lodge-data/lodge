from __future__ import annotations

import pytest
from sqlalchemy import event
from sqlmodel import Session

from backend.models.base import utcnow
from backend.models.knowledge.entities import Entity
from backend.models.projects.projects import Project
from backend.modules.ontology.identity_resolution.candidates.embedding_blocking import (
    embedding_blocked_candidate_pairs,
)
from backend.modules.ontology.identity_resolution.candidates.embedding_refresh import (
    refresh_entity_embeddings,
)
from backend.modules.ontology.identity_resolution.candidates.remote_ann import (
    _load_embedding_metadata,
    _metadata_digest,
)
from backend.modules.ontology.identity_resolution.type_scope import candidate_type_scope

pytestmark = pytest.mark.usefixtures("acting_admin")

MODEL_VERSION = "encoder-inactive-mask-test"


def _add_entity(session: Session, project: Project, name: str) -> Entity:
    entity = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="person",
        canonical_name=name,
        aliases=[],
        properties={},
        mention_count=1,
    )
    session.add(entity)
    session.flush()
    return entity


def _embed(texts: list[str]) -> list[list[float]]:
    return [[1.0] + [0.0] * 1023 for _text in texts]


def _metadata(session: Session, project: Project):
    scope = candidate_type_scope(
        session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="person",
    )
    return _load_embedding_metadata(
        session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        model_version=MODEL_VERSION,
        scope=scope,
        active_revision_id=None,
        shard_count=1,
        shard_index=0,
        source_frontier_entity_ids=None,
    )


def test_retained_archived_embedding_is_left_out_of_the_remote_index(
    db_session: Session,
    project: Project,
) -> None:
    keeper = _add_entity(db_session, project, "Keeper")
    retired = _add_entity(db_session, project, "Retired")
    refresh_entity_embeddings(
        db_session,
        _embed,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="person",
        model_version=MODEL_VERSION,
        prune_archived=False,
    )
    before = _metadata(db_session, project)

    retired.archived_at = utcnow()
    db_session.add(retired)
    db_session.flush()
    retained = refresh_entity_embeddings(
        db_session,
        _embed,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="person",
        model_version=MODEL_VERSION,
        prune_archived=False,
    )
    after = _metadata(db_session, project)

    assert retained == {"entities": 1, "embedded": 0, "skipped": 1, "removed": 0}
    # The stored vector is kept, but a retired record is no longer sent to the index.
    assert _metadata_digest(after) != _metadata_digest(before)
    status_by_id = {row.entity_id: (row.is_active, row.is_source) for row in after}
    assert status_by_id == {keeper.id: (True, True)}
    blocked = embedding_blocked_candidate_pairs(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="person",
        model_version=MODEL_VERSION,
        safety_cap=5,
        max_distance=1.0,
        max_candidate_pairs=100,
    )
    assert blocked.stats["ann_total_entities"] == 1
    assert blocked.stats["ann_embedded_entities"] == 1

    pruned = refresh_entity_embeddings(
        db_session,
        _embed,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="person",
        model_version=MODEL_VERSION,
        prune_archived=True,
    )
    assert pruned["removed"] == 1
    assert {row.entity_id for row in _metadata(db_session, project)} == {keeper.id}


def test_embedding_metadata_query_streams_rows(
    db_session: Session,
    project: Project,
) -> None:
    _add_entity(db_session, project, "Streamed")
    refresh_entity_embeddings(
        db_session,
        _embed,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="person",
        model_version=MODEL_VERSION,
        prune_archived=False,
    )
    connection = db_session.connection()
    observed_options: list[dict[str, object]] = []

    def capture_execution_options(
        _connection,
        _cursor,
        statement,
        _parameters,
        context,
        _executemany,
    ) -> None:
        if "FROM entity_embeddings embedding" in statement:
            observed_options.append(dict(context.execution_options))

    event.listen(connection, "before_cursor_execute", capture_execution_options)
    try:
        assert len(_metadata(db_session, project)) == 1
    finally:
        event.remove(connection, "before_cursor_execute", capture_execution_options)

    assert observed_options
    assert observed_options[-1]["stream_results"] is True
    assert observed_options[-1]["yield_per"] == 4096
