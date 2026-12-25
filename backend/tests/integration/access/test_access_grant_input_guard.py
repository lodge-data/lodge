"""Queued owner connections do not turn untrusted imported facts into grants."""

import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlmodel import Session

from backend.core.middleware.principal_context import principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.modules.permissions.data_access.authority import Actor
from backend.modules.permissions.data_access.grant_inputs import grant_input_writer
from backend.modules.permissions.data_access.rule_store import create_rule
from backend.modules.permissions.data_access.rules import (
    FieldValues,
    GrantRule,
    GrantScope,
    PrincipalSelector,
    RelatedValues,
    RelationshipStep,
)
from backend.tests.support.data_access import access_fixture as access_fixture


def _setup(session, f):
    entity = Entity(
        project_id=f.project,
        tenant_id=f.tenant,
        entity_type="person",
        canonical_name="Person",
        properties={"team_id": "first", "public_name": "Public"},
    )
    session.add(entity)
    session.flush()
    create_rule(
        session,
        f.project,
        Actor(uuid.UUID(f.principal.principal_id), administrator=True),
        name="Linked team",
        rule=GrantRule(
            selector=PrincipalSelector(source="linked_entity"),
            scopes=(
                GrantScope(
                    dimension_id=f.dimension,
                    values=RelatedValues(
                        path=(
                            RelationshipStep(relationship_type="member_of", direction="outgoing"),
                        ),
                        value=FieldValues(path=("properties", "team_id")),
                    ),
                ),
            ),
        ),
    )
    session.commit()
    return entity.id


def _change(session, target, value="second"):
    session.execute(
        text(
            "UPDATE entities SET properties=jsonb_set(properties::jsonb,'{team_id}',"
            "to_jsonb(CAST(:value AS text))) WHERE id=:id"
        ),
        {"id": target, "value": value},
    )


def test_owner_worker_cannot_import_a_protected_team_without_initiator_authority(
    owner_engine, access_fixture
):
    f = access_fixture
    with Session(owner_engine) as session:
        target = _setup(session, f)
        with pytest.raises(DBAPIError) as error, session.begin_nested():
            _change(session, target)
        assert error.value.orig.pgcode == "42501"
        # An unrelated public field is still editable; there is no broad content freeze.
        session.execute(
            text("UPDATE entities SET canonical_name='Renamed' WHERE id=:id"), {"id": target}
        )
        with grant_input_writer(
            session,
            f.project,
            uuid.UUID(f.principal.principal_id),
            kind="entity",
            target_ids=[target],
        ):
            session.execute(
                text("UPDATE entities SET canonical_name='Ordinary edit' WHERE id=:id"),
                {"id": target},
            )
        with pytest.raises(DBAPIError), session.begin_nested():
            with grant_input_writer(
                session,
                f.project,
                uuid.UUID(f.principal.principal_id),
                kind="entity",
                target_ids=[target],
            ):
                _change(session, target)


def test_exact_current_grant_authority_allows_only_the_receipted_record(
    owner_engine, access_fixture
):
    f = access_fixture
    with Session(owner_engine) as session:
        target = _setup(session, f)
        session.execute(
            text(
                "INSERT INTO access_key_authorities(tenant_id,project_id,dimension_id,"
                "holder_kind,holder_id,may_grant) VALUES (:t,:p,:d,'user',:u,true)"
            ),
            {"t": f.tenant, "p": f.project, "d": f.dimension, "u": f.principal.principal_id},
        )
        session.commit()
        with grant_input_writer(
            session,
            f.project,
            uuid.UUID(f.principal.principal_id),
            kind="entity",
            target_ids=[target],
        ):
            _change(session, target)
        session.commit()
        assert (
            session.scalar(
                text("SELECT properties::jsonb->>'team_id' FROM entities WHERE id=:id"),
                {"id": target},
            )
            == "second"
        )
        with (
            tenant_scope(f.tenant),
            principal_scope(f.principal),
            pytest.raises(DBAPIError) as error,
            session.begin_nested(),
        ):
            _change(session, target, "first")
        assert error.value.orig.pgcode == "42501"


