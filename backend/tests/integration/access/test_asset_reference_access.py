"""References and recipient payloads obey actual canonical source decisions."""

import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlmodel import Session

from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
from backend.models.assets.bookmarks import UserAssetBookmark
from backend.models.assets.tags import AssetTag
from backend.models.documents.documents import Document, DocumentChunk
from backend.models.knowledge.entities import Entity
from backend.models.projects.asset_pins import ProjectAssetPin
from backend.modules.notifications.access import RecipientAccess
from backend.modules.permissions.data_access import marking_operator as operator
from backend.modules.permissions.data_access.store import (
    intern_requirements,
    replace_principal_grants,
)
from backend.modules.permissions.data_access.tuples import AccessRequirements
from backend.tests.support.data_access import access_fixture as access_fixture
from backend.tests.support.marking_operators import _as, _setup


def _classify(engine, f, entity, *, operation="read", property_name=None):
    with _as(engine, f) as session:
        operator.assign_marking(
            session,
            f.project,
            f.marking,
            uuid.UUID(f.principal.principal_id),
            target_kind="entity",
            target_id=entity,
            property_name=property_name,
            operations=[operation],
        )
        session.commit()


def _references(owner, f, entity):
    with Session(owner) as session:
        session.add_all(
            [
                AssetTag(
                    tenant_id=f.tenant,
                    project_id=f.project,
                    asset_kind="entity",
                    asset_id=entity,
                    label="Protected source",
                ),
                ProjectAssetPin(
                    tenant_id=f.tenant,
                    project_id=f.project,
                    asset_kind="entity",
                    asset_id=entity,
                ),
                UserAssetBookmark(
                    tenant_id=f.tenant,
                    user_id=uuid.UUID(f.principal.principal_id),
                    asset_kind="entity",
                    asset_id=entity,
                    note="Protected source",
                ),
            ]
        )
        session.commit()


def _grant(owner, f):
    with Session(owner) as session:
        replace_principal_grants(
            session,
            f.project,
            f.principal,
            source_kind="direct",
            source_id=uuid.uuid4(),
            key_ids=[f.marking],
        )
        session.commit()


def test_raw_reference_reads_and_bulk_deletes_follow_current_source(
    engine, owner_engine, access_fixture
):
    f = access_fixture
    entity = _setup(owner_engine, f)
    _references(owner_engine, f, entity)
    _classify(engine, f, entity)
    for table in ("asset_tags", "project_asset_pins", "user_asset_bookmarks"):
        with _as(engine, f) as session:
            assert (
                session.scalar(
                    text(f"SELECT count(*) FROM {table} WHERE asset_id=:id"), {"id": entity}
                )
                == 0
            )
            assert (
                session.execute(
                    text(f"DELETE FROM {table} WHERE asset_id=:id RETURNING id"), {"id": entity}
                ).all()
                == []
            )
            session.commit()
    _grant(owner_engine, f)
    for table in ("asset_tags", "project_asset_pins", "user_asset_bookmarks"):
        with _as(engine, f) as session:
            assert (
                session.scalar(
                    text(f"SELECT count(*) FROM {table} WHERE asset_id=:id"), {"id": entity}
                )
                == 1
            )


def test_write_only_source_decision_blocks_actual_metadata_dml_without_hiding_reads(
    engine, owner_engine, access_fixture
):
    f = access_fixture
    entity = _setup(owner_engine, f)
    _references(owner_engine, f, entity)
    _classify(engine, f, entity, operation="write")
    with _as(engine, f) as session:
        assert session.get(Entity, entity) is not None
        assert (
            session.scalar(
                text("SELECT count(*) FROM asset_tags WHERE asset_id=:id"), {"id": entity}
            )
            == 1
        )
        assert (
            session.execute(
                text("UPDATE asset_tags SET label='Changed' WHERE asset_id=:id RETURNING id"),
                {"id": entity},
            ).all()
            == []
        )
        assert (
            session.execute(
                text("DELETE FROM asset_tags WHERE asset_id=:id RETURNING id"), {"id": entity}
            ).all()
            == []
        )
    with _as(engine, f) as session, pytest.raises(DBAPIError, match="row-level security"):
        session.add(
            AssetTag(
                tenant_id=f.tenant,
                project_id=f.project,
                asset_kind="entity",
                asset_id=entity,
                label="Another label",
            )
        )
        session.flush()
    _grant(owner_engine, f)
    with _as(engine, f) as session:
        assert (
            session.execute(
                text("UPDATE asset_tags SET label='Changed' WHERE asset_id=:id RETURNING id"),
                {"id": entity},
            ).first()
            is not None
        )
        session.commit()


