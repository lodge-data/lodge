"""Input approvals and mappings change only the grants of rules that read approved records.

The governance worker completes each input approval with an update. The
approval trigger used to treat that update as a narrowing change and withdraw
every rule grant in the project, so a project reviewing many mapping approvals
lost every person's role, capability and linked record grants on each
completion. Completion only admits more inputs. Revocation and mapping changes
may narrow, but only for the rules that read the approved inputs.
"""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlmodel import Session

from backend.models.knowledge.entities import Entity
from backend.models.projects.projects import Project
from backend.modules.permissions.data_access.governance_worker import drain
from backend.modules.permissions.data_access.rule_store import create_rule
from backend.modules.permissions.data_access.rules import (
    ConstantValues,
    GrantRule,
    GrantScope,
    PrincipalSelector,
)
from backend.tests.integration.tabular.tabular_ontology_materialization_helpers import (
    _columns,
    _datatable,
    _mapping,
)
from backend.tests.integration.access.test_access_rules_engine import (
    _actor,
    _direct_grant,
    _review_rule_inputs,
)
from backend.tests.support.data_access import AccessFixture
from backend.tests.support.data_access import access_fixture as access_fixture

pytestmark = pytest.mark.integration


def _grants(session: Session, f: AccessFixture) -> set[tuple[uuid.UUID, uuid.UUID]]:
    return {
        (row.source_id, row.key_id)
        for row in session.execute(
            text(
                "SELECT source_id, key_id FROM access_principal_grants WHERE project_id=:p "
                "AND principal_kind='user' AND principal_id=:u"
            ),
            {"p": f.project, "u": f.principal.principal_id},
        )
    }


def _drain(owner_engine) -> None:
    drain(lambda: Session(owner_engine))


def _linked_rule(f: AccessFixture) -> GrantRule:
    """People linked to a record get the second key; the rule reads the linked records."""
    return GrantRule(
        selector=PrincipalSelector(source="linked_entity"),
        scopes=(GrantScope(dimension_id=f.dimension, values=ConstantValues(values=("second",))),),
    )


def _granted_project(owner_engine, f: AccessFixture) -> tuple[uuid.UUID, uuid.UUID]:
    """A direct rule that reads no records and a linked-record rule, both applied."""
    with Session(owner_engine) as session:
        person = Entity(
            project_id=f.project,
            tenant_id=f.tenant,
            entity_type="staff_member",
            canonical_name="Staff record",
        )
        session.add(person)
        session.flush()
        session.execute(
            text(
                "INSERT INTO access_principal_links(tenant_id, project_id, principal_kind, "
                "principal_id, entity_id) VALUES (:t, :p, 'user', :u, :e)"
            ),
            {"t": f.tenant, "p": f.project, "u": f.principal.principal_id, "e": person.id},
        )
        direct = create_rule(
            session, f.project, _actor(f), name="Reader", rule=_direct_grant(f, "first")
        )
        linked = create_rule(
            session, f.project, _actor(f), name="Linked staff", rule=_linked_rule(f)
        )
        _review_rule_inputs(session, f, linked.id)
        session.commit()
    _drain(owner_engine)
    with Session(owner_engine) as session:
        assert _grants(session, f) == {(direct.id, f.first), (linked.id, f.second)}
    return direct.id, linked.id


def _new_approval(session: Session, f: AccessFixture, rule_id: uuid.UUID, **mapping) -> uuid.UUID:
    approval = uuid.uuid4()
    session.execute(
        text(
            "INSERT INTO access_input_approvals(id, tenant_id, project_id, rule_id, rule_version, "
            "actor_id, source_kind, mapping_id, materialization_id) SELECT :id, tenant_id, "
            "project_id, id, version, :u, :kind, :mapping, :materialization "
            "FROM access_rules WHERE id=:r"
        ),
        {
            "id": approval,
            "r": rule_id,
            "u": f.principal.principal_id,
            "kind": "mapping" if mapping else "existing",
            "mapping": mapping.get("mapping_id"),
            "materialization": mapping.get("materialization_id"),
        },
    )
    return approval


def _queued_principal_refresh(session: Session, f: AccessFixture) -> bool:
    return bool(
        session.scalar(
            text(
                "SELECT EXISTS(SELECT 1 FROM access_work WHERE project_id=:p "
                "AND kind='principal' AND status='queued')"
            ),
            {"p": f.project},
        )
    )


def test_completing_an_approval_keeps_every_grant(owner_engine, access_fixture):
    f = access_fixture
    direct, linked = _granted_project(owner_engine, f)
    with Session(owner_engine) as session:
        approval = _new_approval(session, f, linked)
        session.execute(
            text("UPDATE access_input_approvals SET completed_at=now() WHERE id=:a"),
            {"a": approval},
        )
        # Nobody loses access while the refresh that adds the newly admitted
        # inputs is still queued.
        assert _grants(session, f) == {(direct, f.first), (linked, f.second)}
        assert _queued_principal_refresh(session, f)
        session.commit()


