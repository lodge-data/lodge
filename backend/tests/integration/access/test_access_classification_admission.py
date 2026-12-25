"""Unreviewed authorization inputs preserve independent restrictions and holds."""

import pytest
from sqlalchemy import text
from sqlmodel import Session

from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.modules.assets.types import AssetKind
from backend.modules.permissions.data_access.classification import classify_batch
from backend.modules.permissions.data_access.key_resolver import KeyResolver
from backend.modules.permissions.data_access.record_source import records_by_id
from backend.modules.permissions.data_access.rule_store import create_rule
from backend.modules.permissions.data_access.rules import ClassificationRule
from backend.modules.permissions.data_access.store import replace_principal_grants
from backend.tests.integration.access.test_access_operation_requirements import _denied
from backend.tests.integration.access.test_access_rules_engine import (
    _actor,
    _authorized_input,
    _review_rule_inputs,
    _run,
    _visible,
)
from backend.tests.support.data_access import access_fixture as access_fixture


def _field_rule(session, f, *, operations=("read",), name="Reviewed team"):
    return create_rule(
        session,
        f.project,
        _actor(f),
        name=name,
        rule=ClassificationRule.model_validate(
            {
                "selector": {"asset_kinds": ["entity"], "entity_types": ["person"]},
                "operations": operations,
                "scopes": [
                    {
                        "dimension_id": f.dimension,
                        "values": {
                            "source": "field",
                            "path": ["properties", "team"],
                        },
                    }
                ],
            }
        ),
    )


def _grant(session, f, *keys):
    replace_principal_grants(
        session,
        f.project,
        f.principal,
        source_kind="direct",
        source_id=f.project,
        key_ids=keys,
    )


def _person(session, f):
    entity = Entity(
        project_id=f.project,
        tenant_id=f.tenant,
        entity_type="person",
        canonical_name="Person",
        properties={"team": "first"},
    )
    session.add(entity)
    session.flush()
    return entity.id


def test_review_releases_only_its_own_hold(engine, owner_engine, access_fixture):
    f = access_fixture
    with Session(owner_engine) as session:
        target = _person(session, f)
        first = _field_rule(session, f, name="First team")
        second = _field_rule(session, f, name="Second team")
        _grant(session, f, f.first)
        session.commit()
    _run(owner_engine)
    assert _visible(engine, f) == set()
    with Session(owner_engine) as session:
        _review_rule_inputs(session, f, first.id)
        session.commit()
    _run(owner_engine)
    assert _visible(engine, f) == set(), "reviewing one rule cannot release another's hold"
    with Session(owner_engine) as session:
        held = set(
            session.scalars(
                text(
                    "SELECT rule_id FROM lodge_private.access_record_holds "
                    "WHERE project_id=:p AND target_id=:id"
                ),
                {"p": f.project, "id": target},
            )
        )
        assert held == {second.id}
        _review_rule_inputs(session, f, second.id)
        session.commit()
    _run(owner_engine)
    assert _visible(engine, f) == {"Person"}


def test_unreviewed_export_does_not_hold_reads(engine, owner_engine, access_fixture):
    f = access_fixture
    with Session(owner_engine) as session:
        target = _person(session, f)
        stored = _field_rule(session, f, operations=("export",))
        _grant(session, f, f.first)
        session.commit()
    _run(owner_engine)
    assert _visible(engine, f) == {"Person"}
    assert _denied(engine, f, target) == {target: frozenset({""})}
    with Session(owner_engine) as session:
        _review_rule_inputs(session, f, stored.id)
        session.commit()
    _run(owner_engine)
    assert _denied(engine, f, target) == {}


def test_archived_record_keeps_its_classification(engine, owner_engine, access_fixture):
    f = access_fixture
    with Session(owner_engine) as session:
        target = _person(session, f)
        stored = _field_rule(session, f)
        _review_rule_inputs(session, f, stored.id)
        session.commit()
    _run(owner_engine)
    with Session(owner_engine) as session:
        with _authorized_input(session, f, "entity", target):
            session.execute(
                text("UPDATE entities SET archived_at=now() WHERE id=:id"), {"id": target}
            )
        session.commit()
    _run(owner_engine)
    assert _visible(engine, f) == set()
    with Session(owner_engine) as session:
        assert (
            session.scalar(
                text(
                    "SELECT count(*) FROM access_requirement_contributions "
                    "WHERE source_id=:r AND target_id=:id"
                ),
                {"r": stored.id, "id": target},
            )
            == 1
        )
        _grant(session, f, f.first)
        session.commit()
    assert _visible(engine, f) == {"Person"}