@pytest.mark.parametrize("property_name", [None, "secret"])
@pytest.mark.parametrize("global_admin", [False, True])
def test_system_connection_notification_checks_current_recipient_and_complete_source(
    engine, owner_engine, access_fixture, property_name, global_admin
):
    f = access_fixture
    entity = _setup(owner_engine, f)
    actor = uuid.UUID(f.principal.principal_id)
    _classify(engine, f, entity, property_name=property_name)
    if global_admin:
        with owner_engine.begin() as connection:
            connection.execute(
                text("UPDATE users SET is_admin=true,tenant_id=NULL WHERE id=:id"),
                {"id": actor},
            )
    with principal_scope(AccessPrincipal("guest", "unrelated")), Session(owner_engine) as session:
        reader = RecipientAccess(session, actor)
        assert not reader.asset_allowed(f.project, "entity", entity)
        reader.prepare([(f.tenant, f.project, "entity", entity, "asset.renamed")])
        assert not reader.asset_allowed(f.project, "entity", entity)
    _grant(owner_engine, f)
    with principal_scope(AccessPrincipal("guest", "unrelated")), Session(owner_engine) as session:
        reader = RecipientAccess(session, actor)
        reader.prepare([(f.tenant, f.project, "entity", entity, "asset.renamed")])
        assert reader.asset_allowed(f.project, "entity", entity)
        assert not reader.asset_allowed(f.project, "entity", uuid.uuid4())
        assert not reader.asset_allowed(f.project, "unknown", entity)
    with owner_engine.begin() as connection:
        connection.execute(text("UPDATE users SET is_active=false WHERE id=:id"), {"id": actor})
    with Session(owner_engine) as session:
        assert not RecipientAccess(session, actor).asset_allowed(f.project, "entity", entity)


def test_system_notification_admission_includes_independently_hidden_document_children(
    engine, owner_engine, access_fixture
):
    f = access_fixture
    actor = uuid.UUID(f.principal.principal_id)
    with Session(owner_engine) as session:
        document = Document(
            tenant_id=f.tenant,
            project_id=f.project,
            title="Shared document",
            source_path="shared-document.txt",
        )
        session.add(document)
        session.flush()
        identifier = document.id
        child = DocumentChunk(
            tenant_id=f.tenant,
            document_id=identifier,
            chunk_index=0,
            content="Private previous excerpt",
        )
        session.add(child)
        session.flush()
        requirement = intern_requirements(
            session, f.project, AccessRequirements(markings=frozenset({f.marking}))
        )
        session.execute(
            text("UPDATE document_chunks SET own_access_tuple_id=:tuple WHERE id=:id"),
            {"tuple": requirement, "id": child.id},
        )
        session.commit()
    with _as(engine, f) as session:
        assert session.get(Document, identifier) is not None
        assert (
            session.scalar(
                text("SELECT count(*) FROM document_chunks WHERE document_id=:id"),
                {"id": identifier},
            )
            == 0
        )
    with Session(owner_engine) as session:
        assert not RecipientAccess(session, actor).asset_allowed(f.project, "document", identifier)
    _grant(owner_engine, f)
    with Session(owner_engine) as session:
        assert RecipientAccess(session, actor).asset_allowed(f.project, "document", identifier)