def test_classification_input_cannot_be_changed_to_declassify_without_remove_authority(
    owner_engine, access_fixture
):
    from backend.modules.assets.types import AssetKind
    from backend.modules.permissions.data_access.rules import (
        ClassificationRule,
        ClassificationScope,
        RecordSelector,
    )

    f = access_fixture
    with Session(owner_engine) as session:
        entity = Entity(
            project_id=f.project,
            tenant_id=f.tenant,
            entity_type="person",
            canonical_name="Person",
            properties={"team_id": "first"},
        )
        session.add(entity)
        session.flush()
        target = entity.id
        create_rule(
            session,
            f.project,
            Actor(uuid.UUID(f.principal.principal_id), administrator=True),
            name="Department",
            rule=ClassificationRule(
                selector=RecordSelector(asset_kinds=frozenset({AssetKind.ENTITY})),
                scopes=(
                    ClassificationScope(
                        dimension_id=f.dimension, values=FieldValues(path=("properties", "team_id"))
                    ),
                ),
            ),
        )
        session.commit()
        with pytest.raises(DBAPIError), session.begin_nested():
            _change(session, target)
        session.execute(
            text(
                "INSERT INTO access_key_authorities(tenant_id,project_id,dimension_id,"
                "holder_kind,holder_id,may_assign,may_remove) VALUES (:t,:p,:d,'user',:u,true,"
                "true)"
            ),
            {"t": f.tenant, "p": f.project, "d": f.dimension, "u": f.principal.principal_id},
        )
        session.commit()
        with grant_input_writer(
            session,
            f.project,
            uuid.UUID(f.principal.principal_id),
            kind="entity",
            target_ids=[target],
        ):
            _change(session, target)
        session.commit()


def _team(session, f):
    team = Entity(
        project_id=f.project,
        tenant_id=f.tenant,
        entity_type="team",
        canonical_name="Team",
        properties={"team_id": "first"},
    )
    session.add(team)
    session.flush()
    return team.id


def _link(session, f, source, target, relationship_type, identifier=None):
    link = EntityRelationship(
        id=identifier or uuid.uuid4(),
        project_id=f.project,
        tenant_id=f.tenant,
        from_entity_id=source,
        to_entity_id=target,
        relationship_type=relationship_type,
    )
    session.add(link)
    session.flush()
    return link.id


def _delete_link(session, link):
    session.execute(text("DELETE FROM entity_relationships WHERE id=:id"), {"id": link})


def test_relationships_off_every_rule_path_change_without_authority(owner_engine, access_fixture):
    """A scheduled import may remove links of a type the grant never follows."""
    f = access_fixture
    with Session(owner_engine) as session:
        person = _setup(session, f)
        team = _team(session, f)
        unrelated = _link(session, f, person, team, "submitted_for")
        session.commit()
        _delete_link(session, unrelated)
        session.commit()
        assert (
            session.scalar(
                text("SELECT count(*) FROM entity_relationships WHERE id=:id"), {"id": unrelated}
            )
            == 0
        )
        retyped = _link(session, f, person, team, "submitted_for")
        session.commit()
        # Retyping onto the rule's path is a protected change.
        with pytest.raises(DBAPIError) as error, session.begin_nested():
            session.execute(
                text("UPDATE entity_relationships SET relationship_type='member_of' WHERE id=:id"),
                {"id": retyped},
            )
        assert error.value.orig.pgcode == "42501"


def test_relationships_on_a_rule_path_still_need_authority(owner_engine, access_fixture):
    f = access_fixture
    with Session(owner_engine) as session:
        person = _setup(session, f)
        team = _team(session, f)
        session.execute(
            text(
                "INSERT INTO access_key_authorities(tenant_id,project_id,dimension_id,"
                "holder_kind,holder_id,may_grant) VALUES (:t,:p,:d,'user',:u,true)"
            ),
            {"t": f.tenant, "p": f.project, "d": f.dimension, "u": f.principal.principal_id},
        )
        session.commit()
        membership_id = uuid.uuid4()
        with grant_input_writer(
            session,
            f.project,
            uuid.UUID(f.principal.principal_id),
            kind="relationship",
            target_ids=[membership_id],
        ):
            _link(session, f, person, team, "member_of", identifier=membership_id)
        session.commit()
        with pytest.raises(DBAPIError) as error, session.begin_nested():
            _delete_link(session, membership_id)
        assert error.value.orig.pgcode == "42501"
