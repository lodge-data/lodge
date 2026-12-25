"""Workspace search and exact totals obey the same live row policies."""

import uuid
from datetime import UTC, datetime

from sqlalchemy import text
from sqlmodel import Session

from backend.core.middleware.principal_context import principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.models.knowledge.entities import Entity
from backend.modules.assets import AssetKind, count_project_assets, list_project_assets
from backend.modules.permissions.data_access.store import (
    intern_requirements,
    replace_principal_grants,
)
from backend.modules.permissions.data_access.tuples import AccessRequirements, ScopeRequirement
from backend.tests.support.data_access import AccessFixture
from backend.tests.support.data_access import access_fixture as access_fixture


def test_workspace_search_rechecks_stale_hits_and_grant_revocation(
    engine, owner_engine, access_fixture: AccessFixture
):
    f = access_fixture
    source = uuid.uuid4()
    ids = []
    with Session(owner_engine) as session:
        for key in (f.first, f.second):
            entity = Entity(
                project_id=f.project,
                tenant_id=f.tenant,
                entity_type="Person",
                canonical_name="Matching person",
            )
            session.add(entity)
            session.flush()
            tuple_id = intern_requirements(
                session,
                f.project,
                AccessRequirements(frozenset({ScopeRequirement(f.dimension, frozenset({key}))})),
            )
            session.execute(
                text("UPDATE entities SET own_access_tuple_id=:tuple WHERE id=:id"),
                {"tuple": tuple_id, "id": entity.id},
            )
            ids.append(entity.id)
        replace_principal_grants(
            session,
            f.project,
            f.principal,
            source_kind="direct",
            source_id=source,
            key_ids=[f.first],
        )
        session.commit()

    def results():
        with Session(engine) as session:
            filters = dict(
                kinds=[AssetKind.ENTITY],
                q="matching",
                q_refs={(AssetKind.ENTITY.value, entity_id) for entity_id in ids},
            )
            rows = list_project_assets(session, f.project, include_asset_details=False, **filters)
            total = count_project_assets(session, f.project, **filters)
            return {row.id for row in rows}, total

    with tenant_scope(f.tenant), principal_scope(f.principal):
        assert results() == ({ids[0]}, 1)
    with tenant_scope(uuid.uuid4()), principal_scope(f.principal):
        assert results() == (set(), 0)
    with tenant_scope(f.tenant), principal_scope(None):
        assert results() == (set(), 0)
    with Session(owner_engine) as session:
        replace_principal_grants(
            session, f.project, f.principal, source_kind="direct", source_id=source
        )
        session.commit()
    with tenant_scope(f.tenant), principal_scope(f.principal):
        assert results() == (set(), 0)


def test_workspace_search_keeps_archived_literal_name_matches(db_session, project):
    name = r"Percent 50%_\ exact"
    active = Entity(project_id=project.id, canonical_name=name, entity_type="person")
    archived = Entity(
        project_id=project.id,
        canonical_name=name,
        entity_type="person",
        archived_at=datetime.now(UTC),
    )
    wrong = Entity(project_id=project.id, canonical_name="Percent 50anything", entity_type="person")
    db_session.add_all([active, archived, wrong])
    db_session.flush()
    for include_archived, expected in ((False, {active.id}), (True, {active.id, archived.id})):
        filters = dict(
            q="50%_\\",
            q_refs=set(),
            kinds=[AssetKind.ENTITY],
            include_archived=include_archived,
        )
        rows = list_project_assets(db_session, project.id, include_asset_details=False, **filters)
        assert {row.id for row in rows} == expected
        assert count_project_assets(db_session, project.id, **filters) == len(expected)
