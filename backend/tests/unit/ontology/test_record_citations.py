"""Tests for ``record_citations`` (lineage redesign).

Pins the agent contract from the design conversation: every
fact-producing tool write declares the sources it consulted, and
``record_citations`` materializes those declarations as
``cites``-family edges from each source back to the target. The
locator on each edge pins WHERE in the source the fact came from;
edge_metadata['target_locator'] pins WHERE in the target the cited
content was written.
"""

from __future__ import annotations

import uuid

import pytest
from sqlmodel import Session, select

from backend.models.access.users import User
from backend.models.assets.edges import (
    EMITTER_KIND_AGENT,
    AssetEdge,
    EmitterEnvelope,
)
from backend.models.documents.documents import Document
from backend.models.knowledge.entities import Entity
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.modules.assets import AssetKind
from backend.modules.lineage.service import (
    CITATION_EDGE_TYPE_CITES,
    CITATION_EDGE_TYPE_QUOTES_FROM,
    CitationSource,
    UnknownCitationEdgeTypeError,
    record_citations,
)


def _agent_envelope(user: User) -> EmitterEnvelope:
    return EmitterEnvelope(
        emitter_kind=EMITTER_KIND_AGENT,
        user_id=user.id,
        model_id="claude-opus-4-7",
        conversation_id=uuid.uuid4(),
        tool_name="test_write",
    )


def _project(
    session: Session,
    user: User,
    tenant_id: uuid.UUID | None,
) -> Project:
    project = Project(
        tenant_id=tenant_id,
        name=f"Citation project {uuid.uuid4()}",
        owner_id=user.id,
    )
    session.add(project)
    session.flush()
    return project


def _datatable(session: Session, project: Project, name: str) -> DataTable:
    table = DataTable(
        tenant_id=project.tenant_id,
        project_id=project.id,
        display_name=name,
        pg_table_name=f"record_citations_{uuid.uuid4().hex}",
    )
    session.add(table)
    session.flush()
    return table


def _document(session: Session, project: Project, title: str) -> Document:
    document = Document(
        tenant_id=project.tenant_id,
        project_id=project.id,
        title=title,
        source_path=f"/tmp/{uuid.uuid4()}.txt",
        mime_type="text/plain",
    )
    session.add(document)
    session.flush()
    return document


def _entity(session: Session, project: Project) -> Entity:
    entity = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="person",
        canonical_name="Citation target",
    )
    session.add(entity)
    session.flush()
    return entity


