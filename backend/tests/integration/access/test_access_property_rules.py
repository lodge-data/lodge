"""Protected fields stay absent from raw rows, history, mirrors, and uncleared reads."""

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlmodel import Session

from backend.core.middleware.principal_context import principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.ontology_property_values import OntologyPropertyValue
from backend.modules.assets.types import AssetKind
from backend.modules.permissions.data_access.rule_store import create_rule, delete_rule
from backend.modules.permissions.data_access.rules import ClassificationRule, RecordSelector
from backend.modules.permissions.data_access.store import replace_principal_grants
from backend.modules.versions.core.service import create_version
from backend.tests.integration.access.test_access_rules_engine import _actor, _run
from backend.tests.support.data_access import access_fixture as access_fixture


def _property_rule(session, f):
    session.execute(
        text(
            "INSERT INTO "
            "access_key_authorities(project_id,tenant_id,dimension_id,key_id,holder_kind,"
            "holder_id,may_assign,may_grant,may_remove) SELECT "
            ":p,:t,dimension_id,id,'user',:u,true,true,true "
            "FROM access_keys WHERE id=:k"
        ),
        {"p": f.project, "t": f.tenant, "u": f.principal.principal_id, "k": f.marking},
    )
    return create_rule(
        session,
        f.project,
        _actor(f),
        name="Internal field",
        rule=ClassificationRule(
            selector=RecordSelector(asset_kinds=frozenset({AssetKind.ENTITY})),
            properties=frozenset({"internal_note"}),
            markings=frozenset({f.marking}),
        ),
    )


def _clear(owner_engine, f, *, allowed):
    with Session(owner_engine) as session:
        replace_principal_grants(
            session,
            f.project,
            f.principal,
            source_kind="direct",
            source_id=f.project,
            key_ids=[f.marking] if allowed else [],
        )
        session.commit()


def _read(engine, f, target):
    with tenant_scope(f.tenant), principal_scope(f.principal), Session(engine) as session:
        base = session.execute(
            text("SELECT properties,context_summary FROM entities WHERE id=:id"), {"id": target}
        ).one_or_none()
        properties = session.execute(
            text(
                "SELECT lodge_readable_properties('entity',id,properties) "
                "FROM entities WHERE id=:id"
            ),
            {"id": target},
        ).scalar()
        history = (
            session.execute(
                text("SELECT snapshot FROM asset_versions WHERE asset_id=:id"), {"id": target}
            )
            .scalars()
            .all()
        )
        return base, properties, history


def test_property_rules_protect_old_and_new_history_and_preserve_base(
    engine, owner_engine, access_fixture
):
    f = access_fixture
    with Session(owner_engine) as session:
        entity = Entity(
            project_id=f.project,
            tenant_id=f.tenant,
            entity_type="athlete",
            canonical_name="Athlete",
            properties={"public": "shown", "internal_note": "private detail"},
            context_summary="The private detail also appeared in this summary",
        )
        session.add(entity)
        session.flush()
        target = entity.id
        create_version(session, "entity", target, {"properties": dict(entity.properties)})
        _property_rule(session, f)
        session.commit()
    _run(owner_engine)
    with Session(owner_engine) as session:
        create_version(
            session, "entity", target, {"properties": {"internal_note": "new private detail"}}
        )
        session.commit()
    base, properties, history = _read(engine, f, target)
    assert base.properties == {"public": "shown"}
    assert base.context_summary == ""
    assert properties == {"public": "shown"}
    assert history == []
    _clear(owner_engine, f, allowed=True)
    base, properties, history = _read(engine, f, target)
    assert base.properties == {"public": "shown"}, "protected values cannot return to raw JSON"
    assert properties == {"public": "shown", "internal_note": "private detail"}
    assert len(history) == 2
    _clear(owner_engine, f, allowed=False)
    assert _read(engine, f, target)[2] == []


def test_property_change_cannot_publish_cleartext_or_bypass_child_mirror_policy(
    engine, owner_engine, access_fixture
):
    f = access_fixture
    with Session(owner_engine) as session:
        entity = Entity(
            project_id=f.project,
            tenant_id=f.tenant,
            entity_type="athlete",
            canonical_name="Athlete",
            properties={"internal_note": "private detail"},
        )
        session.add(entity)
        session.flush()
        target = entity.id
        child = OntologyPropertyValue(
            project_id=f.project,
            tenant_id=f.tenant,
            entity_id=target,
            target_kind="entity",
            property_name="internal_note",
            raw_text="private detail",
            value_text="private detail",
        )
        session.add(child)
        _property_rule(session, f)
        session.commit()
    _run(owner_engine)
    with Session(owner_engine) as session:
        assert (
            session.execute(
                text(
                    "SELECT target_id FROM lodge_private.property_rule_contributions WHERE "
                    "project_id=:p"
                ),
                {"p": f.project},
            ).scalar()
            == target
        )
    with tenant_scope(f.tenant), principal_scope(f.principal), Session(engine) as session:
        assert (
            target
            in session.execute(text("SELECT lodge_property_hidden_entities()")).scalars().all()
        )
        assert (
            session.execute(
                text("SELECT raw_text FROM ontology_property_values WHERE entity_id=:id"),
                {"id": target},
            ).all()
            == []
        )
        with pytest.raises(DBAPIError, match="not permitted to change this property"):
            session.execute(
                text("UPDATE entities SET properties=CAST(:value AS jsonb) WHERE id=:id"),
                {"value": '{"internal_note":"injected"}', "id": target},
            )
    _clear(owner_engine, f, allowed=True)
    with tenant_scope(f.tenant), principal_scope(f.principal), Session(engine) as session:
        session.execute(
            text("UPDATE entities SET properties=CAST(:value AS jsonb) WHERE id=:id"),
            {"value": '{"internal_note":"changed"}', "id": target},
        )
        session.commit()
    _run(owner_engine)
    assert _read(engine, f, target)[1] == {"internal_note": "changed"}
    with Session(owner_engine) as session:
        raw = session.execute(
            text("SELECT properties FROM entities WHERE id=:id"), {"id": target}
        ).scalar_one()
        assert raw == {}


def test_declassification_restores_live_value_but_keeps_saved_payload_protected(
    engine, owner_engine, access_fixture
):
    f = access_fixture
    with Session(owner_engine) as session:
        entity = Entity(
            project_id=f.project,
            tenant_id=f.tenant,
            entity_type="athlete",
            canonical_name="Athlete",
            properties={"internal_note": "private detail"},
        )
        session.add(entity)
        session.flush()
        target = entity.id
        create_version(session, "entity", target, {"properties": dict(entity.properties)})
        rule = _property_rule(session, f)
        session.commit()
    _run(owner_engine)
    with Session(owner_engine) as session:
        delete_rule(session, f.project, _actor(f), rule.id)
        session.commit()
    _run(owner_engine)
    base, properties, history = _read(engine, f, target)
    assert base.properties == {"internal_note": "private detail"}
    assert properties == base.properties
    assert history == [], "historical payloads require explicit historical declassification"
