"""Each rule's id scope is kept current, and holds reach only rules that can select a record.

The admin API tests write rules as the runtime role; this covers what the
scope index records and how record holds follow it.
"""

import uuid

from sqlalchemy import text
from sqlmodel import Session

from backend.models.knowledge.entities import Entity
from backend.modules.assets.types import AssetKind
from backend.modules.permissions.data_access.rule_store import create_rule, update_rule
from backend.modules.permissions.data_access.rules import (
    ClassificationRule,
    ClassificationScope,
    ConstantValues,
    FieldPredicate,
    RecordSelector,
)
from backend.tests.integration.access.test_access_rules_engine import _actor
from backend.tests.support.data_access import AccessFixture
from backend.tests.support.data_access import access_fixture as access_fixture


def _rule(f: AccessFixture, *conditions: FieldPredicate) -> ClassificationRule:
    return ClassificationRule(
        selector=RecordSelector(
            asset_kinds=frozenset({AssetKind.ENTITY}),
            entity_types=frozenset({"athlete"}),
            conditions=conditions,
        ),
        scopes=(
            ClassificationScope(dimension_id=f.dimension, values=ConstantValues(values=("a1",))),
        ),
    )


def _scope(session: Session, rule_id: uuid.UUID):
    return session.execute(
        text(
            "SELECT selector_ids,reads_related FROM lodge_private.access_rule_scopes "
            "WHERE rule_id=:r"
        ),
        {"r": rule_id},
    ).one()


def _holds(session: Session, f: AccessFixture, target: uuid.UUID) -> set[uuid.UUID]:
    return set(
        session.scalars(
            text(
                "SELECT rule_id FROM lodge_private.access_record_holds "
                "WHERE project_id=:p AND target_id=:t AND source_kind='rule'"
            ),
            {"p": f.project, "t": target},
        )
    )


def test_holds_follow_each_rules_id_scope(owner_engine, access_fixture):
    f = access_fixture
    selected, other = uuid.uuid4(), uuid.uuid4()
    with Session(owner_engine) as session:
        unscoped = create_rule(session, f.project, _actor(f), name="Every athlete", rule=_rule(f))
        scoped = create_rule(
            session,
            f.project,
            _actor(f),
            name="One athlete",
            rule=_rule(f, FieldPredicate(path=("id",), operator="equals", values=(str(selected),))),
        )
        session.commit()
    with Session(owner_engine) as session:
        assert _scope(session, unscoped.id) == (None, False)
        assert _scope(session, scoped.id) == ([str(selected)], False)
        for identifier in (selected, other):
            session.add(
                Entity(
                    id=identifier,
                    project_id=f.project,
                    tenant_id=f.tenant,
                    entity_type="athlete",
                    canonical_name=str(identifier),
                    properties={},
                )
            )
        session.commit()
        # A new record waits only for the rules whose selector can reach it.
        assert _holds(session, f, selected) == {unscoped.id, scoped.id}
        assert _holds(session, f, other) == {unscoped.id}
    # Editing the selection moves the scope with it.
    with Session(owner_engine) as session:
        update_rule(
            session,
            f.project,
            _actor(f),
            scoped.id,
            expected_version=scoped.version,
            rule=_rule(f, FieldPredicate(path=("id",), operator="in", values=(str(other),))),
        )
        session.commit()
    with Session(owner_engine) as session:
        assert _scope(session, scoped.id) == ([str(other)], False)