def test_partial_related_input_cannot_weaken_all_scope(engine, owner_engine, access_fixture):
    f = access_fixture
    with Session(owner_engine) as session:
        target = _person(session, f)
        for value in ("first", "second"):
            child = Entity(
                project_id=f.project,
                tenant_id=f.tenant,
                entity_type="team",
                canonical_name=value,
                properties={"team": value},
            )
            session.add(child)
            session.flush()
            session.add(
                EntityRelationship(
                    project_id=f.project,
                    tenant_id=f.tenant,
                    from_entity_id=target,
                    to_entity_id=child.id,
                    relationship_type="member_of",
                )
            )
        session.flush()
        stored = create_rule(
            session,
            f.project,
            _actor(f),
            name="Every team",
            rule=ClassificationRule.model_validate(
                {
                    "selector": {"asset_kinds": ["entity"], "entity_types": ["person"]},
                    "scopes": [
                        {
                            "dimension_id": f.dimension,
                            "match": "all",
                            "values": {
                                "source": "related",
                                "path": [
                                    {
                                        "domain": "entity",
                                        "relationship_type": "member_of",
                                        "direction": "outgoing",
                                    }
                                ],
                                "value": {"source": "field", "path": ["properties", "team"]},
                            },
                        }
                    ],
                }
            ),
        )
        _review_rule_inputs(session, f, stored.id)
        _grant(session, f, f.first, f.second)
        session.commit()
    _run(owner_engine)
    assert "Person" in _visible(engine, f)
    with Session(owner_engine) as session:
        before = session.scalar(
            text("SELECT access_tuple_id FROM entities WHERE id=:id"), {"id": target}
        )
        session.execute(
            text(
                "DELETE FROM lodge_private.access_input_evidence "
                "WHERE rule_id=:r AND target_kind='relationship' "
                "AND target_id=(SELECT id FROM entity_relationships WHERE project_id=:p LIMIT 1)"
            ),
            {"r": stored.id, "p": f.project},
        )
        records = records_by_id(session, f.project, AssetKind.ENTITY, [target])
        for _ in range(2):
            classify_batch(
                session,
                f.project,
                AssetKind.ENTITY,
                records,
                [stored],
                KeyResolver(session, f.project),
                release_pending=False,
            )
            assert (
                session.scalar(
                    text("SELECT access_tuple_id FROM entities WHERE id=:id"), {"id": target}
                )
                == before
            )
        session.commit()
    assert "Person" not in _visible(engine, f)


def test_approval_revocation_keeps_the_record_under_its_last_access(
    engine, owner_engine, access_fixture
):
    f = access_fixture
    with Session(owner_engine) as session:
        _person(session, f)
        stored = _field_rule(session, f)
        _review_rule_inputs(session, f, stored.id)
        _grant(session, f, f.first)
        session.commit()
    _run(owner_engine)
    assert _visible(engine, f) == {"Person"}
    with Session(owner_engine) as session:
        session.execute(
            text("UPDATE access_input_approvals SET revoked_at=now() WHERE rule_id=:r"),
            {"r": stored.id},
        )
        before = session.scalar(
            text("SELECT access_tuple_id FROM entities WHERE project_id=:p"), {"p": f.project}
        )
        session.commit()
    # Revoking an input never widens access: the record keeps the classification
    # it had, so it stays visible to exactly the people who could see it.
    assert _visible(engine, f) == {"Person"}
    _run(owner_engine)
    assert _visible(engine, f) == {"Person"}
    with Session(owner_engine) as session:
        assert (
            session.scalar(
                text("SELECT access_tuple_id FROM entities WHERE project_id=:p"), {"p": f.project}
            )
            == before
        )


def test_lost_input_authority_keeps_existing_values_until_restored(
    engine, owner_engine, access_fixture
):
    f = access_fixture
    with Session(owner_engine) as session:
        _person(session, f)
        stored = _field_rule(session, f)
        _review_rule_inputs(session, f, stored.id)
        _grant(session, f, f.first)
        session.commit()
    _run(owner_engine)
    assert _visible(engine, f) == {"Person"}
    with Session(owner_engine) as session:
        session.execute(
            text(
                "UPDATE access_key_authorities SET may_assign=false,may_remove=false "
                "WHERE project_id=:p"
            ),
            {"p": f.project},
        )
        session.commit()
    assert _visible(engine, f) == {"Person"}
    _run(owner_engine)
    assert _visible(engine, f) == {"Person"}
    with Session(owner_engine) as session:
        session.execute(
            text(
                "UPDATE access_key_authorities SET may_assign=true,may_remove=true "
                "WHERE project_id=:p"
            ),
            {"p": f.project},
        )
        session.commit()
    _run(owner_engine)
    assert _visible(engine, f) == {"Person"}


