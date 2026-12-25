"""A per-key operator owns only its own independent decisions and jobs."""

import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlmodel import Session

from backend.models.knowledge.entities import Entity
from backend.modules.permissions.data_access import marking_operator as operator
from backend.modules.permissions.data_access.store import intern_requirements
from backend.modules.permissions.data_access.tuples import AccessRequirements, ScopeRequirement
from backend.tests.support.data_access import access_fixture as access_fixture
from backend.tests.support.marking_operators import _as, _setup


@pytest.mark.parametrize("property_name", [None, "secret"])
def test_manual_withdrawal_preserves_another_independent_source(
    engine, owner_engine, access_fixture, property_name
):
    f = access_fixture
    entity = _setup(owner_engine, f)
    actor = uuid.UUID(f.principal.principal_id)
    source = uuid.uuid4()
    with _as(engine, f) as session:
        assigned = operator.assign_marking(
            session,
            f.project,
            f.marking,
            actor,
            target_kind="entity",
            target_id=entity,
            property_name=property_name,
            operations=["read"],
        )
        session.commit()
    with Session(owner_engine) as session:
        requirement = intern_requirements(
            session, f.project, AccessRequirements(markings=frozenset({f.marking}))
        )
        if property_name:
            session.execute(
                text(
                    "SELECT lodge_private.set_access_field_contribution(:p,'lineage',:sourc"
                    "e,'entity',:id,:field,:tuple)"
                ),
                {
                    "p": f.project,
                    "source": source,
                    "id": entity,
                    "field": property_name,
                    "tuple": requirement,
                },
            )
        else:
            session.execute(
                text(
                    "SELECT lodge_set_access_contributions(:p,'lineage',:source,jsonb_build"
                    "_array(jsonb_build_object('target_kind','entity','target_id',CAST(:id "
                    "AS uuid),'tuple_id',CAST(:tuple AS uuid))))"
                ),
                {"p": f.project, "source": source, "id": entity, "tuple": requirement},
            )
        session.commit()
    with _as(engine, f) as session:
        operator.remove_marking_assignment(
            session, f.project, uuid.UUID(assigned["id"]), actor, key_id=f.marking
        )
        session.commit()
    with _as(engine, f) as session:
        row = session.get(Entity, entity)
        assert (
            (row is None)
            if property_name is None
            else (row is not None and property_name not in row.properties)
        )
    with Session(owner_engine) as session:
        if property_name:
            session.execute(
                text(
                    "SELECT lodge_private.set_access_field_contribution(:p,'lineage',:sourc"
                    "e,'entity',:id,:field,NULL)"
                ),
                {"p": f.project, "source": source, "id": entity, "field": property_name},
            )
        else:
            session.execute(
                text(
                    "SELECT lodge_set_access_contributions(:p,'lineage',:source,jsonb_build"
                    "_array(jsonb_build_object('target_kind','entity','target_id',CAST(:id "
                    "AS uuid),'tuple_id',NULL)))"
                ),
                {"p": f.project, "source": source, "id": entity},
            )
        session.commit()
    with _as(engine, f) as session:
        assert session.get(Entity, entity).properties["secret"] == "Complete protected field"


