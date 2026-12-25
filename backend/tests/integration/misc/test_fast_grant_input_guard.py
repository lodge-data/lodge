"""Integration tests for 0967_fast_grant_input_guard behavior and security parity."""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlmodel import Session

from backend.models.knowledge.entities import Entity
from backend.modules.assets.types import AssetKind
from backend.modules.permissions.data_access.rule_store import create_rule
from backend.modules.permissions.data_access.rules import (
    ClassificationRule,
    ClassificationScope,
    ConstantValues,
    FieldPredicate,
    RecordSelector,
)
from backend.tests.integration.access.test_access_rules_engine import _actor
from backend.tests.support.data_access import access_fixture as access_fixture


def test_fast_grant_input_guard_skips_unwatched_fields_and_blocks_watched_fields(
    owner_engine, access_fixture
):
    f = access_fixture
    entity_id = uuid.uuid4()
    with Session(owner_engine) as session:
        rule = create_rule(
            session,
            f.project,
            _actor(f),
            name="Restricted tier athletes",
            rule=ClassificationRule(
                selector=RecordSelector(
                    asset_kinds=frozenset({AssetKind.ENTITY}),
                    entity_types=frozenset({"athlete"}),
                    conditions=(
                        FieldPredicate(
                            path=("properties", "tier"),
                            operator="equals",
                            values=("VIP",),
                        ),
                    ),
                ),
                scopes=(
                    ClassificationScope(
                        dimension_id=f.dimension,
                        values=ConstantValues(values=("a1",)),
                    ),
                ),
            ),
        )
        session.add(
            Entity(
                id=entity_id,
                project_id=f.project,
                tenant_id=f.tenant,
                entity_type="athlete",
                canonical_name="Test Athlete",
                properties={"tier": "Standard", "pipeline_stage": "Scoped"},
            )
        )
        session.commit()

    # Updating only updated_at or an unwatched property (pipeline_stage) succeeds
    # without needing grant_inputs/classification_inputs authority.
    with Session(owner_engine) as session:
        session.execute(
            text(
                "UPDATE entities SET updated_at = now(), "
                "properties = jsonb_set("
                "properties::jsonb, '{pipeline_stage}', '\"Scheduled\"'"
                ")::json WHERE id = :eid"
            ),
            {"eid": entity_id},
        )
        session.commit()

    # Updating the rule-watched property (properties.tier) WITHOUT authority must
    # still be refused with SQLSTATE 42501 and the offending rule ID in DETAIL.
    with Session(owner_engine) as session:
        with pytest.raises(DBAPIError) as exc_info:
            session.execute(
                text(
                    "UPDATE entities SET "
                    "properties = jsonb_set(properties::jsonb, '{tier}', '\"VIP\"')::json "
                    "WHERE id = :eid"
                ),
                {"eid": entity_id},
            )
        assert getattr(exc_info.value.orig, "pgcode", None) == "42501"
        assert str(rule.id) in str(exc_info.value.orig)
        session.rollback()

    # Updating a watched structural column (entity_type) WITHOUT authority must
    # still be refused with SQLSTATE 42501.
    with Session(owner_engine) as session:
        with pytest.raises(DBAPIError) as exc_info:
            session.execute(
                text("UPDATE entities SET entity_type = 'coach' WHERE id = :eid"),
                {"eid": entity_id},
            )
        assert getattr(exc_info.value.orig, "pgcode", None) == "42501"
        assert str(rule.id) in str(exc_info.value.orig)
        session.rollback()
