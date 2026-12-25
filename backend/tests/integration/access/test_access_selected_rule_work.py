"""Exact configured selections do not repeatedly scan a project's other records."""

import uuid

import pytest
from sqlalchemy import text
from sqlmodel import Session

from backend.core.middleware.principal_context import principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.models.knowledge.entities import Entity
from backend.modules.assets.types import AssetKind
from backend.modules.permissions.data_access.operation_requirements import denied_operations
from backend.modules.permissions.data_access.rule_store import create_rule, update_rule
from backend.modules.permissions.data_access.rules import (
    ClassificationRule,
    ClassificationScope,
    FieldValues,
)
from backend.tests.integration.access.test_access_classification_admission import _grant
from backend.tests.integration.access.test_access_rules_engine import _actor, _run
from backend.tests.integration.branches.test_branch_data_access_inheritance import _copy
from backend.tests.support.data_access import access_fixture as access_fixture


def _rule(f, conditions, value="first"):
    return ClassificationRule.model_validate(
        {
            "selector": {"asset_kinds": ["entity"], "conditions": conditions},
            "operations": ["export"],
            "scopes": [
                {"dimension_id": f.dimension, "values": {"source": "constant", "values": [value]}}
            ],
        }
    )


def _noise(session, f):
    session.add_all(
        Entity(
            project_id=f.project,
            tenant_id=f.tenant,
            entity_type="record",
            canonical_name=f"Unselected record {index}",
        )
        for index in range(120)
    )


def _latest_work(session, rule):
    return session.execute(
        text(
            "SELECT status,result FROM access_work WHERE rule_id=:r AND kind='rule_apply' "
            "ORDER BY created_at DESC,id DESC LIMIT 1"
        ),
        {"r": rule},
    ).one()


@pytest.mark.parametrize("selection", ["equals", "in", "uppercase", "excluded", "contradiction"])
def test_exact_selected_rule_work_is_bounded_by_its_selection(
    owner_engine, access_fixture, selection
):
    f = access_fixture
    selected = uuid.uuid4()
    with Session(owner_engine) as session:
        _noise(session, f)
        session.add(
            Entity(
                id=selected,
                project_id=f.project,
                tenant_id=f.tenant,
                entity_type="record",
                canonical_name="Selected record",
            )
        )
        session.flush()
        conditions = [
            {
                "path": ["id"],
                "operator": "in" if selection == "in" else "equals",
                "values": [str(selected).upper() if selection == "uppercase" else str(selected)],
            }
        ]
        if selection in {"excluded", "contradiction"}:
            conditions.append(
                {
                    "path": ["id"],
                    "operator": "not_in" if selection == "excluded" else "equals",
                    "values": [str(selected) if selection == "excluded" else str(uuid.uuid4())],
                }
            )
        stored = create_rule(
            session,
            f.project,
            _actor(f),
            name="One exact saved selection",
            rule=_rule(f, conditions),
        )
        session.commit()
    _run(owner_engine)
    with Session(owner_engine) as session:
        status, result = _latest_work(session, stored.id)
        assert status == "succeeded"
        expected = 1 if selection in {"equals", "in"} else 0
        assert result["scanned"] == expected, (
            "a saved ID must not scan the project's other records or change exact comparison"
        )


@pytest.mark.parametrize("prior", ["effect", "hold"])
def test_narrowing_selection_withdraws_only_its_previous_physical_branch_effect(
    engine, owner_engine, access_fixture, prior
):
    f = access_fixture
    ids = _copy(engine, owner_engine, f, classified=False)
    with Session(owner_engine) as session:
        _noise(session, f)
        session.flush()
        old = _rule(
            f,
            [{"path": ["id"], "operator": "in", "values": [str(ids.source), str(ids.working)]}],
        )
        if prior == "hold":
            old = old.model_copy(
                update={
                    "scopes": (
                        ClassificationScope(
                            dimension_id=f.dimension,
                            values=FieldValues(path=("properties", "unreviewed")),
                        ),
                    )
                }
            )
        stored = create_rule(
            session,
            f.project,
            _actor(f),
            name="Selected physical decisions",
            rule=old,
        )
        session.commit()
    _run(owner_engine)
    with Session(owner_engine) as session:
        assert _latest_work(session, stored.id).result["scanned"] == 2
        update_rule(
            session,
            f.project,
            _actor(f),
            stored.id,
            expected_version=1,
            rule=_rule(
                f,
                [{"path": ["id"], "operator": "equals", "values": [str(ids.source)]}],
                "second",
            ),
        )
        _grant(session, f, f.second)
        session.commit()
    _run(owner_engine)
    with Session(owner_engine) as session:
        assert _latest_work(session, stored.id).result["scanned"] == 2
        effects = session.execute(
            text(
                "SELECT DISTINCT instance_id,logical_asset_id FROM "
                "lodge_private.classification_instance_effects WHERE rule_id=:r"
            ),
            {"r": stored.id},
        ).all()
        assert effects == [(ids.source, ids.source)], "the old branch effect must be withdrawn"
        assert not session.scalar(
            text("SELECT count(*) FROM lodge_private.access_record_holds WHERE rule_id=:r"),
            {"r": stored.id},
        ), "the changed rule must withdraw its previous unreviewed physical holds"
    with tenant_scope(f.tenant), principal_scope(f.principal), Session(engine) as session:
        assert not denied_operations(session, f.project, AssetKind.ENTITY, [ids.source], "export")