def test_job_controls_cannot_use_another_key_even_for_its_operator(
    engine, owner_engine, access_fixture
):
    f = access_fixture
    _setup(owner_engine, f)
    actor = uuid.UUID(f.principal.principal_id)
    other = uuid.uuid4()
    with Session(owner_engine) as session:
        session.execute(
            text(
                "INSERT INTO access_keys(id,tenant_id,project_id,dimension_id,value,nam"
                "e) SELECT :id,tenant_id,project_id,dimension_id,:value,'Other marking'"
                " FROM access_keys WHERE id=:key"
            ),
            {"id": other, "value": str(other), "key": f.marking},
        )
        session.execute(
            text(
                "INSERT INTO access_key_authorities(tenant_id,project_id,dimension_id,k"
                "ey_id,holder_kind,holder_id,may_grant) SELECT tenant_id,project_id,dim"
                "ension_id,id,'user',:actor,true FROM access_keys WHERE id=:key"
            ),
            {"actor": actor, "key": other},
        )
        session.commit()
    with _as(engine, f) as session:
        job = operator.set_marking_clearance(
            session, f.project, f.marking, actor, holder_kind="user", holder_id=actor, enabled=True
        )
        identifier = uuid.UUID(job["work_id"])
        session.commit()
    for action in (
        operator.get_marking_job,
        operator.cancel_marking_job,
        operator.retry_marking_job,
    ):
        with _as(engine, f) as session, pytest.raises(DBAPIError, match="unavailable"):
            action(session, f.project, other, actor, identifier)
    with _as(engine, f) as session:
        assert operator.list_marking_jobs(session, f.project, other, actor)["total"] == 0
        assert (
            operator.get_marking_job(session, f.project, f.marking, actor, identifier)["status"]
            == "queued"
        )


def test_source_row_contention_fails_without_waiting_under_project_fence(
    engine, owner_engine, access_fixture
):
    f = access_fixture
    entity = _setup(owner_engine, f)
    actor = uuid.UUID(f.principal.principal_id)
    with owner_engine.connect() as blocker:
        transaction = blocker.begin()
        blocker.execute(text("SELECT id FROM entities WHERE id=:id FOR UPDATE"), {"id": entity})
        with _as(engine, f) as session, pytest.raises(DBAPIError, match="could not obtain lock"):
            operator.assign_marking(
                session,
                f.project,
                f.marking,
                actor,
                target_kind="entity",
                target_id=entity,
                operations=["read"],
            )
        transaction.rollback()
    with _as(engine, f) as session:
        assert operator.assign_marking(
            session,
            f.project,
            f.marking,
            actor,
            target_kind="entity",
            target_id=entity,
            operations=["read"],
        )["id"]
        session.commit()


def test_project_owned_legacy_null_tenant_target_can_be_classified(
    engine, owner_engine, access_fixture
):
    f = access_fixture
    entity = _setup(owner_engine, f)
    actor = uuid.UUID(f.principal.principal_id)
    with Session(owner_engine) as session:
        session.execute(text("UPDATE entities SET tenant_id=NULL WHERE id=:id"), {"id": entity})
        session.commit()
    with _as(engine, f) as session:
        assert operator.assign_marking(
            session,
            f.project,
            f.marking,
            actor,
            target_kind="entity",
            target_id=entity,
            operations=["export"],
        )["id"]
        session.commit()


def test_existing_field_source_cannot_mask_an_unowned_legacy_root_floor(
    engine, owner_engine, access_fixture
):
    f = access_fixture
    entity = _setup(owner_engine, f)
    actor = uuid.UUID(f.principal.principal_id)
    with Session(owner_engine) as session:
        field = intern_requirements(
            session, f.project, AccessRequirements(markings=frozenset({f.marking}))
        )
        root = intern_requirements(
            session,
            f.project,
            AccessRequirements(
                scopes=frozenset({ScopeRequirement(f.dimension, frozenset({f.first}))})
            ),
        )
        session.execute(
            text(
                "SELECT lodge_private.set_access_field_contribution(:p,'lineage',:source,"
                "'entity',:id,'secret',:tuple)"
            ),
            {"p": f.project, "source": uuid.uuid4(), "id": entity, "tuple": field},
        )
        session.execute(
            text("UPDATE entities SET own_access_tuple_id=:tuple WHERE id=:id"),
            {"tuple": root, "id": entity},
        )
        session.commit()
    with _as(engine, f) as session:
        assigned = operator.assign_marking(
            session,
            f.project,
            f.marking,
            actor,
            target_kind="entity",
            target_id=entity,
            operations=["read"],
        )
        operator.remove_marking_assignment(
            session, f.project, uuid.UUID(assigned["id"]), actor, key_id=f.marking
        )
        session.commit()
    with _as(engine, f) as session:
        assert session.get(Entity, entity) is None
