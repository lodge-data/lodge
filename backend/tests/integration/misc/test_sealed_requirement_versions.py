"""Retained payloads, identity reuse and transaction failures preserve seals."""

import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlmodel import Session

from backend.core.middleware.principal_context import principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.models.assets.versions import AssetVersion
from backend.models.documents.collab_documents import CollabDocument
from backend.models.knowledge.entities import Entity
from backend.modules.permissions.data_access import work
from backend.modules.permissions.data_access.sealed_removal import run_sealed_removal
from backend.modules.permissions.data_access.vocabulary import VocabularyError, create_key
from backend.tests.integration.misc.test_sealed_requirements import (
    _approve,
    _claim,
    _floor,
    _prepare,
    _withdraw_source,
)
from backend.tests.support.data_access import access_fixture as access_fixture


def test_recreating_same_identity_cannot_drop_the_retained_seal(
    engine, owner_engine, access_fixture
):
    f = access_fixture
    entity, _, source, _ = _prepare(owner_engine, f)
    _withdraw_source(owner_engine, f, source)
    with Session(owner_engine) as session:
        session.execute(text("DELETE FROM entities WHERE id=:id"), {"id": entity})
        session.add(
            Entity(
                id=entity,
                project_id=f.project,
                tenant_id=f.tenant,
                entity_type="record",
                canonical_name="Recreated same identity",
            )
        )
        session.commit()
    with tenant_scope(f.tenant), principal_scope(f.principal), Session(engine) as session:
        assert session.get(Entity, entity) is None


@pytest.mark.parametrize("payload", ["collab", "restricted_property"])
def test_child_payload_change_invalidates_both_queued_approvals(
    engine, owner_engine, access_fixture, payload
):
    f = access_fixture
    entity, _, source, second = _prepare(
        owner_engine, f, property_name="secret" if payload == "restricted_property" else ""
    )
    _withdraw_source(owner_engine, f, source)
    floor = _floor(engine, f)
    _approve(engine, f, floor)
    result = _approve(engine, f, floor, second)
    item = _claim(owner_engine, uuid.UUID(result["work_id"]))
    with Session(owner_engine) as session:
        if payload == "collab":
            session.add(
                CollabDocument(
                    project_id=f.project,
                    tenant_id=f.tenant,
                    asset_kind="entity",
                    asset_id=entity,
                    hocuspocus_name=f"sealed-{entity}",
                    materialized_text="Changed current payload",
                )
            )
        else:
            session.execute(
                text(
                    "UPDATE entity_restricted_properties SET value='\"Changed\"'::jsonb "
                    "WHERE entity_id=:id"
                ),
                {"id": entity},
            )
        session.commit()
    current = _floor(engine, f)
    assert current["version"] > floor["version"] and current["approvals"] == []
    with Session(owner_engine) as session:
        with pytest.raises(DBAPIError, match="source changed"):
            run_sealed_removal(session, item, lambda: Session(owner_engine))
        session.rollback()


def test_real_failed_commit_rolls_back_removal_and_saved_history_stays_hidden(
    engine, owner_engine, access_fixture
):
    f = access_fixture
    entity, _, source, second = _prepare(owner_engine, f)
    with Session(owner_engine) as session:
        saved = AssetVersion(
            project_id=f.project,
            tenant_id=f.tenant,
            asset_kind="entity",
            asset_id=entity,
            snapshot={"complete_value": "Retained protected original"},
        )
        session.add(saved)
        session.flush()
        saved_id = saved.id
        session.commit()
    _withdraw_source(owner_engine, f, source)
    floor = _floor(engine, f)
    _approve(engine, f, floor)
    result = _approve(engine, f, floor, second)
    item = _claim(owner_engine, uuid.UUID(result["work_id"]))
    with Session(owner_engine) as session:
        session.execute(
            text(
                "CREATE TABLE sealed_commit_failure (id integer PRIMARY KEY, parent integer "
                "REFERENCES sealed_commit_failure(id) DEFERRABLE INITIALLY DEFERRED)"
            )
        )
        session.commit()
    try:
        with Session(owner_engine) as session:
            run_sealed_removal(session, item, lambda: Session(owner_engine))
            session.execute(text("INSERT INTO sealed_commit_failure VALUES(1,2)"))
            with pytest.raises(DBAPIError):
                session.commit()
            session.rollback()
            assert session.scalar(
                text(
                    "SELECT removed_at IS NULL FROM lodge_private.sealed_requirements WHERE id=:id"
                ),
                {"id": uuid.UUID(floor["id"])},
            )
        with Session(owner_engine) as session:
            result = run_sealed_removal(session, item, lambda: Session(owner_engine))
            work.finish(session, item, result)
            session.commit()
        with tenant_scope(f.tenant), principal_scope(f.principal), Session(engine) as session:
            assert session.get(Entity, entity) is not None
            assert session.get(AssetVersion, saved_id) is None
    finally:
        with owner_engine.begin() as connection:
            connection.execute(text("DROP TABLE sealed_commit_failure"))


def test_key_mode_is_immutable_and_scope_keys_cannot_be_sealed(owner_engine, access_fixture):
    f = access_fixture
    with Session(owner_engine) as session:
        with pytest.raises(VocabularyError, match="Only a marking"):
            create_key(session, f.project, f.dimension, value="sealed", sealed=True)
        with pytest.raises(DBAPIError, match="fixed"):
            session.execute(
                text("UPDATE access_keys SET sealed=true WHERE id=:id"), {"id": f.marking}
            )
        session.rollback()