class TestRecordCitations:
    def test_emits_edge_for_supported_tenantless_project(
        self,
        db_session: Session,
        admin_user: User,
    ) -> None:
        project = _project(db_session, admin_user, None)
        source = _datatable(db_session, project, "Tenantless citation source")
        target = _datatable(db_session, project, "Tenantless citation target")

        recorded = record_citations(
            db_session,
            target_kind=AssetKind.DATATABLE,
            target_id=target.id,
            sources=[CitationSource(kind=AssetKind.DATATABLE, id=source.id)],
            emitter=_agent_envelope(admin_user),
            tenant_id=None,
            expected_project_id=project.id,
        )
        db_session.flush()

        assert len(recorded) == 1
        assert recorded[0].tenant_id is None
        assert recorded[0].upstream_id == source.id
        assert recorded[0].downstream_id == target.id

    def test_tenantless_citations_reject_cross_project_endpoints(
        self,
        db_session: Session,
        admin_user: User,
    ) -> None:
        source_project = _project(db_session, admin_user, None)
        target_project = _project(db_session, admin_user, None)
        source = _datatable(db_session, source_project, "Foreign citation source")
        target = _datatable(db_session, target_project, "Citation target")

        with pytest.raises(ValueError, match="different projects"):
            record_citations(
                db_session,
                target_kind=AssetKind.DATATABLE,
                target_id=target.id,
                sources=[CitationSource(kind=AssetKind.DATATABLE, id=source.id)],
                emitter=_agent_envelope(admin_user),
                tenant_id=None,
            )

    def test_emits_one_edge_per_source(
        self,
        db_session: Session,
        admin_user: User,
    ) -> None:
        tenant_id = uuid.uuid4()
        project = _project(db_session, admin_user, tenant_id)
        target = _entity(db_session, project)
        document = _document(db_session, project, "Citation source")
        table = _datatable(db_session, project, "Citation table source")
        sources = [
            CitationSource(
                kind=AssetKind.DOCUMENT,
                id=document.id,
                locator={"paragraph_id": 17},
                edge_type=CITATION_EDGE_TYPE_QUOTES_FROM,
            ),
            CitationSource(
                kind=AssetKind.DATATABLE,
                id=table.id,
                locator={"row_ids": [42]},
                edge_type=CITATION_EDGE_TYPE_CITES,
            ),
        ]

        recorded = record_citations(
            db_session,
            target_kind=AssetKind.ENTITY,
            target_id=target.id,
            sources=sources,
            emitter=_agent_envelope(admin_user),
            tenant_id=tenant_id,
        )

        assert len(recorded) == 2
        assert {e.upstream_kind for e in recorded} == {"document", "datatable"}
        edge_types = sorted(e.edge_type for e in recorded)
        assert edge_types == [CITATION_EDGE_TYPE_CITES, CITATION_EDGE_TYPE_QUOTES_FROM]

    def test_locator_carries_source_position(
        self,
        db_session: Session,
        admin_user: User,
    ) -> None:
        tenant_id = uuid.uuid4()
        project = _project(db_session, admin_user, tenant_id)
        target = _entity(db_session, project)
        source = _document(db_session, project, "Located source")
        recorded = record_citations(
            db_session,
            target_kind=AssetKind.ENTITY,
            target_id=target.id,
            target_locator={"property": "employer"},
            sources=[
                CitationSource(
                    kind=AssetKind.DOCUMENT,
                    id=source.id,
                    locator={"paragraph_id": 17},
                    edge_type=CITATION_EDGE_TYPE_QUOTES_FROM,
                )
            ],
            emitter=_agent_envelope(admin_user),
            tenant_id=tenant_id,
        )

        assert len(recorded) == 1
        edge = recorded[0]
        # Source locator goes on the locator column.
        assert edge.locator == {"paragraph_id": 17}
        # Target locator goes in metadata so the locator column
        # remains source-side (matches the UI rendering convention).
        assert edge.edge_metadata is not None
        assert edge.edge_metadata["target_locator"] == {"property": "employer"}

    def test_emitter_envelope_persisted_on_each_edge(
        self,
        db_session: Session,
        admin_user: User,
    ) -> None:
        tenant_id = uuid.uuid4()
        project = _project(db_session, admin_user, tenant_id)
        target = _entity(db_session, project)
        sources = [
            _document(db_session, project, "Emitter source one"),
            _document(db_session, project, "Emitter source two"),
        ]
        envelope = _agent_envelope(admin_user)
        recorded = record_citations(
            db_session,
            target_kind=AssetKind.ENTITY,
            target_id=target.id,
            sources=[CitationSource(kind=AssetKind.DOCUMENT, id=source.id) for source in sources],
            emitter=envelope,
            tenant_id=tenant_id,
        )

        for edge in recorded:
            assert edge.emitter_kind == EMITTER_KIND_AGENT
            assert edge.created_by == admin_user.id
            assert edge.model_id == "claude-opus-4-7"
            assert edge.conversation_id == envelope.conversation_id
            # tool_name lives in metadata, not a column.
            assert edge.edge_metadata is not None
            assert edge.edge_metadata["emitter_tool_name"] == "test_write"

    def test_unknown_citation_edge_type_rejected(
        self,
        db_session: Session,
        admin_user: User,
    ) -> None:
        try:
            record_citations(
                db_session,
                target_kind=AssetKind.ENTITY,
                target_id=uuid.uuid4(),
                sources=[
                    CitationSource(
                        kind=AssetKind.DOCUMENT,
                        id=uuid.uuid4(),
                        edge_type="derived_from",  # system, not a citation
                    )
                ],
                emitter=_agent_envelope(admin_user),
                tenant_id=uuid.uuid4(),
            )
        except UnknownCitationEdgeTypeError as exc:
            assert "derived_from" in str(exc)
            return
        raise AssertionError("expected UnknownCitationEdgeTypeError")

    def test_empty_sources_is_no_op(
        self,
        db_session: Session,
        admin_user: User,
    ) -> None:
        recorded = record_citations(
            db_session,
            target_kind=AssetKind.ENTITY,
            target_id=uuid.uuid4(),
            sources=[],
            emitter=_agent_envelope(admin_user),
            tenant_id=uuid.uuid4(),
        )
        assert recorded == []

    def test_malformed_source_locator_fails_closed(
        self,
        db_session: Session,
        admin_user: User,
    ) -> None:
        with pytest.raises(ValueError, match="document source locator"):
            record_citations(
                db_session,
                target_kind=AssetKind.ENTITY,
                target_id=uuid.uuid4(),
                sources=[
                    CitationSource(
                        kind=AssetKind.DOCUMENT,
                        id=uuid.uuid4(),
                        locator={"line_range": [1, 3]},
                    )
                ],
                emitter=_agent_envelope(admin_user),
                tenant_id=uuid.uuid4(),
            )

    def test_idempotent_within_same_session(
        self,
        db_session: Session,
        admin_user: User,
    ) -> None:
        tenant_id = uuid.uuid4()
        project = _project(db_session, admin_user, tenant_id)
        target = _entity(db_session, project)
        source = _document(db_session, project, "Idempotent source")
        sources = [
            CitationSource(
                kind=AssetKind.DOCUMENT,
                id=source.id,
                edge_type=CITATION_EDGE_TYPE_CITES,
            )
        ]
        first = record_citations(
            db_session,
            target_kind=AssetKind.ENTITY,
            target_id=target.id,
            sources=sources,
            emitter=_agent_envelope(admin_user),
            tenant_id=tenant_id,
        )
        second = record_citations(
            db_session,
            target_kind=AssetKind.ENTITY,
            target_id=target.id,
            sources=sources,
            emitter=_agent_envelope(admin_user),
            tenant_id=tenant_id,
        )

        # Both calls return an edge but the underlying row is the
        # same one (record_edge dedup is by (upstream, downstream,
        # edge_type)).
        assert len(first) == 1
        assert len(second) == 1
        assert first[0].id == second[0].id
        all_edges = list(
            db_session.scalars(select(AssetEdge).where(AssetEdge.downstream_id == target.id)).all()
        )
        assert len(all_edges) == 1