def test_approval_evidence_cannot_change_so_completion_only_widens(owner_engine, access_fixture):
    # Completion keeps grants because it is the only way an approval can admit
    # more. That rests on the evidence being immutable: if it could change, an
    # update that leaves revoked_at alone could narrow inputs.
    f = access_fixture
    with Session(owner_engine) as session:
        rule = create_rule(session, f.project, _actor(f), name="Linked", rule=_linked_rule(f))
        approval = _new_approval(session, f, rule.id)
        with pytest.raises(IntegrityError, match="Input approval evidence is immutable"):
            session.execute(
                text(
                    "UPDATE access_input_approvals SET source_snapshot='{\"edited\": true}'::jsonb "
                    "WHERE id=:a"
                ),
                {"a": approval},
            )
        session.rollback()


def test_revoking_an_approval_withdraws_only_its_rule(owner_engine, access_fixture):
    f = access_fixture
    direct, linked = _granted_project(owner_engine, f)
    with Session(owner_engine) as session:
        session.execute(
            text("UPDATE access_input_approvals SET revoked_at=now() WHERE rule_id=:r"),
            {"r": linked},
        )
        assert _grants(session, f) == {(direct, f.first)}
        assert _queued_principal_refresh(session, f)
        session.commit()
    _drain(owner_engine)
    with Session(owner_engine) as session:
        assert _grants(session, f) == {(direct, f.first)}


def test_deleting_an_approval_withdraws_only_its_rule(owner_engine, access_fixture):
    f = access_fixture
    direct, linked = _granted_project(owner_engine, f)
    with Session(owner_engine) as session:
        session.execute(text("DELETE FROM access_input_approvals WHERE rule_id=:r"), {"r": linked})
        assert _grants(session, f) == {(direct, f.first)}
        session.rollback()


def test_mapping_change_withdraws_only_rules_approved_from_it(owner_engine, access_fixture):
    f = access_fixture
    direct, linked = _granted_project(owner_engine, f)
    with Session(owner_engine) as session:
        project = session.get(Project, f.project)
        assert project is not None
        staff = _datatable(session, project, name="Staff", columns=_columns("email", "name"))
        athletes = _datatable(session, project, name="Athletes", columns=_columns("email", "name"))
        approved = _mapping(
            session,
            staff,
            entity_type="staff_member",
            identity_columns=["email"],
            name_column="name",
        )
        unrelated = _mapping(
            session, athletes, entity_type="athlete", identity_columns=["email"], name_column="name"
        )
        approved_id, unrelated_id = approved.id, unrelated.id
        approval = _new_approval(
            session, f, linked, mapping_id=approved_id, materialization_id=uuid.uuid4()
        )
        session.execute(
            text("UPDATE access_input_approvals SET completed_at=now() WHERE id=:a"),
            {"a": approval},
        )
        session.commit()
    _drain(owner_engine)
    with Session(owner_engine) as session:
        assert _grants(session, f) == {(direct, f.first), (linked, f.second)}
        session.execute(
            text("UPDATE tabular_ontology_mappings SET status='paused' WHERE id=:m"),
            {"m": unrelated_id},
        )
        assert _grants(session, f) == {(direct, f.first), (linked, f.second)}
        # Touching only updated_at changes nothing an approval pinned.
        session.execute(
            text("UPDATE tabular_ontology_mappings SET updated_at=now() WHERE id=:m"),
            {"m": approved_id},
        )
        assert _grants(session, f) == {(direct, f.first), (linked, f.second)}
        assert _queued_principal_refresh(session, f)
        session.execute(
            text("UPDATE tabular_ontology_mappings SET status='paused' WHERE id=:m"),
            {"m": approved_id},
        )
        assert _grants(session, f) == {(direct, f.first)}
        session.rollback()


def test_rule_reading_inputs_is_recognized(owner_engine, access_fixture):
    f = access_fixture
    with Session(owner_engine) as session:
        for name, rule in (
            ("Reader", _direct_grant(f, "first")),
            ("Linked staff", _linked_rule(f)),
            (
                "Admins",
                GrantRule(
                    selector=PrincipalSelector(
                        source="capability", required_capability="project.member.manage"
                    ),
                    scopes=(GrantScope(dimension_id=f.dimension, whole_dimension=True),),
                ),
            ),
        ):
            create_rule(session, f.project, _actor(f), name=name, rule=rule)
        reads = session.execute(
            text(
                "SELECT lodge_private.grant_rule_reads_inputs(definition) AS reads, name "
                "FROM access_rules WHERE project_id=:p"
            ),
            {"p": f.project},
        )
        assert {row.name: row.reads for row in reads} == {
            "Reader": False,
            "Linked staff": True,
            "Admins": False,
        }
        session.rollback()
