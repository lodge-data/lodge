"""Tests for the lineage registry validation flip.

Pins:

- ``record_edge`` rejects unseeded edge_type strings.
- Tenant-defined types are accepted as soon as an admin adds them
  (no process restart needed).
- ``record_citations`` reads citation types from the registry — a
  tenant adding a custom ``category='citation'`` type can use it
  immediately.
- The ``/citations`` endpoint pulls its filter set from the
  registry too.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

from sqlmodel import Session

from backend.models.access.users import User
from backend.models.assets.edge_type_definitions import (
    CATEGORY_CITATION,
    CATEGORY_SYSTEM,
    CATEGORY_USER,
    AssetEdgeTypeDefinition,
)
from backend.models.documents.documents import Document
from backend.models.knowledge.entities import Entity
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.modules.assets import AssetKind
from backend.modules.lineage.registry import (
    UnknownEdgeTypeError,
    clear_registry_cache,
)
from backend.modules.lineage.service import (
    CitationSource,
    UnknownCitationEdgeTypeError,
    record_citations,
    record_edge,
)

TEST_TENANT_ID = uuid.UUID("00000000-0000-4000-8000-000000000001")


def _project(db_session: Session, admin_user: User, tenant_id: uuid.UUID) -> Project:
    project = Project(
        id=uuid.uuid4(),
        tenant_id=tenant_id,
        name=f"lineage-registry-{uuid.uuid4()}",
        owner_id=admin_user.id,
    )
    db_session.add(project)
    db_session.flush()
    return project


def _datatable(db_session: Session, project: Project, name: str) -> DataTable:
    table = DataTable(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        project_id=project.id,
        display_name=name,
        pg_table_name=f"lineage_registry_{uuid.uuid4().hex}",
    )
    db_session.add(table)
    db_session.flush()
    return table


def _document(db_session: Session, project: Project, title: str = "Source") -> Document:
    document = Document(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        project_id=project.id,
        title=title,
        source_path=f"/tmp/{uuid.uuid4()}.txt",
        mime_type="text/plain",
    )
    db_session.add(document)
    db_session.flush()
    return document


def _entity(db_session: Session, project: Project, name: str = "Target") -> Entity:
    entity = Entity(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="person",
        canonical_name=name,
    )
    db_session.add(entity)
    db_session.flush()
    return entity


def _kwargs(
    db_session: Session,
    admin_user: User,
    *,
    tenant_id: uuid.UUID = TEST_TENANT_ID,
) -> dict:
    project = _project(db_session, admin_user, tenant_id)
    upstream = _datatable(db_session, project, "upstream")
    downstream = _datatable(db_session, project, "downstream")
    return dict(
        upstream_kind=AssetKind.DATATABLE,
        upstream_id=upstream.id,
        downstream_kind=AssetKind.DATATABLE,
        downstream_id=downstream.id,
        tenant_id=tenant_id,
    )


def _citation_ids(
    db_session: Session,
    admin_user: User,
    tenant_id: uuid.UUID,
) -> tuple[uuid.UUID, uuid.UUID]:
    project = _project(db_session, admin_user, tenant_id)
    document = _document(db_session, project)
    entity = _entity(db_session, project)
    return document.id, entity.id


class TestRecordEdgeValidation:
    def test_seeded_type_is_accepted(
        self,
        db_session: Session,
        admin_user: User,
    ) -> None:
        # ``derived_from`` is one of the seeded system types.
        edge = record_edge(db_session, edge_type="derived_from", **_kwargs(db_session, admin_user))
        assert edge.edge_type == "derived_from"

    def test_unseeded_type_is_rejected(
        self,
        db_session: Session,
        admin_user: User,
    ) -> None:
        try:
            record_edge(
                db_session,
                edge_type="not_a_real_type",
                **_kwargs(db_session, admin_user),
            )
        except UnknownEdgeTypeError as exc:
            assert "not_a_real_type" in str(exc)
            return
        raise AssertionError("expected UnknownEdgeTypeError")

    def test_tenant_added_type_picked_up_after_seed(
        self,
        db_session: Session,
        admin_user: User,
    ) -> None:
        """Admin adds a tenant-scoped edge type; the cache refreshes
        on miss and the next call accepts it."""
        tenant_id = uuid.uuid4()
        # Pre-condition: rejected.
        try:
            record_edge(
                db_session,
                edge_type="acme_custom",
                **_kwargs(db_session, admin_user, tenant_id=tenant_id),
            )
            raise AssertionError("expected UnknownEdgeTypeError before seed")
        except UnknownEdgeTypeError:
            pass

        # Seed it.
        defn = AssetEdgeTypeDefinition(
            tenant_id=tenant_id,
            name="acme_custom",
            display_name="Acme Custom",
            category=CATEGORY_USER,
        )
        db_session.add(defn)
        db_session.commit()

        # Now accepted — the registry's on-miss refresh picks it up
        # without a process restart.
        edge = record_edge(
            db_session,
            edge_type="acme_custom",
            **_kwargs(db_session, admin_user, tenant_id=tenant_id),
        )
        assert edge.edge_type == "acme_custom"
        # Cleanup for subsequent tests in this session.
        clear_registry_cache()

    def test_system_type_visible_across_tenants(
        self,
        db_session: Session,
        admin_user: User,
    ) -> None:
        """A NULL-tenant (system) type is visible to every tenant via
        the ``(None, edge_type)`` fallback in ``is_known_edge_type``.

        The other ``record_edge`` tests above pass ``tenant_id=None``,
        which hits the cache key directly and would mask a regression
        that breaks the cross-tenant fallback. This test pins the
        fallback explicitly: tenant_id is a concrete UUID, the edge
        type is system-seeded, and the call must succeed without any
        tenant-specific seeding."""
        tenant_id = uuid.uuid4()
        edge = record_edge(
            db_session,
            edge_type="derived_from",
            **_kwargs(db_session, admin_user, tenant_id=tenant_id),
        )
        assert edge.edge_type == "derived_from"

    def test_deprecated_type_is_rejected(
        self,
        db_session: Session,
        admin_user: User,
    ) -> None:
        """``_load_all`` filters ``WHERE deprecated_at IS NULL`` so a
        deprecated type drops out of the cache and ``record_edge``
        rejects it. This pins the deprecation policy — the admin
        CRUD API exposes ``deprecated_at`` as the recommended path to
        retire a type, and a refactor that drops that filter would
        silently re-admit retired vocabulary."""
        tenant_id = uuid.uuid4()
        defn = AssetEdgeTypeDefinition(
            tenant_id=tenant_id,
            name="retired_type",
            display_name="Retired Type",
            category=CATEGORY_SYSTEM,
            deprecated_at=datetime.now(timezone.utc),
        )
        db_session.add(defn)
        db_session.commit()
        # Force fresh load so the deprecated row would have to slip
        # past the filter to land in the cache.
        clear_registry_cache()

        try:
            record_edge(
                db_session,
                edge_type="retired_type",
                **_kwargs(db_session, admin_user, tenant_id=tenant_id),
            )
        except UnknownEdgeTypeError as exc:
            assert "retired_type" in str(exc)
            clear_registry_cache()
            return
        clear_registry_cache()
        raise AssertionError("expected UnknownEdgeTypeError for deprecated type")


class TestRecordCitationsRegistry:
    def test_seeded_citation_type_accepted(
        self,
        db_session: Session,
        admin_user: User,
    ) -> None:
        from backend.models.assets.edges import EMITTER_KIND_AGENT, EmitterEnvelope

        source_id, target_id = _citation_ids(db_session, admin_user, TEST_TENANT_ID)
        recorded = record_citations(
            db_session,
            target_kind=AssetKind.ENTITY,
            target_id=target_id,
            tenant_id=TEST_TENANT_ID,
            sources=[
                CitationSource(
                    kind=AssetKind.DOCUMENT,
                    id=source_id,
                    edge_type="quotes_from",
                )
            ],
            emitter=EmitterEnvelope(
                emitter_kind=EMITTER_KIND_AGENT,
                user_id=admin_user.id,
            ),
        )
        assert len(recorded) == 1

    def test_non_citation_seeded_type_rejected(
        self,
        db_session: Session,
        admin_user: User,
    ) -> None:
        """``derived_from`` is seeded but ``category='system'``, not
        citation. ``record_citations`` must reject it."""
        from backend.models.assets.edges import EmitterEnvelope

        source_id, target_id = _citation_ids(db_session, admin_user, TEST_TENANT_ID)
        try:
            record_citations(
                db_session,
                target_kind=AssetKind.ENTITY,
                target_id=target_id,
                tenant_id=TEST_TENANT_ID,
                sources=[
                    CitationSource(
                        kind=AssetKind.DOCUMENT,
                        id=source_id,
                        edge_type="derived_from",
                    )
                ],
                emitter=EmitterEnvelope(user_id=admin_user.id),
            )
        except UnknownCitationEdgeTypeError as exc:
            assert "derived_from" in str(exc)
            return
        raise AssertionError("expected UnknownCitationEdgeTypeError")

    def test_tenant_added_citation_type_accepted(
        self,
        db_session: Session,
        admin_user: User,
    ) -> None:
        """An admin can add a tenant-scoped citation type and use it
        immediately — no code change, no migration."""
        from backend.models.assets.edges import EmitterEnvelope

        tenant_id = uuid.uuid4()
        defn = AssetEdgeTypeDefinition(
            tenant_id=tenant_id,
            name="paraphrases",
            display_name="Paraphrases",
            category=CATEGORY_CITATION,
        )
        db_session.add(defn)
        db_session.commit()
        clear_registry_cache()

        source_id, target_id = _citation_ids(db_session, admin_user, tenant_id)
        recorded = record_citations(
            db_session,
            target_kind=AssetKind.ENTITY,
            target_id=target_id,
            tenant_id=tenant_id,
            sources=[
                CitationSource(
                    kind=AssetKind.DOCUMENT,
                    id=source_id,
                    edge_type="paraphrases",
                )
            ],
            emitter=EmitterEnvelope(user_id=admin_user.id),
        )
        assert len(recorded) == 1
        clear_registry_cache()