def test_revoking_a_false_condition_input_keeps_the_open_result(
    engine, owner_engine, access_fixture
):
    f = access_fixture
    with Session(owner_engine) as session:
        _person(session, f)
        stored = create_rule(
            session,
            f.project,
            _actor(f),
            name="Conditional team",
            rule=ClassificationRule.model_validate(
                {
                    "selector": {
                        "asset_kinds": ["entity"],
                        "conditions": [
                            {
                                "path": ["properties", "team"],
                                "operator": "equals",
                                "values": ["second"],
                            }
                        ],
                    },
                    "scopes": [
                        {
                            "dimension_id": f.dimension,
                            "values": {
                                "source": "constant",
                                "values": ["second"],
                            },
                        }
                    ],
                }
            ),
        )
        _review_rule_inputs(session, f, stored.id)
        session.commit()
    _run(owner_engine)
    assert _visible(engine, f) == {"Person"}
    with Session(owner_engine) as session:
        session.execute(
            text("UPDATE access_input_approvals SET revoked_at=now() WHERE rule_id=:r"),
            {"r": stored.id},
        )
        session.commit()
    # The false predicate was classified under approved input, so the record
    # keeps that open result until its inputs are reviewed again.
    assert _visible(engine, f) == {"Person"}
    _run(owner_engine)
    assert _visible(engine, f) == {"Person"}


@pytest.mark.parametrize("operation", ["read", "export"])
def test_access_explanation_reports_only_read_holds(owner_engine, access_fixture, operation):
    from backend.modules.permissions.data_access.explain import explain_access

    f = access_fixture
    with Session(owner_engine) as session:
        target = _person(session, f)
        _field_rule(session, f, operations=(operation,))
        session.commit()
    # Before application the rule is pending; afterward the unreviewed input
    # has a durable operation-specific hold. Neither export state blocks reads.
    for applied in (False, True):
        if applied:
            _run(owner_engine)
        with Session(owner_engine) as session:
            answer = explain_access(
                session,
                f.project,
                f.principal.kind,
                f.principal.principal_id,
                AssetKind.ENTITY,
                target,
            )
            assert answer["classification_pending"] is (operation == "read")
            assert answer["decision"] == ("hidden" if operation == "read" else "visible")


def test_reclassifying_an_unchanged_record_skips_reprojection(
    engine, owner_engine, access_fixture, monkeypatch
):
    from backend.modules.permissions.data_access import classification

    f = access_fixture
    with Session(owner_engine) as session:
        target = _person(session, f)
        stored = _field_rule(session, f)
        _review_rule_inputs(session, f, stored.id)
        _grant(session, f, f.first)
        session.commit()
    _run(owner_engine)
    assert _visible(engine, f) == {"Person"}

    projected = []
    project_effects = classification.project_effects

    def counting(session, project_id, kind, logical, rule_id):
        projected.append(logical)
        project_effects(session, project_id, kind, logical, rule_id)

    monkeypatch.setattr(classification, "project_effects", counting)

    def reclassify():
        with Session(owner_engine) as session:
            classify_batch(
                session,
                f.project,
                AssetKind.ENTITY,
                records_by_id(session, f.project, AssetKind.ENTITY, [target]),
                [stored],
                KeyResolver(session, f.project),
                release_pending=False,
            )
            session.commit()

    reclassify()
    assert projected == [], "an unchanged result must not rewrite projected access"
    assert _visible(engine, f) == {"Person"}

    with Session(owner_engine) as session:
        with _authorized_input(session, f, "entity", target):
            session.execute(
                text(
                    "UPDATE entities SET properties=jsonb_set(properties::jsonb,'{team}',"
                    "'\"second\"')::json WHERE id=:id"
                ),
                {"id": target},
            )
        session.commit()
    reclassify()
    assert projected == [target]
    assert _visible(engine, f) == set(), "a changed result must still reach projected access"


def test_a_content_hold_outlasts_a_withdrawn_approval(engine, owner_engine, access_fixture):
    f = access_fixture
    with Session(owner_engine) as session:
        target = _person(session, f)
        stored = _field_rule(session, f)
        _review_rule_inputs(session, f, stored.id)
        _grant(session, f, f.first)
        session.commit()
    _run(owner_engine)
    assert _visible(engine, f) == {"Person"}
    with Session(owner_engine) as session:
        session.execute(
            text("UPDATE access_input_approvals SET revoked_at=now() WHERE rule_id=:r"),
            {"r": stored.id},
        )
        # The hold a write places when it changes what the rule reads.
        session.execute(
            text("SELECT lodge_private.hold_rule_access_record(:p,'entity',:id,:r)"),
            {"p": f.project, "id": target, "r": stored.id},
        )
        session.commit()
    _run(owner_engine)
    # Its earlier classification described other values: unreviewed, the
    # record stays held instead of showing under it.
    assert _visible(engine, f) == set()
    with Session(owner_engine) as session:
        assert session.scalar(
            text(
                "SELECT EXISTS(SELECT 1 FROM lodge_private.access_record_holds "
                "WHERE project_id=:p AND rule_id=:r)"
            ),
            {"p": f.project, "r": stored.id},
        )
